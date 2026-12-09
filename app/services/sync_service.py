"""Servicio de sincronizacion automatica (incremental + backfill + reproceso) (Fase 6.3).

Principios respetados:
- Desarrollar para un banco, disenar para multiples bancos (`BankRegistry`).
- La etiqueta Gmail (`label_id`) determina que mensajes consultar; el banco asociado
  en `label_bank_mappings` determina como procesarlos via `BankFlowService`.
- Identidad compuesta `(account_id, email_id)`; nunca `thread_id`.
- Prefiltrado previo por lote en SQLite antes de descargar RAW desde Gmail.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import threading
import time
from typing import Any, Callable

from banks import create_default_registry
from config.settings import (
    PARSER_VERSION,
    SYNC_DEFAULT_BACKFILL_BATCH_SIZE,
    SYNC_DEFAULT_INCREMENTAL_BATCH_SIZE,
    SYNC_DEFAULT_POLL_SECONDS,
)
from models.bank import BankLabelMapping
from services.bank_service import BankFlowService
from services.gmail_service import (
    GmailAuthExpiredError,
    GmailRateLimitError,
    GmailService,
    GmailTransientError,
    _extract_http_status,
)
from storage.database import SQLiteDatabase
from storage.repositories.account_repo import AccountRepository, LabelMappingRecord
from storage.repositories.email_repo import EmailRepository
from storage.repositories.sync_checkpoint_repo import SyncCheckpointRecord, SyncCheckpointRepository


class SyncInProgressError(Exception):
    """Evita ejecuciones simultaneas solapadas sobre el mismo motor de sincronizacion."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _max_internal_ms(raw_messages: list[dict[str, Any]]) -> int | None:
    vals: list[int] = []
    for msg in raw_messages:
        raw_ms = msg.get("internalDate")
        if raw_ms is not None:
            try:
                vals.append(int(raw_ms))
            except (TypeError, ValueError):
                continue
    return max(vals) if vals else None


def _min_internal_ms(raw_messages: list[dict[str, Any]]) -> int | None:
    vals: list[int] = []
    for msg in raw_messages:
        raw_ms = msg.get("internalDate")
        if raw_ms is not None:
            try:
                vals.append(int(raw_ms))
            except (TypeError, ValueError):
                continue
    return min(vals) if vals else None


def _chunks(items: tuple[str, ...] | list[str], size: int) -> list[list[str]]:
    step = max(1, int(size))
    seq = list(items)
    return [seq[i:i + step] for i in range(0, len(seq), step)]


@dataclass(frozen=True)
class SyncPolicy:
    """Parametros configurables para sincronizacion incremental, backfill y reintentos."""

    incremental_batch_size: int = SYNC_DEFAULT_INCREMENTAL_BATCH_SIZE
    backfill_batch_size: int = SYNC_DEFAULT_BACKFILL_BATCH_SIZE
    max_backfill_batches_per_cycle: int = 1
    max_fallback_pages: int = 10
    max_fallback_messages: int = 100
    max_incremental_wall_seconds: float = 20.0
    consecutive_known_stop_threshold: int = 20
    progress_item_interval: int = 10
    reprocess_statuses: tuple[str, ...] = ("PARSE_ERROR", "SKIPPED_NOT_READY")
    reprocess_on_version_change: bool = False
    overlap_seconds: int = 86400
    retry_base_seconds: int = 60
    max_retry_seconds: int = 3600
    poll_interval_seconds: int = SYNC_DEFAULT_POLL_SECONDS


@dataclass(frozen=True)
class SyncLabelReport:
    """Resultado consolidado de sincronizar una etiqueta asociada en SQLite."""

    account_id: int
    label_mapping_id: int
    label_id: str
    label_name: str
    bank_code: str
    mode_executed: str
    discovered_ids: int
    skipped_already_processed: int
    skipped_conflicts: int
    fetched_and_processed: int
    new_transactions: int
    non_transactional: int
    errors_count: int
    backfill_completed: bool
    run_ids: tuple[str, ...]
    status: str
    message: str | None = None
    error_code: str | None = None
    retry_after_seconds: int | None = None


@dataclass(frozen=True)
class SyncCycleReport:
    """Resumen de un ciclo de sincronizacion sobre todas las etiquetas activas de una cuenta."""

    account_id: int
    account_email: str
    mode: str
    label_reports: tuple[SyncLabelReport, ...]
    total_discovered: int
    total_fetched: int
    total_new_transactions: int
    total_skipped: int
    total_errors: int
    duration_seconds: float


