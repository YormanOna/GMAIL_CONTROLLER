"""Repositorio de checkpoints de sincronizacion por etiqueta Gmail (Fase 6.1)."""

from dataclasses import dataclass
from datetime import datetime, timezone

from storage.database import SQLiteDatabase
from storage.repositories.email_repo import EmailRepository
from storage.sanitizer import TextSanitizer


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class SyncCheckpointRecord:
    """Estado persistido de sincronizacion incremental y backfill para una etiqueta."""

    id: int
    account_id: int
    label_mapping_id: int
    label_id: str
    last_history_id: str | None
    newest_internal_date_ms: int | None
    backfill_page_token: str | None
    backfill_before_epoch_sec: int | None
    backfill_completed: bool
    last_sync_mode: str | None
    last_sync_status: str | None
    last_sync_run_id: str | None
    last_error_code: str | None
    last_error_summary: str | None
    consecutive_failures: int
    next_retry_at_utc: str | None
    last_synced_at_utc: str | None
    created_at_utc: str
    updated_at_utc: str


class SyncCheckpointRepository:
    """Administra `sync_checkpoints` en SQLite sin logica especifica de bancos ni de Gmail."""

    def __init__(
        self,
        db: SQLiteDatabase,
        sanitizer: TextSanitizer | None = None,
        email_repo: EmailRepository | None = None,
    ) -> None:
        self.db = db
        self.sanitizer = sanitizer or TextSanitizer()
        self.email_repo = email_repo or EmailRepository(db, sanitizer=self.sanitizer)

    @staticmethod
    def _row_to_record(row) -> SyncCheckpointRecord:
        return SyncCheckpointRecord(
            id=int(row["id"]),
            account_id=int(row["account_id"]),
            label_mapping_id=int(row["label_mapping_id"]),
            label_id=str(row["label_id"]),
            last_history_id=row["last_history_id"],
            newest_internal_date_ms=(
                int(row["newest_internal_date_ms"]) if row["newest_internal_date_ms"] is not None else None
            ),
            backfill_page_token=row["backfill_page_token"],
            backfill_before_epoch_sec=(
                int(row["backfill_before_epoch_sec"]) if row["backfill_before_epoch_sec"] is not None else None
            ),
            backfill_completed=bool(row["backfill_completed"]),
            last_sync_mode=row["last_sync_mode"],
            last_sync_status=row["last_sync_status"],
            last_sync_run_id=row["last_sync_run_id"],
            last_error_code=row["last_error_code"] if "last_error_code" in row.keys() else None,
            last_error_summary=row["last_error_summary"],
            consecutive_failures=int(row["consecutive_failures"]),
            next_retry_at_utc=row["next_retry_at_utc"],
            last_synced_at_utc=row["last_synced_at_utc"],
            created_at_utc=str(row["created_at_utc"]),
            updated_at_utc=str(row["updated_at_utc"]),
        )

    def get_checkpoint(self, account_id: int, label_mapping_id: int) -> SyncCheckpointRecord | None:
        row = self.db.get_connection().execute(
            "SELECT * FROM sync_checkpoints WHERE account_id = ? AND label_mapping_id = ?;",
            (account_id, label_mapping_id),
        ).fetchone()
        return self._row_to_record(row) if row is not None else None

    def get_or_create_checkpoint(
        self,
        account_id: int,
        label_mapping_id: int,
        label_id: str,
    ) -> SyncCheckpointRecord:
        existing = self.get_checkpoint(account_id, label_mapping_id)
        norm_label = label_id.strip()
        now = _utc_now_iso()
        if existing is not None:
            if norm_label and existing.label_id != norm_label:
                with self.db.transaction() as conn:
                    conn.execute(
                        "UPDATE sync_checkpoints SET label_id = ?, updated_at_utc = ? WHERE id = ?;",
                        (norm_label, now, existing.id),
                    )
                updated = self.get_checkpoint(account_id, label_mapping_id)
                assert updated is not None
                return updated
            return existing

        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO sync_checkpoints (
                    account_id, label_mapping_id, label_id, created_at_utc, updated_at_utc
                )
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(account_id, label_mapping_id) DO NOTHING;
                """,
                (account_id, label_mapping_id, norm_label, now, now),
            )
        created = self.get_checkpoint(account_id, label_mapping_id)
        assert created is not None
        return created

    def list_checkpoints_by_account(self, account_id: int) -> list[SyncCheckpointRecord]:
        rows = self.db.get_connection().execute(
            "SELECT * FROM sync_checkpoints WHERE account_id = ? ORDER BY id ASC;",
            (account_id,),
        ).fetchall()
        return [self._row_to_record(r) for r in rows]

    def list_pending_backfill(
        self,
        account_id: int,
        *,
        now_utc: str | None = None,
    ) -> list[SyncCheckpointRecord]:
        """Devuelve etiquetas con backfill pendiente y listas para reintento."""
        cutoff = now_utc or _utc_now_iso()
        rows = self.db.get_connection().execute(
            """
            SELECT * FROM sync_checkpoints
            WHERE account_id = ?
              AND backfill_completed = 0
              AND (next_retry_at_utc IS NULL OR next_retry_at_utc <= ?)
            ORDER BY id ASC;
            """,
            (account_id, cutoff),
        ).fetchall()
        return [self._row_to_record(r) for r in rows]

    def mark_incremental_success(
        self,
        account_id: int,
        label_mapping_id: int,
        *,
        label_id: str | None = None,
        last_history_id: str | None = None,
        newest_internal_date_ms: int | None = None,
        run_id: str | None = None,
        sync_status: str = "OK",
    ) -> SyncCheckpointRecord:
        if label_id:
            current = self.get_or_create_checkpoint(account_id, label_mapping_id, label_id)
        else:
            current = self.get_checkpoint(account_id, label_mapping_id)
            if current is None:
                raise LookupError("No existe checkpoint previo y no se indico label_id.")

        resolved_history = last_history_id if last_history_id is not None else current.last_history_id
        resolved_newest = current.newest_internal_date_ms
        if newest_internal_date_ms is not None:
            resolved_newest = (
                newest_internal_date_ms
                if resolved_newest is None
                else max(resolved_newest, int(newest_internal_date_ms))
            )

        now = _utc_now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                UPDATE sync_checkpoints
                SET last_history_id = ?,
                    newest_internal_date_ms = ?,
                    last_sync_mode = 'INCREMENTAL',
                    last_sync_status = ?,
                    last_sync_run_id = ?,
                    last_error_code = NULL,
                    last_error_summary = NULL,
                    consecutive_failures = 0,
                    next_retry_at_utc = NULL,
                    last_synced_at_utc = ?,
                    updated_at_utc = ?
                WHERE id = ?;
                """,
                (
                    resolved_history,
                    resolved_newest,
                    sync_status,
                    run_id,
                    now,
                    now,
                    current.id,
                ),
            )
        updated = self.get_checkpoint(account_id, label_mapping_id)
        assert updated is not None
        return updated

    def advance_backfill(
        self,
        account_id: int,
        label_mapping_id: int,
        *,
        label_id: str | None = None,
        page_token: str | None,
        before_epoch_sec: int | None,
        completed: bool,
        run_id: str | None = None,
        sync_status: str = "OK",
    ) -> SyncCheckpointRecord:
        if label_id:
            current = self.get_or_create_checkpoint(account_id, label_mapping_id, label_id)
        else:
            current = self.get_checkpoint(account_id, label_mapping_id)
            if current is None:
                raise LookupError("No existe checkpoint previo y no se indico label_id.")

        resolved_before = current.backfill_before_epoch_sec
        if before_epoch_sec is not None:
            resolved_before = (
                int(before_epoch_sec)
                if resolved_before is None
                else min(resolved_before, int(before_epoch_sec))
            )

        now = _utc_now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                UPDATE sync_checkpoints
                SET backfill_page_token = ?,
                    backfill_before_epoch_sec = ?,
                    backfill_completed = ?,
                    last_sync_mode = 'BACKFILL',
                    last_sync_status = ?,
                    last_sync_run_id = ?,
                    last_error_code = NULL,
                    last_error_summary = NULL,
                    consecutive_failures = 0,
                    next_retry_at_utc = NULL,
                    last_synced_at_utc = ?,
                    updated_at_utc = ?
                WHERE id = ?;
                """,
                (
                    None if completed else page_token,
                    resolved_before,
                    1 if completed else 0,
                    sync_status,
                    run_id,
                    now,
                    now,
                    current.id,
                ),
            )
        updated = self.get_checkpoint(account_id, label_mapping_id)
        assert updated is not None
        return updated

    def record_failure(
        self,
        account_id: int,
        label_mapping_id: int,
        *,
        label_id: str | None = None,
        mode: str,
        error_summary: str,
        error_code: str | None = None,
        next_retry_at_utc: str | None = None,
    ) -> SyncCheckpointRecord:
        if label_id:
            current = self.get_or_create_checkpoint(account_id, label_mapping_id, label_id)
        else:
            current = self.get_checkpoint(account_id, label_mapping_id)
            if current is None:
                raise LookupError("No existe checkpoint previo y no se indico label_id.")

        safe_error = self.sanitizer.sanitize_text(error_summary, is_security_context=True) or "Error de sincronizacion"
        if len(safe_error) > 500:
            safe_error = safe_error[:497] + "..."

        now = _utc_now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                UPDATE sync_checkpoints
                SET last_sync_mode = ?,
                    last_sync_status = 'ERROR',
                    last_error_code = ?,
                    last_error_summary = ?,
                    consecutive_failures = consecutive_failures + 1,
                    next_retry_at_utc = ?,
                    updated_at_utc = ?
                WHERE id = ?;
                """,
                (
                    mode,
                    error_code,
                    safe_error,
                    next_retry_at_utc,
                    now,
                    current.id,
                ),
            )
        updated = self.get_checkpoint(account_id, label_mapping_id)
        assert updated is not None
        return updated

    def bootstrap_from_stored_emails(
        self,
        account_id: int,
        label_mapping_id: int,
        label_id: str,
        *,
        overlap_seconds: int = 86400,
    ) -> SyncCheckpointRecord:
        """Inicializa cursores temporales desde correos ya guardados (sin tocar `email_bodies`)."""
        current = self.get_or_create_checkpoint(account_id, label_mapping_id, label_id)
        min_ms, max_ms = self.email_repo.get_label_internal_date_bounds(account_id, label_mapping_id)
        if min_ms is None and max_ms is None:
            return current

        new_newest = current.newest_internal_date_ms
        if max_ms is not None:
            new_newest = max_ms if new_newest is None else max(new_newest, max_ms)

        new_before = current.backfill_before_epoch_sec
        if min_ms is not None and new_before is None and not current.backfill_completed:
            new_before = (min_ms // 1000) + int(overlap_seconds)

        if new_newest == current.newest_internal_date_ms and new_before == current.backfill_before_epoch_sec:
            return current

        now = _utc_now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                UPDATE sync_checkpoints
                SET newest_internal_date_ms = ?,
                    backfill_before_epoch_sec = ?,
                    updated_at_utc = ?
                WHERE id = ?;
                """,
                (new_newest, new_before, now, current.id),
            )
        updated = self.get_checkpoint(account_id, label_mapping_id)
        assert updated is not None
        return updated
