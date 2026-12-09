"""Repositorio de persistencia de jobs de sincronizacion en SQLite (Fase 7.1)."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import sqlite3

from storage.database import SQLiteDatabase
from storage.sanitizer import TextSanitizer


class ActiveLabelJobConflictError(Exception):
    """Se produce cuando ya existe un job QUEUED o RUNNING para la misma etiqueta."""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class SyncJobRecord:
    """Estado persistido de un job en segundo plano para la UI y recuperacion tras reinicio."""

    job_id: str
    account_id: int
    label_mapping_id: int
    label_id: str
    bank_code: str
    mode: str
    batch_size: int
    status: str
    stage: str
    batch_number: int
    discovered_ids: int
    skipped_already_processed: int
    skipped_conflicts: int
    fetched_and_processed: int
    new_transactions: int
    non_transactional: int
    errors_count: int
    backfill_completed: bool
    cancel_requested: bool
    error_code: str | None
    error_message: str | None
    started_at_utc: str
    finished_at_utc: str | None
    updated_at_utc: str


class SyncJobRepository:
    """Administra `sync_jobs` en transacciones breves con sanitizacion de errores."""

    def __init__(
        self,
        db: SQLiteDatabase,
        sanitizer: TextSanitizer | None = None,
    ) -> None:
        self.db = db
        self.sanitizer = sanitizer or TextSanitizer()

    @staticmethod
    def _row_to_record(row) -> SyncJobRecord:
        return SyncJobRecord(
            job_id=str(row["job_id"]),
            account_id=int(row["account_id"]),
            label_mapping_id=int(row["label_mapping_id"]),
            label_id=str(row["label_id"]),
            bank_code=str(row["bank_code"]),
            mode=str(row["mode"]),
            batch_size=int(row["batch_size"]),
            status=str(row["status"]),
            stage=str(row["stage"]),
            batch_number=int(row["batch_number"]),
            discovered_ids=int(row["discovered_ids"]),
            skipped_already_processed=int(row["skipped_already_processed"]),
            skipped_conflicts=int(row["skipped_conflicts"]),
            fetched_and_processed=int(row["fetched_and_processed"]),
            new_transactions=int(row["new_transactions"]),
            non_transactional=int(row["non_transactional"]),
            errors_count=int(row["errors_count"]),
            backfill_completed=bool(row["backfill_completed"]),
            cancel_requested=bool(row["cancel_requested"]),
            error_code=row["error_code"],
            error_message=row["error_message"],
            started_at_utc=str(row["started_at_utc"]),
            finished_at_utc=row["finished_at_utc"],
            updated_at_utc=str(row["updated_at_utc"]),
        )

    def create_job(
        self,
        *,
        job_id: str,
        account_id: int,
        label_mapping_id: int,
        label_id: str,
        bank_code: str,
        mode: str,
        batch_size: int = 50,
        status: str = "QUEUED",
        stage: str = "QUEUED",
    ) -> SyncJobRecord:
        """Crea un job con bloqueo atomico BEGIN IMMEDIATE e indice parcial unico por label_id."""
        now = _utc_now_iso()
        norm_label = label_id.strip()
        try:
            with self.db.transaction(immediate=True) as conn:
                conn.execute(
                    """
                    INSERT INTO sync_jobs (
                        job_id, account_id, label_mapping_id, label_id, bank_code,
                        mode, batch_size, status, stage, started_at_utc, updated_at_utc
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        job_id,
                        account_id,
                        label_mapping_id,
                        norm_label,
                        bank_code.strip().lower(),
                        mode,
                        int(batch_size),
                        status,
                        stage,
                        now,
                        now,
                    ),
                )
        except sqlite3.IntegrityError as exc:
            if "uq_sync_jobs_active_label" in str(exc) or "sync_jobs.label_id" in str(exc):
                raise ActiveLabelJobConflictError(
                    f"Ya existe una sincronizacion activa para la etiqueta '{norm_label}'."
                ) from exc
            raise
        rec = self.get_job(job_id)
        assert rec is not None
        return rec

    def get_job(self, job_id: str) -> SyncJobRecord | None:
        row = self.db.get_connection().execute(
            "SELECT * FROM sync_jobs WHERE job_id = ?;",
            (job_id,),
        ).fetchone()
        return self._row_to_record(row) if row is not None else None

    def get_active_job_for_label(self, label_id: str) -> SyncJobRecord | None:
        row = self.db.get_connection().execute(
            """
            SELECT * FROM sync_jobs
            WHERE label_id = ? AND status IN ('QUEUED', 'RUNNING')
            ORDER BY started_at_utc DESC
            LIMIT 1;
            """,
            (label_id.strip(),),
        ).fetchone()
        return self._row_to_record(row) if row is not None else None

    def list_active_label_ids(self) -> set[str]:
        rows = self.db.get_connection().execute(
            "SELECT DISTINCT label_id FROM sync_jobs WHERE status IN ('QUEUED', 'RUNNING');"
        ).fetchall()
        return {str(r["label_id"]) for r in rows}

    def list_jobs(
        self,
        account_id: int,
        *,
        limit: int = 20,
        offset: int = 0,
        include_ephemeral_checks: bool = False,
    ) -> list[SyncJobRecord]:
        clause = "account_id = ?"
        if not include_ephemeral_checks:
            clause += " AND job_id NOT LIKE 'chk_%'"
        rows = self.db.get_connection().execute(
            f"""
            SELECT * FROM sync_jobs
            WHERE {clause}
            ORDER BY started_at_utc DESC
            LIMIT ? OFFSET ?;
            """,
            (account_id, int(limit), int(offset)),
        ).fetchall()
        return [self._row_to_record(r) for r in rows]

    def update_progress(
        self,
        job_id: str,
        *,
        status: str | None = None,
        stage: str | None = None,
        batch_number: int | None = None,
        discovered_ids: int | None = None,
        skipped_already_processed: int | None = None,
        skipped_conflicts: int | None = None,
        fetched_and_processed: int | None = None,
        new_transactions: int | None = None,
        non_transactional: int | None = None,
        errors_count: int | None = None,
        backfill_completed: bool | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
        finished: bool = False,
    ) -> SyncJobRecord:
        now = _utc_now_iso()
        sets: list[str] = ["updated_at_utc = ?"]
        params: list = [now]

        if status is not None:
            sets.append("status = ?")
            params.append(status)
        if stage is not None:
            sets.append("stage = ?")
            params.append(stage)
        if batch_number is not None:
            sets.append("batch_number = ?")
            params.append(int(batch_number))
        if discovered_ids is not None:
            sets.append("discovered_ids = ?")
            params.append(int(discovered_ids))
        if skipped_already_processed is not None:
            sets.append("skipped_already_processed = ?")
            params.append(int(skipped_already_processed))
        if skipped_conflicts is not None:
            sets.append("skipped_conflicts = ?")
            params.append(int(skipped_conflicts))
        if fetched_and_processed is not None:
            sets.append("fetched_and_processed = ?")
            params.append(int(fetched_and_processed))
        if new_transactions is not None:
            sets.append("new_transactions = ?")
            params.append(int(new_transactions))
        if non_transactional is not None:
            sets.append("non_transactional = ?")
            params.append(int(non_transactional))
        if errors_count is not None:
            sets.append("errors_count = ?")
            params.append(int(errors_count))
        if backfill_completed is not None:
            sets.append("backfill_completed = ?")
            params.append(1 if backfill_completed else 0)
        if error_code is not None:
            sets.append("error_code = ?")
            params.append(error_code)
        if error_message is not None:
            safe_err = self.sanitizer.sanitize_text(error_message, is_security_context=True) or ""
            sets.append("error_message = ?")
            params.append(safe_err[:500])
        if finished:
            sets.append("finished_at_utc = ?")
            params.append(now)

        params.append(job_id)
        with self.db.transaction() as conn:
            conn.execute(
                f"UPDATE sync_jobs SET {', '.join(sets)} WHERE job_id = ?;",
                params,
            )
        updated = self.get_job(job_id)
        assert updated is not None
        return updated

    def request_cancel(self, job_id: str) -> bool:
        now = _utc_now_iso()
        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE sync_jobs
                SET cancel_requested = 1, updated_at_utc = ?
                WHERE job_id = ? AND status IN ('QUEUED', 'RUNNING');
                """,
                (now, job_id),
            )
            return cur.rowcount > 0

    def is_cancel_requested(self, job_id: str) -> bool:
        row = self.db.get_connection().execute(
            "SELECT cancel_requested FROM sync_jobs WHERE job_id = ?;",
            (job_id,),
        ).fetchone()
        return bool(row["cancel_requested"]) if row is not None else False

    def count_jobs(self, account_id: int, *, include_ephemeral_checks: bool = False) -> int:
        clause = "account_id = ?"
        if not include_ephemeral_checks:
            clause += " AND job_id NOT LIKE 'chk_%'"
        row = self.db.get_connection().execute(
            f"SELECT COUNT(*) FROM sync_jobs WHERE {clause};",
            (account_id,),
        ).fetchone()
        return int(row[0]) if row is not None else 0

    def release_ephemeral_lock(self, job_id: str) -> None:
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM sync_jobs WHERE job_id = ?;", (job_id,))

    def prune_old_jobs(self, *, keep_last: int = 100, max_age_days: int = 30) -> int:
        """Elimina jobs finalizados que excedan la ventana de retencion configurada."""
        cutoff_iso = (datetime.now(timezone.utc) - timedelta(days=max(1, int(max_age_days)))).isoformat()
        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                DELETE FROM sync_jobs
                WHERE status NOT IN ('QUEUED', 'RUNNING')
                  AND (
                    started_at_utc < ?
                    OR job_id NOT IN (
                        SELECT job_id FROM sync_jobs
                        ORDER BY started_at_utc DESC
                        LIMIT ?
                    )
                  );
                """,
                (cutoff_iso, max(1, int(keep_last))),
            )
            return max(0, cur.rowcount)

    def mark_interrupted_on_startup(self) -> int:
        """Marca jobs QUEUED/RUNNING huerfanos de ejecuciones previas como FAILED (INTERRUPTED)."""
        now = _utc_now_iso()
        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE sync_jobs
                SET status = 'FAILED',
                    stage = 'FAILED',
                    error_code = 'INTERRUPTED',
                    error_message = 'Job interrumpido al reiniciar el servidor.',
                    finished_at_utc = ?,
                    updated_at_utc = ?
                WHERE status IN ('QUEUED', 'RUNNING');
                """,
                (now, now),
            )
            return max(0, cur.rowcount)