class SyncService:
    """Orquesta deteccion de correos nuevos, backfill historico y reprocesamiento."""

    def __init__(
        self,
        db: SQLiteDatabase,
        *,
        gmail_service: GmailService | None = None,
        flow: BankFlowService | None = None,
        parser_version: str = PARSER_VERSION,
        sleep_fn: Callable[[float], None] | None = None,
    ) -> None:
        self.db = db
        self.gmail = gmail_service or GmailService()
        self.parser_version = parser_version
        if flow is None:
            self.flow = BankFlowService(
                registry=create_default_registry(),
                gmail_service=self.gmail,
                db=db,
                parser_version=parser_version,
            )
        elif flow.db is db and flow.gmail is self.gmail:
            self.flow = flow
        else:
            self.flow = BankFlowService(
                registry=flow.registry,
                gmail_service=self.gmail,
                processor=flow.processor,
                db=db,
                parser_version=parser_version,
            )

        self.account_repo = AccountRepository(db)
        self.email_repo = EmailRepository(db)
        self.cp_repo = SyncCheckpointRepository(db, email_repo=self.email_repo)
        self._sync_lock = threading.Lock()
        self._sleep = sleep_fn or time.sleep

    def _process_id_batches(
        self,
        target_ids: tuple[str, ...] | list[str],
        mapping: BankLabelMapping,
        *,
        account_email: str,
        batch_size: int,
        sync_mode: str,
        reprocess: bool,
        progress_callback: Callable[[str, dict[str, Any]], None] | None = None,
        progress_interval: int = 10,
    ) -> tuple[list[str], int, int, int, int, int | None, int | None]:
        """Descarga RAW por lotes acotados, procesa y persiste; devuelve metricas y cotas."""
        run_ids: list[str] = []
        valid_tx = 0
        non_tx = 0
        err_cnt = 0
        processing_err_cnt = 0
        max_ms: int | None = None
        min_ms: int | None = None
        processed_so_far = 0

        for id_chunk in _chunks(target_ids, batch_size):
            if progress_callback is not None:
                progress_callback("FETCHING_RAW", {"batch_candidates": len(id_chunk)})
            raw_messages = self.gmail.get_messages_raw_batch(id_chunk)
            chunk_max = _max_internal_ms(raw_messages)
            chunk_min = _min_internal_ms(raw_messages)
            if chunk_max is not None:
                max_ms = chunk_max if max_ms is None else max(max_ms, chunk_max)
            if chunk_min is not None:
                min_ms = chunk_min if min_ms is None else min(min_ms, chunk_min)

            if progress_callback is not None:
                progress_callback("CLEANING_PARSING", {"fetched_and_processed": processed_so_far})

            def _on_item(idx: int, _total: int) -> None:
                if progress_callback is not None:
                    progress_callback(
                        "CLEANING_PARSING",
                        {"fetched_and_processed": processed_so_far + idx},
                    )

            batch_res = self.flow.run_full_pipeline(
                raw_messages,
                mapping,
                source="gmail",
                account_email=account_email,
                persist=True,
                reprocess=reprocess,
                sync_mode=sync_mode,
                on_item_processed=_on_item,
                progress_interval=progress_interval,
            )
            processed_so_far += len(raw_messages)
            run_ids.append(batch_res.run_id)
            valid_tx += batch_res.summary.valid_transactions
            non_tx += batch_res.summary.skipped_non_transactional
            processing_err_cnt += batch_res.summary.processing_errors
            err_cnt += batch_res.summary.parse_errors + batch_res.summary.processing_errors
            if progress_callback is not None:
                progress_callback(
                    "SAVING",
                    {
                        "fetched_and_processed": processed_so_far,
                        "new_transactions": valid_tx,
                        "non_transactional": non_tx,
                        "errors_count": err_cnt,
                    },
                )

        return run_ids, valid_tx, non_tx, err_cnt, processing_err_cnt, min_ms, max_ms

    def _run_incremental(
        self,
        cp: SyncCheckpointRecord,
        mapping: BankLabelMapping,
        *,
        account_id: int,
        account_email: str,
        policy: SyncPolicy,
        progress_callback: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        started_wall = time.monotonic()
        if progress_callback is not None:
            progress_callback("DISCOVERING", {})

        profile = self.gmail.get_profile()
        profile_history_id = str(profile.get("historyId") or "") or None

        candidate_ids: list[str] = []
        target_history_id = profile_history_id
        used_fallback = cp.last_history_id is None
        fallback_truncated = False

        if cp.last_history_id is not None:
            delta = self.gmail.list_history(cp.last_history_id, label_id=mapping.label_id)
            if delta.history_expired:
                used_fallback = True
            else:
                candidate_ids = list(delta.added_message_ids)
                if delta.latest_history_id:
                    target_history_id = delta.latest_history_id

        discovered = len(candidate_ids)
        skipped_known = 0
        skipped_conflict = 0
        to_fetch_new: list[str] = []
        to_fetch_reprocess: list[str] = []

        if not used_fallback:
            if candidate_ids:
                filtered = self.email_repo.filter_candidate_email_ids(
                    account_id,
                    cp.label_mapping_id,
                    candidate_ids,
                    bank_code=mapping.bank_code,
                    parser_version=self.parser_version,
                    reprocess_statuses=policy.reprocess_statuses,
                    reprocess_on_version_change=policy.reprocess_on_version_change,
                )
                to_fetch_new.extend(filtered.new_ids)
                to_fetch_reprocess.extend(filtered.reprocess_ids)
                skipped_known += len(filtered.already_processed_ids)
                skipped_conflict += len(filtered.conflict_ids)
        else:
            # Fallback acotado cuando no hay historyId o expiro (404)
            query: str | None = None
            if cp.newest_internal_date_ms is not None:
                after_epoch = max(0, (cp.newest_internal_date_ms // 1000) - policy.overlap_seconds)
                query = f"after:{after_epoch}"

            page_token: str | None = None
            seen_tokens: set[str] = set()
            known_streak = 0

            for _ in range(max(1, policy.max_fallback_pages)):
                if discovered >= policy.max_fallback_messages or (
                    time.monotonic() - started_wall >= policy.max_incremental_wall_seconds
                ):
                    fallback_truncated = True
                    break

                page = self.gmail.list_messages_page(
                    mapping.label_id,
                    max_results=policy.incremental_batch_size,
                    page_token=page_token,
                    query=query,
                )
                if not page.messages:
                    break

                page_ids = [str(m["id"]) for m in page.messages if m.get("id")]
                remaining_budget = max(1, policy.max_fallback_messages - discovered)
                if len(page_ids) > remaining_budget:
                    page_ids = page_ids[:remaining_budget]
                    fallback_truncated = True

                discovered += len(page_ids)
                filtered = self.email_repo.filter_candidate_email_ids(
                    account_id,
                    cp.label_mapping_id,
                    page_ids,
                    bank_code=mapping.bank_code,
                    parser_version=self.parser_version,
                    reprocess_statuses=policy.reprocess_statuses,
                    reprocess_on_version_change=policy.reprocess_on_version_change,
                )
                to_fetch_new.extend(filtered.new_ids)
                to_fetch_reprocess.extend(filtered.reprocess_ids)
                skipped_known += len(filtered.already_processed_ids)
                skipped_conflict += len(filtered.conflict_ids)

                if fallback_truncated:
                    break

                if not filtered.to_fetch_ids:
                    known_streak += len(page_ids)
                    if known_streak >= policy.consecutive_known_stop_threshold:
                        break
                else:
                    known_streak = 0

                if not page.next_page_token or page.next_page_token in seen_tokens:
                    break
                seen_tokens.add(page.next_page_token)
                page_token = page.next_page_token
            else:
                if page_token is not None:
                    fallback_truncated = True

        if progress_callback is not None:
            progress_callback(
                "DISCOVERING",
                {
                    "discovered_ids": discovered,
                    "skipped_already_processed": skipped_known,
                    "skipped_conflicts": skipped_conflict,
                },
            )

        run_ids: list[str] = []
        valid_tx = 0
        non_tx = 0
        err_cnt = 0
        processing_err_cnt = 0
        newest_ms = cp.newest_internal_date_ms

        if to_fetch_new:
            r_ids, v, nt, e, pe, _, max_ms = self._process_id_batches(
                to_fetch_new,
                mapping,
                account_email=account_email,
                batch_size=policy.incremental_batch_size,
                sync_mode="incremental",
                reprocess=False,
                progress_callback=progress_callback,
                progress_interval=policy.progress_item_interval,
            )
            run_ids.extend(r_ids)
            valid_tx += v
            non_tx += nt
            err_cnt += e
            processing_err_cnt += pe
            if max_ms is not None:
                newest_ms = max_ms if newest_ms is None else max(newest_ms, max_ms)

        if to_fetch_reprocess:
            r_ids, v, nt, e, pe, _, max_ms = self._process_id_batches(
                to_fetch_reprocess,
                mapping,
                account_email=account_email,
                batch_size=policy.incremental_batch_size,
                sync_mode="reprocess",
                reprocess=True,
                progress_callback=progress_callback,
                progress_interval=policy.progress_item_interval,
            )
            run_ids.extend(r_ids)
            valid_tx += v
            non_tx += nt
            err_cnt += e
            processing_err_cnt += pe
            if max_ms is not None:
                newest_ms = max_ms if newest_ms is None else max(newest_ms, max_ms)

        # Solo avanzar last_history_id si no hubo errores de procesamiento ni fallback truncado
        resolved_history_id = (
            target_history_id
            if (processing_err_cnt == 0 and not fallback_truncated)
            else cp.last_history_id
        )
        inc_status = "OK" if (err_cnt == 0 and not fallback_truncated) else "PARTIAL"
        self.cp_repo.mark_incremental_success(
            account_id,
            cp.label_mapping_id,
            label_id=mapping.label_id,
            last_history_id=resolved_history_id,
            newest_internal_date_ms=newest_ms,
            run_id=run_ids[-1] if run_ids else None,
            sync_status=inc_status,
        )

        return {
            "discovered": discovered,
            "skipped_known": skipped_known,
            "skipped_conflict": skipped_conflict,
            "fetched": len(to_fetch_new) + len(to_fetch_reprocess),
            "new_transactions": valid_tx,
            "non_transactional": non_tx,
            "errors": err_cnt,
            "run_ids": run_ids,
            "truncated": fallback_truncated,
        }

    def _fetch_backfill_page_resilient(
        self,
        label_id: str,
        *,
        account_id: int,
        label_mapping_id: int,
        max_results: int,
        page_token: str | None,
        before_epoch_sec: int | None,
        overlap_seconds: int,
    ):
        """Solicita una pagina de backfill conservando pageToken y usando `before:` al expirar."""
        if page_token is not None:
            try:
                return self.gmail.list_messages_page(
                    label_id,
                    max_results=max_results,
                    page_token=page_token,
                    query=None,
                ), None
            except Exception as exc:
                if _extract_http_status(exc) not in {400, 404}:
                    raise
                # Token expirado: recomputar cursor temporal desde correos persistidos o checkpoint
                resolved_before = before_epoch_sec
                if resolved_before is None:
                    min_ms, _ = self.email_repo.get_label_internal_date_bounds(account_id, label_mapping_id)
                    if min_ms is not None:
                        resolved_before = (min_ms // 1000) + overlap_seconds
                fallback_query = f"before:{resolved_before}" if resolved_before is not None else None
                return self.gmail.list_messages_page(
                    label_id,
                    max_results=max_results,
                    page_token=None,
                    query=fallback_query,
                ), fallback_query

        query = f"before:{before_epoch_sec}" if before_epoch_sec is not None else None
        return self.gmail.list_messages_page(
            label_id,
            max_results=max_results,
            page_token=None,
            query=query,
        ), query

    def _run_backfill(
        self,
        cp: SyncCheckpointRecord,
        mapping: BankLabelMapping,
        *,
        account_id: int,
        account_email: str,
        policy: SyncPolicy,
        max_batches: int,
        progress_callback: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        discovered = 0
        skipped_known = 0
        skipped_conflict = 0
        fetched = 0
        valid_tx = 0
        non_tx = 0
        err_cnt = 0
        run_ids: list[str] = []

        current_token = cp.backfill_page_token
        current_before = cp.backfill_before_epoch_sec
        completed = cp.backfill_completed
        active_query: str | None = None
        seen_tokens: set[str] = set()

        batches_done = 0
        while not completed and batches_done < max(1, max_batches):
            if progress_callback is not None:
                progress_callback("DISCOVERING", {"batch_number": batches_done + 1})
            # Avanzar paginas hasta recolectar hasta `backfill_batch_size` IDs por procesar o terminar
            pending_new: list[str] = []
            pending_reprocess: list[str] = []

            while len(pending_new) + len(pending_reprocess) < policy.backfill_batch_size:
                if active_query is not None and current_token is not None:
                    page = self.gmail.list_messages_page(
                        mapping.label_id,
                        max_results=policy.backfill_batch_size,
                        page_token=current_token,
                        query=active_query,
                    )
                else:
                    page, used_query = self._fetch_backfill_page_resilient(
                        mapping.label_id,
                        account_id=account_id,
                        label_mapping_id=cp.label_mapping_id,
                        max_results=policy.backfill_batch_size,
                        page_token=current_token,
                        before_epoch_sec=current_before,
                        overlap_seconds=policy.overlap_seconds,
                    )
                    active_query = used_query

                if not page.messages:
                    completed = True
                    current_token = None
                    break

                page_ids = [str(m["id"]) for m in page.messages if m.get("id")]
                discovered += len(page_ids)
                filtered = self.email_repo.filter_candidate_email_ids(
                    account_id,
                    cp.label_mapping_id,
                    page_ids,
                    bank_code=mapping.bank_code,
                    parser_version=self.parser_version,
                    reprocess_statuses=policy.reprocess_statuses,
                    reprocess_on_version_change=policy.reprocess_on_version_change,
                )
                pending_new.extend(filtered.new_ids)
                pending_reprocess.extend(filtered.reprocess_ids)
                skipped_known += len(filtered.already_processed_ids)
                skipped_conflict += len(filtered.conflict_ids)

                if not page.next_page_token or page.next_page_token in seen_tokens:
                    completed = True
                    current_token = None
                    break
                seen_tokens.add(page.next_page_token)
                current_token = page.next_page_token

                # Si esta pagina ya aporto mensajes por procesar, cerrar el bloque para respetar el tope de pagina
                if pending_new or pending_reprocess:
                    break

            if progress_callback is not None:
                progress_callback(
                    "DISCOVERING",
                    {
                        "discovered_ids": discovered,
                        "skipped_already_processed": skipped_known,
                        "skipped_conflicts": skipped_conflict,
                    },
                )

            batch_min_ms: int | None = None
            if pending_new:
                r_ids, v, nt, e, _, min_ms, _ = self._process_id_batches(
                    pending_new,
                    mapping,
                    account_email=account_email,
                    batch_size=policy.backfill_batch_size,
                    sync_mode="backfill",
                    reprocess=False,
                    progress_callback=progress_callback,
                    progress_interval=policy.progress_item_interval,
                )
                run_ids.extend(r_ids)
                fetched += len(pending_new)
                valid_tx += v
                non_tx += nt
                err_cnt += e
                if min_ms is not None:
                    batch_min_ms = min_ms

            if pending_reprocess:
                r_ids, v, nt, e, _, min_ms, _ = self._process_id_batches(
                    pending_reprocess,
                    mapping,
                    account_email=account_email,
                    batch_size=policy.backfill_batch_size,
                    sync_mode="reprocess",
                    reprocess=True,
                    progress_callback=progress_callback,
                    progress_interval=policy.progress_item_interval,
                )
                run_ids.extend(r_ids)
                fetched += len(pending_reprocess)
                valid_tx += v
                non_tx += nt
                err_cnt += e
                if min_ms is not None:
                    batch_min_ms = min_ms if batch_min_ms is None else min(batch_min_ms, min_ms)

            if batch_min_ms is not None and active_query is None:
                candidate_before = (batch_min_ms // 1000) + policy.overlap_seconds
                current_before = (
                    candidate_before
                    if current_before is None
                    else min(current_before, candidate_before)
                )

            # Conservar siempre backfill_page_token para que "Cargar siguientes 50" no repita paginas previas
            token_to_persist = None if completed else current_token
            self.cp_repo.advance_backfill(
                account_id,
                cp.label_mapping_id,
                label_id=mapping.label_id,
                page_token=token_to_persist,
                before_epoch_sec=current_before,
                completed=completed,
                run_id=run_ids[-1] if run_ids else None,
                sync_status="OK" if err_cnt == 0 else "PARTIAL",
            )
            batches_done += 1

        return {
            "discovered": discovered,
            "skipped_known": skipped_known,
            "skipped_conflict": skipped_conflict,
            "fetched": fetched,
            "new_transactions": valid_tx,
            "non_transactional": non_tx,
            "errors": err_cnt,
            "run_ids": run_ids,
            "completed": completed,
        }

    def sync_label(
        self,
        account_id: int,
        account_email: str,
        mapping_rec: LabelMappingRecord,
        *,
        mode: str = "auto",
        policy: SyncPolicy | None = None,
        ignore_cooldown: bool = False,
        drain_backfill: bool = False,
        progress_callback: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> SyncLabelReport:
        """Sincroniza una etiqueta asociada respetando BankRegistry, checkpoints e idempotencia."""
        cfg = policy or SyncPolicy()
        if mode not in {"auto", "incremental", "backfill"}:
            raise ValueError(f"Modo de sincronizacion invalido: '{mode}'.")

        # Validar banco registrado dinamicamente
        self.flow.registry.get(mapping_rec.bank_code)

        cp = self.cp_repo.bootstrap_from_stored_emails(
            account_id,
            mapping_rec.id,
            mapping_rec.label_id,
            overlap_seconds=cfg.overlap_seconds,
        )

        now = _utc_now()
        if not ignore_cooldown and cp.next_retry_at_utc and cp.next_retry_at_utc > now.isoformat():
            try:
                retry_dt = datetime.fromisoformat(cp.next_retry_at_utc)
                retry_sec = max(1, int((retry_dt - now).total_seconds()))
            except Exception:
                retry_sec = cfg.retry_base_seconds
            return SyncLabelReport(
                account_id=account_id,
                label_mapping_id=mapping_rec.id,
                label_id=mapping_rec.label_id,
                label_name=mapping_rec.label_name,
                bank_code=mapping_rec.bank_code,
                mode_executed="SKIPPED_COOLDOWN",
                discovered_ids=0,
                skipped_already_processed=0,
                skipped_conflicts=0,
                fetched_and_processed=0,
                new_transactions=0,
                non_transactional=0,
                errors_count=0,
                backfill_completed=cp.backfill_completed,
                run_ids=(),
                status="SKIPPED",
                message=f"En espera hasta {cp.next_retry_at_utc} por fallos previos ({cp.consecutive_failures}).",
                error_code=cp.last_error_code or "GMAIL_UNAVAILABLE",
                retry_after_seconds=retry_sec,
            )

        effective_name = mapping_rec.label_name
        try:
            if progress_callback is not None:
                progress_callback("CONNECTING", {})
            detail = self.gmail.get_label_detail_or_none(mapping_rec.label_id)
            if detail is None:
                self.account_repo.deactivate_label_mapping(account_id, mapping_rec.label_id)
                return SyncLabelReport(
                    account_id=account_id,
                    label_mapping_id=mapping_rec.id,
                    label_id=mapping_rec.label_id,
                    label_name=mapping_rec.label_name,
                    bank_code=mapping_rec.bank_code,
                    mode_executed="LABEL_DEACTIVATED",
                    discovered_ids=0,
                    skipped_already_processed=0,
                    skipped_conflicts=0,
                    fetched_and_processed=0,
                    new_transactions=0,
                    non_transactional=0,
                    errors_count=0,
                    backfill_completed=cp.backfill_completed,
                    run_ids=(),
                    status="SKIPPED",
                    message="Etiqueta no encontrada en Gmail (HTTP 404); desactivada sin borrar historial.",
                )

            gmail_name = str(detail.get("name") or "").strip()
            if gmail_name and gmail_name != mapping_rec.label_name:
                updated_map = self.account_repo.upsert_label_mapping(
                    account_id,
                    BankLabelMapping(
                        label_id=mapping_rec.label_id,
                        label_name=gmail_name,
                        bank_code=mapping_rec.bank_code,
                    ),
                )
                effective_name = updated_map.label_name

            domain_mapping = BankLabelMapping(
                label_id=mapping_rec.label_id,
                label_name=effective_name,
                bank_code=mapping_rec.bank_code,
            )

            discovered = 0
            skipped_known = 0
            skipped_conflict = 0
            fetched = 0
            valid_tx = 0
            non_tx = 0
            err_cnt = 0
            run_ids: list[str] = []
            modes_ran: list[str] = []

            if mode in {"auto", "incremental"}:
                inc_stats = self._run_incremental(
                    cp,
                    domain_mapping,
                    account_id=account_id,
                    account_email=account_email,
                    policy=cfg,
                    progress_callback=progress_callback,
                )
                modes_ran.append("INCREMENTAL")
                discovered += inc_stats["discovered"]
                skipped_known += inc_stats["skipped_known"]
                skipped_conflict += inc_stats["skipped_conflict"]
                fetched += inc_stats["fetched"]
                valid_tx += inc_stats["new_transactions"]
                non_tx += inc_stats["non_transactional"]
                err_cnt += inc_stats["errors"]
                run_ids.extend(inc_stats["run_ids"])
                cp = self.cp_repo.get_checkpoint(account_id, mapping_rec.id) or cp

            if mode in {"auto", "backfill"} and not cp.backfill_completed:
                max_batches = 10_000 if drain_backfill else cfg.max_backfill_batches_per_cycle
                bf_stats = self._run_backfill(
                    cp,
                    domain_mapping,
                    account_id=account_id,
                    account_email=account_email,
                    policy=cfg,
                    max_batches=max_batches,
                    progress_callback=progress_callback,
                )
                modes_ran.append("BACKFILL")
                discovered += bf_stats["discovered"]
                skipped_known += bf_stats["skipped_known"]
                skipped_conflict += bf_stats["skipped_conflict"]
                fetched += bf_stats["fetched"]
                valid_tx += bf_stats["new_transactions"]
                non_tx += bf_stats["non_transactional"]
                err_cnt += bf_stats["errors"]
                run_ids.extend(bf_stats["run_ids"])

            final_cp = self.cp_repo.get_checkpoint(account_id, mapping_rec.id) or cp
            return SyncLabelReport(
                account_id=account_id,
                label_mapping_id=mapping_rec.id,
                label_id=mapping_rec.label_id,
                label_name=effective_name,
                bank_code=mapping_rec.bank_code,
                mode_executed="+".join(modes_ran) if modes_ran else "SKIPPED",
                discovered_ids=discovered,
                skipped_already_processed=skipped_known,
                skipped_conflicts=skipped_conflict,
                fetched_and_processed=fetched,
                new_transactions=valid_tx,
                non_transactional=non_tx,
                errors_count=err_cnt,
                backfill_completed=final_cp.backfill_completed,
                run_ids=tuple(run_ids),
                status="OK" if err_cnt == 0 else "PARTIAL",
            )
        except GmailAuthExpiredError as exc:
            fail_mode = "BACKFILL" if mode == "backfill" else "INCREMENTAL"
            err_cp = self.cp_repo.record_failure(
                account_id,
                mapping_rec.id,
                label_id=mapping_rec.label_id,
                mode=fail_mode,
                error_code="TOKEN_EXPIRED",
                error_summary=str(exc),
                next_retry_at_utc=None,
            )
            return SyncLabelReport(
                account_id=account_id,
                label_mapping_id=mapping_rec.id,
                label_id=mapping_rec.label_id,
                label_name=effective_name,
                bank_code=mapping_rec.bank_code,
                mode_executed="ERROR",
                discovered_ids=0,
                skipped_already_processed=0,
                skipped_conflicts=0,
                fetched_and_processed=0,
                new_transactions=0,
                non_transactional=0,
                errors_count=1,
                backfill_completed=err_cp.backfill_completed,
                run_ids=(),
                status="ERROR",
                message=err_cp.last_error_summary,
                error_code="TOKEN_EXPIRED",
            )
        except GmailRateLimitError as exc:
            wait_sec = min(cfg.max_retry_seconds, cfg.retry_base_seconds * (2 ** cp.consecutive_failures))
            retry_at = (now + timedelta(seconds=wait_sec)).isoformat()
            fail_mode = "BACKFILL" if mode == "backfill" else "INCREMENTAL"
            err_cp = self.cp_repo.record_failure(
                account_id,
                mapping_rec.id,
                label_id=mapping_rec.label_id,
                mode=fail_mode,
                error_code="GMAIL_RATE_LIMITED",
                error_summary=str(exc),
                next_retry_at_utc=retry_at,
            )
            return SyncLabelReport(
                account_id=account_id,
                label_mapping_id=mapping_rec.id,
                label_id=mapping_rec.label_id,
                label_name=effective_name,
                bank_code=mapping_rec.bank_code,
                mode_executed="ERROR",
                discovered_ids=0,
                skipped_already_processed=0,
                skipped_conflicts=0,
                fetched_and_processed=0,
                new_transactions=0,
                non_transactional=0,
                errors_count=1,
                backfill_completed=err_cp.backfill_completed,
                run_ids=(),
                status="ERROR",
                message=err_cp.last_error_summary,
                error_code="GMAIL_RATE_LIMITED",
                retry_after_seconds=wait_sec,
            )
        except GmailTransientError as exc:
            wait_sec = min(cfg.max_retry_seconds, cfg.retry_base_seconds * (2 ** cp.consecutive_failures))
            retry_at = (now + timedelta(seconds=wait_sec)).isoformat()
            fail_mode = "BACKFILL" if mode == "backfill" else "INCREMENTAL"
            err_cp = self.cp_repo.record_failure(
                account_id,
                mapping_rec.id,
                label_id=mapping_rec.label_id,
                mode=fail_mode,
                error_code="GMAIL_UNAVAILABLE",
                error_summary=str(exc),
                next_retry_at_utc=retry_at,
            )
            return SyncLabelReport(
                account_id=account_id,
                label_mapping_id=mapping_rec.id,
                label_id=mapping_rec.label_id,
                label_name=effective_name,
                bank_code=mapping_rec.bank_code,
                mode_executed="ERROR",
                discovered_ids=0,
                skipped_already_processed=0,
                skipped_conflicts=0,
                fetched_and_processed=0,
                new_transactions=0,
                non_transactional=0,
                errors_count=1,
                backfill_completed=err_cp.backfill_completed,
                run_ids=(),
                status="ERROR",
                message=err_cp.last_error_summary,
                error_code="GMAIL_UNAVAILABLE",
                retry_after_seconds=wait_sec,
            )
        except Exception as exc:
            wait_sec = min(cfg.max_retry_seconds, cfg.retry_base_seconds * (2 ** cp.consecutive_failures))
            retry_at = (now + timedelta(seconds=wait_sec)).isoformat()
            fail_mode = "BACKFILL" if mode == "backfill" else "INCREMENTAL"
            err_cp = self.cp_repo.record_failure(
                account_id,
                mapping_rec.id,
                label_id=mapping_rec.label_id,
                mode=fail_mode,
                error_code="INTERNAL_ERROR",
                error_summary=f"{type(exc).__name__}: {exc}",
                next_retry_at_utc=retry_at,
            )
            return SyncLabelReport(
                account_id=account_id,
                label_mapping_id=mapping_rec.id,
                label_id=mapping_rec.label_id,
                label_name=effective_name,
                bank_code=mapping_rec.bank_code,
                mode_executed="ERROR",
                discovered_ids=0,
                skipped_already_processed=0,
                skipped_conflicts=0,
                fetched_and_processed=0,
                new_transactions=0,
                non_transactional=0,
                errors_count=1,
                backfill_completed=err_cp.backfill_completed,
                run_ids=(),
                status="ERROR",
                message=err_cp.last_error_summary,
                error_code="INTERNAL_ERROR",
                retry_after_seconds=wait_sec,
            )

    def sync_account(
        self,
        account_email: str,
        *,
        mode: str = "auto",
        policy: SyncPolicy | None = None,
        ignore_cooldown: bool = False,
        drain_backfill: bool = False,
    ) -> SyncCycleReport:
        """Sincroniza todas las etiquetas activas asociadas a una cuenta Gmail."""
        if not self._sync_lock.acquire(blocking=False):
            raise SyncInProgressError("Ya existe una sincronizacion en curso en esta instancia.")

        started = time.perf_counter()
        try:
            acc = self.account_repo.get_or_create_gmail_account(account_email)
            mappings = self.account_repo.list_label_mappings(acc.id, active_only=True)
            reports: list[SyncLabelReport] = []
            for mrec in mappings:
                reports.append(
                    self.sync_label(
                        acc.id,
                        acc.email_address,
                        mrec,
                        mode=mode,
                        policy=policy,
                        ignore_cooldown=ignore_cooldown,
                        drain_backfill=drain_backfill,
                    )
                )

            return SyncCycleReport(
                account_id=acc.id,
                account_email=acc.email_address,
                mode=mode,
                label_reports=tuple(reports),
                total_discovered=sum(r.discovered_ids for r in reports),
                total_fetched=sum(r.fetched_and_processed for r in reports),
                total_new_transactions=sum(r.new_transactions for r in reports),
                total_skipped=sum(r.skipped_already_processed + r.skipped_conflicts for r in reports),
                total_errors=sum(r.errors_count for r in reports),
                duration_seconds=time.perf_counter() - started,
            )
        finally:
            self._sync_lock.release()

    def run_polling_loop(
        self,
        account_email: str,
        *,
        policy: SyncPolicy | None = None,
        max_cycles: int | None = None,
        on_cycle: Callable[[int, SyncCycleReport], None] | None = None,
    ) -> list[SyncCycleReport]:
        """Ejecuta ciclos automaticos periodicos con detencion limpia ante Ctrl+C."""
        cfg = policy or SyncPolicy()
        results: list[SyncCycleReport] = []
        cycle = 0
        try:
            while max_cycles is None or cycle < max_cycles:
                cycle += 1
                report = self.sync_account(account_email, mode="auto", policy=cfg)
                results.append(report)
                if on_cycle is not None:
                    on_cycle(cycle, report)
                if max_cycles is not None and cycle >= max_cycles:
                    break
                self._sleep(max(1, cfg.poll_interval_seconds))
        except KeyboardInterrupt:
            pass
        return results
