"""Repositorio de auditoria de ejecuciones (`sync_runs`) (Fase 5.2)."""

from datetime import datetime, timezone
from typing import Any

from models.transaction import BatchRunResult
from storage.database import SQLiteDatabase


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class SyncRunRepository:
    """Registra y consulta corridas de procesamiento e importacion en `sync_runs`."""

    def __init__(self, db: SQLiteDatabase) -> None:
        self.db = db

    def save_run(
        self,
        batch_result: BatchRunResult,
        *,
        account_id: int,
        label_mapping_id: int | None,
        parser_version: str,
        sync_mode: str = "manual",
        started_at_utc: str | None = None,
        finished_at_utc: str | None = None,
    ) -> None:
        now = _utc_now_iso()
        started = started_at_utc or now
        finished = finished_at_utc or now
        s = batch_result.summary

        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO sync_runs (
                    run_id, account_id, label_mapping_id, source, sync_mode, status,
                    total_received, within_limit, unique_processed, duplicate_occurrences,
                    valid_transactions, skipped_non_transactional, skipped_not_ready,
                    skipped_incompatible, unsupported_type, parse_errors, processing_errors,
                    parser_version, started_at_utc, finished_at_utc
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    sync_mode = excluded.sync_mode,
                    status = excluded.status,
                    total_received = excluded.total_received,
                    within_limit = excluded.within_limit,
                    unique_processed = excluded.unique_processed,
                    duplicate_occurrences = excluded.duplicate_occurrences,
                    valid_transactions = excluded.valid_transactions,
                    skipped_non_transactional = excluded.skipped_non_transactional,
                    skipped_not_ready = excluded.skipped_not_ready,
                    skipped_incompatible = excluded.skipped_incompatible,
                    unsupported_type = excluded.unsupported_type,
                    parse_errors = excluded.parse_errors,
                    processing_errors = excluded.processing_errors,
                    parser_version = excluded.parser_version,
                    finished_at_utc = excluded.finished_at_utc;
                """,
                (
                    batch_result.run_id,
                    account_id,
                    label_mapping_id,
                    batch_result.source,
                    sync_mode,
                    s.status.value,
                    s.total_received,
                    s.within_limit,
                    s.unique_processed,
                    s.duplicate_occurrences,
                    s.valid_transactions,
                    s.skipped_non_transactional,
                    s.skipped_not_ready,
                    s.skipped_incompatible,
                    s.unsupported_type,
                    s.parse_errors,
                    s.processing_errors,
                    parser_version,
                    started,
                    finished,
                ),
            )

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        row = self.db.get_connection().execute(
            "SELECT * FROM sync_runs WHERE run_id = ?;",
            (run_id,),
        ).fetchone()
        return dict(row) if row is not None else None

    def list_runs(
        self,
        account_id: int,
        *,
        limit: int = 20,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        rows = self.db.get_connection().execute(
            """
            SELECT * FROM sync_runs
            WHERE account_id = ?
            ORDER BY started_at_utc DESC
            LIMIT ? OFFSET ?;
            """,
            (account_id, limit, offset),
        ).fetchall()
        return [dict(r) for r in rows]
