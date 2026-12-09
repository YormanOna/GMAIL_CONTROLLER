"""Gestor de jobs de sincronizacion por lotes de 50 mensajes en ThreadPoolExecutor (Fase 7.2)."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import threading
from typing import Any, Callable
import uuid

from api.dependencies import APIContainer, resolve_account
from api.errors import APIError
from api.schemas import (
    SkippedLabelInCheckOut,
    SyncCheckLabelReportOut,
    SyncCheckNewResponse,
)
from banks import BankRegistry
from config.settings import PARSER_VERSION
from models.bank import BankLabelMapping
from services.bank_service import BankFlowService
from services.gmail_service import (
    GmailAuthExpiredError,
    GmailRateLimitError,
    GmailService,
    GmailTransientError,
)
from services.sync_service import SyncPolicy, SyncService
from storage.database import SQLiteDatabase
from storage.repositories.account_repo import AccountRepository
from storage.repositories.sync_checkpoint_repo import SyncCheckpointRepository
from storage.repositories.sync_job_repo import (
    ActiveLabelJobConflictError,
    SyncJobRecord,
    SyncJobRepository,
)

SERVER_FIXED_BATCH_SIZE = 50


def _remaining_cooldown_seconds(next_retry_at_utc: str | None) -> int | None:
    if not next_retry_at_utc:
        return None
    now = datetime.now(timezone.utc)
    if next_retry_at_utc <= now.isoformat():
        return None
    try:
        target = datetime.fromisoformat(next_retry_at_utc)
        return max(1, int((target - now).total_seconds()))
    except Exception:
        return 60


class SyncJobManager:
    """Coordina ejecucion en segundo plano (max_workers=2) y locks atomicos en SQLite."""

    def __init__(
        self,
        *,
        db: SQLiteDatabase,
        registry: BankRegistry,
        container: APIContainer,
        gmail_factory: Callable[[], GmailService],
        max_workers: int = 2,
    ) -> None:
        self.db = db
        self.registry = registry
        self.container = container
        self.gmail_factory = gmail_factory
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="fintrack-sync-worker",
        )
        self._check_new_lock = threading.Lock()
        self._shutdown_requested = False

    def enqueue_job(
        self,
        *,
        label_id: str,
        bank_code: str,
        label_name: str | None = None,
        account_email: str | None = None,
        mode: str = "auto",
        max_batches: int = 1,
        allow_bank_reassignment: bool = False,
    ) -> SyncJobRecord:
        norm_bank = bank_code.strip().lower()
        if not self.registry.has_bank(norm_bank):
            raise APIError(404, "NOT_FOUND", f"El banco '{bank_code}' no esta registrado.")

        norm_label = label_id.strip()
        acc_repo = AccountRepository(self.db)
        if account_email and account_email.strip():
            acc = acc_repo.get_or_create_gmail_account(account_email)
        else:
            existing_accs = acc_repo.list_gmail_accounts()
            if existing_accs:
                acc = existing_accs[0]
            else:
                gmail = self.gmail_factory()
                gmail.connect_from_saved_token()
                profile = gmail.get_profile()
                prof_email = str(profile.get("emailAddress") or "").strip().lower()
                if not prof_email:
                    raise APIError(404, "NOT_FOUND", "No se pudo identificar la cuenta Gmail activa.")
                acc = acc_repo.get_or_create_gmail_account(prof_email)

        resolved_name = (label_name or "").strip()
        cached_labels = self.container.get_cached_labels(acc.email_address)
        if cached_labels is not None:
            matched = next((item for item in cached_labels if str(item.get("id")) == norm_label), None)
            if matched is None:
                raise APIError(
                    404,
                    "NOT_FOUND",
                    f"La etiqueta '{norm_label}' no existe en la cuenta Gmail cacheada.",
                )
            if not resolved_name:
                resolved_name = str(matched.get("name") or norm_label)

        if not resolved_name:
            existing_map = acc_repo.get_label_mapping(acc.id, norm_label)
            resolved_name = existing_map.label_name if existing_map is not None else norm_label

        mapping_rec = acc_repo.upsert_label_mapping(
            acc.id,
            BankLabelMapping(
                label_id=norm_label,
                label_name=resolved_name,
                bank_code=norm_bank,
            ),
            allow_bank_reassignment=allow_bank_reassignment,
        )

        cp = SyncCheckpointRepository(self.db).get_checkpoint(acc.id, mapping_rec.id)
        if cp is not None:
            retry_sec = _remaining_cooldown_seconds(cp.next_retry_at_utc)
            if retry_sec is not None:
                code = cp.last_error_code or "GMAIL_UNAVAILABLE"
                status_code = 429 if code == "GMAIL_RATE_LIMITED" else 503
                raise APIError(
                    status_code,
                    code,
                    "Etiqueta en espera temporal por error previo de Gmail.",
                    details={"retry_after": retry_sec, "next_retry_at_utc": cp.next_retry_at_utc},
                    headers={"Retry-After": str(retry_sec)},
                )

        job_id = f"job_{uuid.uuid4().hex[:16]}"
        job_repo = SyncJobRepository(self.db)
        try:
            record = job_repo.create_job(
                job_id=job_id,
                account_id=acc.id,
                label_mapping_id=mapping_rec.id,
                label_id=norm_label,
                bank_code=norm_bank,
                mode=mode,
                batch_size=SERVER_FIXED_BATCH_SIZE,
                status="QUEUED",
                stage="QUEUED",
            )
        except ActiveLabelJobConflictError as exc:
            raise APIError(409, "JOB_ALREADY_RUNNING", str(exc)) from exc

        effective_batches = 1 if mode == "incremental" else int(max_batches)
        self._executor.submit(
            self._run_job_worker,
            job_id,
            acc.id,
            acc.email_address,
            mapping_rec,
            mode,
            effective_batches,
        )
        return record

    def _run_job_worker(
        self,
        job_id: str,
        account_id: int,
        account_email: str,
        mapping_rec,
        mode: str,
        max_batches: int,
    ) -> None:
        job_repo = SyncJobRepository(self.db)
        try:
            if self._shutdown_requested:
                job_repo.update_progress(
                    job_id,
                    status="FAILED",
                    stage="FAILED",
                    error_code="INTERRUPTED",
                    error_message="Job interrumpido durante el cierre del servidor.",
                    finished=True,
                )
                return

            job_repo.update_progress(job_id, status="RUNNING", stage="CONNECTING")
            gmail = self.gmail_factory()
            gmail.connect_from_saved_token()

            sync_service = SyncService(
                self.db,
                gmail_service=gmail,
                flow=BankFlowService(
                    registry=self.registry,
                    gmail_service=gmail,
                    db=self.db,
                    parser_version=PARSER_VERSION,
                ),
                parser_version=PARSER_VERSION,
            )

            cum_discovered = 0
            cum_skipped_known = 0
            cum_skipped_conflicts = 0
            cum_fetched = 0
            cum_new_tx = 0
            cum_non_tx = 0
            cum_errors = 0
            last_backfill_done = False

            for batch_idx in range(1, max_batches + 1):
                if self._shutdown_requested:
                    job_repo.update_progress(
                        job_id,
                        status="FAILED",
                        stage="FAILED",
                        error_code="INTERRUPTED",
                        error_message="Job interrumpido durante el cierre del servidor.",
                        finished=True,
                    )
                    return

                if batch_idx > 1 and job_repo.is_cancel_requested(job_id):
                    job_repo.update_progress(
                        job_id,
                        status="CANCELLED",
                        stage="CANCELLED",
                        finished=True,
                    )
                    return

                batch_mode = mode if batch_idx == 1 else ("backfill" if mode == "auto" else mode)
                last_stage_written: list[str] = [""]

                def _on_progress(stage: str, counters: dict[str, Any]) -> None:
                    # Escribir solo por cambio de etapa o avances de 10 mensajes dentro de CLEANING_PARSING
                    stage_changed = stage != last_stage_written[0]
                    is_item_tick = "fetched_and_processed" in counters
                    if not stage_changed and not is_item_tick:
                        return
                    last_stage_written[0] = stage
                    job_repo.update_progress(
                        job_id,
                        stage=stage,
                        batch_number=batch_idx,
                        discovered_ids=cum_discovered + int(counters.get("discovered_ids", 0)),
                        skipped_already_processed=cum_skipped_known
                        + int(counters.get("skipped_already_processed", 0)),
                        skipped_conflicts=cum_skipped_conflicts + int(counters.get("skipped_conflicts", 0)),
                        fetched_and_processed=cum_fetched + int(counters.get("fetched_and_processed", 0)),
                        new_transactions=cum_new_tx + int(counters.get("new_transactions", 0)),
                        non_transactional=cum_non_tx + int(counters.get("non_transactional", 0)),
                        errors_count=cum_errors + int(counters.get("errors_count", 0)),
                    )

                policy = SyncPolicy(
                    incremental_batch_size=SERVER_FIXED_BATCH_SIZE,
                    backfill_batch_size=SERVER_FIXED_BATCH_SIZE,
                    max_backfill_batches_per_cycle=1,
                    progress_item_interval=10,
                )
                report = sync_service.sync_label(
                    account_id,
                    account_email,
                    mapping_rec,
                    mode=batch_mode,
                    policy=policy,
                    ignore_cooldown=False,
                    drain_backfill=False,
                    progress_callback=_on_progress,
                )

                cum_discovered += report.discovered_ids
                cum_skipped_known += report.skipped_already_processed
                cum_skipped_conflicts += report.skipped_conflicts
                cum_fetched += report.fetched_and_processed
                cum_new_tx += report.new_transactions
                cum_non_tx += report.non_transactional
                cum_errors += report.errors_count
                last_backfill_done = report.backfill_completed

                if report.status == "ERROR":
                    job_repo.update_progress(
                        job_id,
                        status="FAILED",
                        stage="FAILED",
                        batch_number=batch_idx,
                        discovered_ids=cum_discovered,
                        skipped_already_processed=cum_skipped_known,
                        skipped_conflicts=cum_skipped_conflicts,
                        fetched_and_processed=cum_fetched,
                        new_transactions=cum_new_tx,
                        non_transactional=cum_non_tx,
                        errors_count=cum_errors,
                        backfill_completed=last_backfill_done,
                        error_code=report.error_code or "INTERNAL_ERROR",
                        error_message=report.message or "Fallo durante sincronizacion de lote.",
                        finished=True,
                    )
                    return

                # Verificar cancelacion cooperativa al cerrar cada lote de 50
                if job_repo.is_cancel_requested(job_id):
                    job_repo.update_progress(
                        job_id,
                        status="CANCELLED",
                        stage="CANCELLED",
                        batch_number=batch_idx,
                        discovered_ids=cum_discovered,
                        skipped_already_processed=cum_skipped_known,
                        skipped_conflicts=cum_skipped_conflicts,
                        fetched_and_processed=cum_fetched,
                        new_transactions=cum_new_tx,
                        non_transactional=cum_non_tx,
                        errors_count=cum_errors,
                        backfill_completed=last_backfill_done,
                        finished=True,
                    )
                    return

                job_repo.update_progress(
                    job_id,
                    batch_number=batch_idx,
                    discovered_ids=cum_discovered,
                    skipped_already_processed=cum_skipped_known,
                    skipped_conflicts=cum_skipped_conflicts,
                    fetched_and_processed=cum_fetched,
                    new_transactions=cum_new_tx,
                    non_transactional=cum_non_tx,
                    errors_count=cum_errors,
                    backfill_completed=last_backfill_done,
                )

                if mode in {"auto", "backfill"} and last_backfill_done:
                    break

            final_status = "CANCELLED" if job_repo.is_cancel_requested(job_id) else "COMPLETED"
            job_repo.update_progress(
                job_id,
                status=final_status,
                stage=final_status,
                backfill_completed=last_backfill_done,
                finished=True,
            )
            job_repo.prune_old_jobs(keep_last=100, max_age_days=30)
        except GmailAuthExpiredError as exc:
            job_repo.update_progress(
                job_id,
                status="FAILED",
                stage="FAILED",
                error_code="TOKEN_EXPIRED",
                error_message=str(exc),
                finished=True,
            )
        except GmailRateLimitError as exc:
            job_repo.update_progress(
                job_id,
                status="FAILED",
                stage="FAILED",
                error_code="GMAIL_RATE_LIMITED",
                error_message=str(exc),
                finished=True,
            )
        except GmailTransientError as exc:
            job_repo.update_progress(
                job_id,
                status="FAILED",
                stage="FAILED",
                error_code="GMAIL_UNAVAILABLE",
                error_message=str(exc),
                finished=True,
            )
        except BaseException as exc:
            job_repo.update_progress(
                job_id,
                status="FAILED",
                stage="FAILED",
                error_code="INTERNAL_ERROR",
                error_message=f"{type(exc).__name__}: {exc}",
                finished=True,
            )

    def run_check_new(
        self,
        *,
        account_email: str | None = None,
        label_id: str | None = None,
    ) -> SyncCheckNewResponse:
        """Chequeo rapido incremental (sincrono) con exclusiones atomicas contra jobs activos."""
        now_iso = datetime.now(timezone.utc).isoformat()
        if not self._check_new_lock.acquire(blocking=False):
            return SyncCheckNewResponse(
                checked_at_utc=now_iso,
                in_progress=True,
                has_updates=False,
                new_transactions=0,
                skipped=0,
                skipped_labels=[],
                label_reports=[],
            )

        try:
            acc = resolve_account(self.container, account_email)
            acc_repo = AccountRepository(self.db)
            mappings = acc_repo.list_label_mappings(acc.id, active_only=True)
            if label_id is not None:
                norm_lid = label_id.strip()
                mappings = [m for m in mappings if m.label_id == norm_lid]

            if not mappings:
                return SyncCheckNewResponse(
                    checked_at_utc=now_iso,
                    in_progress=False,
                    has_updates=False,
                    new_transactions=0,
                    skipped=0,
                    skipped_labels=[],
                    label_reports=[],
                )

            gmail = self.gmail_factory()
            gmail.connect_from_saved_token()
            sync_service = SyncService(
                self.db,
                gmail_service=gmail,
                flow=BankFlowService(
                    registry=self.registry,
                    gmail_service=gmail,
                    db=self.db,
                    parser_version=PARSER_VERSION,
                ),
                parser_version=PARSER_VERSION,
            )
            job_repo = SyncJobRepository(self.db)

            skipped_labels: list[SkippedLabelInCheckOut] = []
            label_reports: list[SyncCheckLabelReportOut] = []
            total_new_tx = 0
            total_skipped = 0

            policy = SyncPolicy(
                incremental_batch_size=SERVER_FIXED_BATCH_SIZE,
                max_fallback_messages=100,
                max_incremental_wall_seconds=20.0,
            )

            for m in mappings:
                ephemeral_id = f"chk_{uuid.uuid4().hex[:12]}"
                try:
                    job_repo.create_job(
                        job_id=ephemeral_id,
                        account_id=acc.id,
                        label_mapping_id=m.id,
                        label_id=m.label_id,
                        bank_code=m.bank_code,
                        mode="incremental",
                        batch_size=SERVER_FIXED_BATCH_SIZE,
                        status="RUNNING",
                        stage="CHECK_NEW",
                    )
                except ActiveLabelJobConflictError:
                    skipped_labels.append(
                        SkippedLabelInCheckOut(
                            label_id=m.label_id,
                            label_name=m.label_name,
                            reason="JOB_ALREADY_RUNNING",
                        )
                    )
                    continue

                try:
                    rep = sync_service.sync_label(
                        acc.id,
                        acc.email_address,
                        m,
                        mode="incremental",
                        policy=policy,
                        ignore_cooldown=False,
                        drain_backfill=False,
                    )
                finally:
                    job_repo.release_ephemeral_lock(ephemeral_id)

                if rep.error_code == "TOKEN_EXPIRED":
                    raise GmailAuthExpiredError(rep.message or "Sesion OAuth expirada.")

                if rep.mode_executed == "SKIPPED_COOLDOWN":
                    skipped_labels.append(
                        SkippedLabelInCheckOut(
                            label_id=m.label_id,
                            label_name=rep.label_name,
                            reason=rep.error_code or "GMAIL_UNAVAILABLE",
                            retry_after=rep.retry_after_seconds,
                        )
                    )
                    continue

                total_new_tx += rep.new_transactions
                total_skipped += rep.skipped_already_processed + rep.skipped_conflicts
                label_reports.append(
                    SyncCheckLabelReportOut(
                        label_id=rep.label_id,
                        label_name=rep.label_name,
                        bank_code=rep.bank_code,
                        status=rep.status,
                        discovered_ids=rep.discovered_ids,
                        skipped_already_processed=rep.skipped_already_processed,
                        skipped_conflicts=rep.skipped_conflicts,
                        fetched_and_processed=rep.fetched_and_processed,
                        new_transactions=rep.new_transactions,
                        non_transactional=rep.non_transactional,
                        errors_count=rep.errors_count,
                        error_code=rep.error_code,
                    )
                )

            return SyncCheckNewResponse(
                checked_at_utc=datetime.now(timezone.utc).isoformat(),
                in_progress=False,
                has_updates=total_new_tx > 0,
                new_transactions=total_new_tx,
                skipped=total_skipped,
                skipped_labels=skipped_labels,
                label_reports=label_reports,
            )
        finally:
            self._check_new_lock.release()

    def shutdown(self) -> None:
        self._shutdown_requested = True
        self._executor.shutdown(wait=False, cancel_futures=True)
        try:
            SyncJobRepository(self.db).mark_interrupted_on_startup()
        except Exception:
            pass
