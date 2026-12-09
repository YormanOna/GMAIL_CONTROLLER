"""Repositorio de correos, cuerpos sanitizados perezosos y asociacion multi-etiqueta (Fase 5.2)."""

from dataclasses import dataclass
from datetime import datetime, timezone
import json
from typing import Any, Iterable

from models.email_message import EmailMessage
from storage.database import SQLiteDatabase
from storage.sanitizer import TextSanitizer

_CHUNK_SIZE = 500
STATUS_BANK_CONFLICT = "BANK_CONFLICT"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _chunks(items: list[str], size: int = _CHUNK_SIZE) -> Iterable[list[str]]:
    for idx in range(0, len(items), size):
        yield items[idx:idx + size]


@dataclass(frozen=True)
class EmailStorageEntry:
    """Unidad de entrada para persistencia por lotes en `emails` y `email_label_mappings`."""

    email: EmailMessage
    validation_status: str
    notification_type: str
    is_transactional: bool
    cleaning_status: str
    parse_status: str
    parse_errors: tuple[str, ...] = ()
    is_security: bool = False


@dataclass(frozen=True)
class EmailBatchSaveReport:
    emails_inserted: int
    emails_existing: int
    bodies_inserted: int
    mappings_upserted: int
    bank_conflicts: tuple[str, ...] = ()


@dataclass(frozen=True)
class EmailCandidateFilterResult:
    """Clasificacion previa de IDs candidatos antes de descargar RAW desde Gmail."""

    new_ids: tuple[str, ...]
    reprocess_ids: tuple[str, ...]
    already_processed_ids: tuple[str, ...]
    conflict_ids: tuple[str, ...]

    @property
    def to_fetch_ids(self) -> tuple[str, ...]:
        return self.new_ids + self.reprocess_ids


class EmailRepository:
    """Gestiona `emails`, `email_bodies` (carga perezosa) y `email_label_mappings` sin consultas N+1."""

    def __init__(
        self,
        db: SQLiteDatabase,
        sanitizer: TextSanitizer | None = None,
    ) -> None:
        self.db = db
        self.sanitizer = sanitizer or TextSanitizer()

    def _fetch_existing_email_ids(self, account_id: int, email_ids: list[str]) -> set[str]:
        existing: set[str] = set()
        conn = self.db.get_connection()
        for batch in _chunks(email_ids):
            placeholders = ",".join("?" for _ in batch)
            rows = conn.execute(
                f"SELECT email_id FROM emails WHERE account_id = ? AND email_id IN ({placeholders});",
                [account_id, *batch],
            ).fetchall()
            existing.update(str(r["email_id"]) for r in rows)
        return existing

    def _fetch_existing_banks_by_email(
        self,
        account_id: int,
        email_ids: list[str],
    ) -> dict[str, set[str]]:
        banks_map: dict[str, set[str]] = {}
        conn = self.db.get_connection()
        for batch in _chunks(email_ids):
            placeholders = ",".join("?" for _ in batch)
            rows = conn.execute(
                f"SELECT email_id, bank_code FROM email_label_mappings "
                f"WHERE account_id = ? AND email_id IN ({placeholders});",
                [account_id, *batch],
            ).fetchall()
            for row in rows:
                eid = str(row["email_id"])
                banks_map.setdefault(eid, set()).add(str(row["bank_code"]))
        return banks_map

    def get_processed_status_map(
        self,
        account_id: int,
        label_mapping_id: int,
        email_ids: list[str],
    ) -> dict[str, tuple[str, str]]:
        """Devuelve {email_id: (parse_status, parser_version)} en consultas por bloques."""
        result: dict[str, tuple[str, str]] = {}
        if not email_ids:
            return result
        conn = self.db.get_connection()
        for batch in _chunks(email_ids):
            placeholders = ",".join("?" for _ in batch)
            rows = conn.execute(
                f"SELECT email_id, parse_status, parser_version "
                f"FROM email_label_mappings "
                f"WHERE account_id = ? AND label_mapping_id = ? AND email_id IN ({placeholders});",
                [account_id, label_mapping_id, *batch],
            ).fetchall()
            for row in rows:
                result[str(row["email_id"])] = (
                    str(row["parse_status"]),
                    str(row["parser_version"]),
                )
        return result

    def save_batch(
        self,
        entries: list[EmailStorageEntry],
        *,
        account_id: int,
        label_mapping_id: int,
        label_id: str,
        bank_code: str,
        parser_version: str,
        run_id: str,
    ) -> EmailBatchSaveReport:
        """Persiste un lote completo mediante executemany en una sola transaccion breve."""
        if not entries:
            return EmailBatchSaveReport(0, 0, 0, 0, ())

        norm_bank = bank_code.strip().lower()
        email_ids = [entry.email.id for entry in entries]
        existing_ids = self._fetch_existing_email_ids(account_id, email_ids)
        existing_banks = self._fetch_existing_banks_by_email(account_id, email_ids)

        now = _utc_now_iso()
        email_rows: list[tuple] = []
        body_rows: list[tuple] = []
        mapping_rows: list[tuple] = []
        conflict_ids: list[str] = []

        emails_inserted = 0
        emails_existing = 0

        for entry in entries:
            em = entry.email
            if em.id in existing_ids:
                emails_existing += 1
            else:
                emails_inserted += 1

            sanitized = self.sanitizer.sanitize_email_for_storage(
                em,
                is_security=entry.is_security,
            )
            email_date_iso = em.email_date.isoformat() if em.email_date else None
            safe_sender = self.sanitizer.sanitize_text(em.sender, is_security_context=entry.is_security) or ""

            email_rows.append((
                account_id,
                em.id,
                em.thread_id,
                safe_sender,
                sanitized["subject"],
                em.date_header,
                email_date_iso,
                em.internal_date_ms,
                em.root_mime_type,
                em.selected_mime_type,
                sanitized["snippet"],
                sanitized["content_sha256"],
                run_id,
                run_id,
                now,
                now,
            ))

            bodies = sanitized["bodies"]
            if bodies is not None and not entry.is_security and any(bodies.values()):
                body_rows.append((
                    account_id,
                    em.id,
                    bodies["sanitized_plain"],
                    bodies["sanitized_html"],
                    bodies["sanitized_clean_content"],
                    1,
                    now,
                ))

            prior_banks = existing_banks.get(em.id, set())
            conflicting_banks = prior_banks - {norm_bank}
            if conflicting_banks:
                conflict_ids.append(em.id)
                effective_status = STATUS_BANK_CONFLICT
                conflict_msg = (
                    f"Conflicto multi-banco: correo ya procesado bajo {sorted(conflicting_banks)}; "
                    f"se bloquea escritura silenciosa para '{norm_bank}'."
                )
                sanitized_errors = [conflict_msg]
            else:
                effective_status = entry.parse_status
                sanitized_errors = [
                    self.sanitizer.sanitize_text(err, is_security_context=entry.is_security) or ""
                    for err in entry.parse_errors
                ]

            mapping_rows.append((
                account_id,
                em.id,
                label_mapping_id,
                label_id.strip(),
                norm_bank,
                entry.validation_status,
                entry.notification_type,
                1 if entry.is_transactional else 0,
                entry.cleaning_status,
                effective_status,
                json.dumps(sanitized_errors, ensure_ascii=False),
                parser_version,
                run_id,
                now,
                now,
            ))

        with self.db.transaction() as conn:
            conn.executemany(
                """
                INSERT INTO emails (
                    account_id, email_id, thread_id, sender, subject, date_header,
                    email_date_iso, internal_date_ms, root_mime_type, selected_mime_type,
                    snippet, content_sha256, first_seen_run_id, last_seen_run_id,
                    created_at_utc, updated_at_utc
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(account_id, email_id) DO UPDATE SET
                    last_seen_run_id = excluded.last_seen_run_id,
                    updated_at_utc = excluded.updated_at_utc;
                """,
                email_rows,
            )

            bodies_inserted = 0
            if body_rows:
                cur_bodies = conn.executemany(
                    """
                    INSERT OR IGNORE INTO email_bodies (
                        account_id, email_id, sanitized_plain, sanitized_html,
                        sanitized_clean_content, sanitization_applied, created_at_utc
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?);
                    """,
                    body_rows,
                )
                bodies_inserted = max(0, cur_bodies.rowcount)

            conn.executemany(
                """
                INSERT INTO email_label_mappings (
                    account_id, email_id, label_mapping_id, label_id, bank_code,
                    validation_status, notification_type, is_transactional,
                    cleaning_status, parse_status, parse_errors_json,
                    parser_version, run_id, created_at_utc, updated_at_utc
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(account_id, email_id, label_mapping_id) DO UPDATE SET
                    label_id = excluded.label_id,
                    bank_code = CASE
                        WHEN excluded.parse_status = 'BANK_CONFLICT' THEN email_label_mappings.bank_code
                        ELSE excluded.bank_code
                    END,
                    validation_status = excluded.validation_status,
                    notification_type = excluded.notification_type,
                    is_transactional = excluded.is_transactional,
                    cleaning_status = excluded.cleaning_status,
                    parse_status = excluded.parse_status,
                    parse_errors_json = excluded.parse_errors_json,
                    parser_version = excluded.parser_version,
                    run_id = excluded.run_id,
                    updated_at_utc = excluded.updated_at_utc;
                """,
                mapping_rows,
            )

        return EmailBatchSaveReport(
            emails_inserted=emails_inserted,
            emails_existing=emails_existing,
            bodies_inserted=bodies_inserted,
            mappings_upserted=len(mapping_rows),
            bank_conflicts=tuple(conflict_ids),
        )

    def get_email_metadata(self, account_id: int, email_id: str) -> dict[str, Any] | None:
        """Recupera unicamente metadatos ligeros (nunca lee `email_bodies`)."""
        row = self.db.get_connection().execute(
            """
            SELECT account_id, email_id, thread_id, sender, subject, date_header,
                   email_date_iso, internal_date_ms, root_mime_type, selected_mime_type,
                   snippet, content_sha256, first_seen_run_id, last_seen_run_id,
                   created_at_utc, updated_at_utc
            FROM emails
            WHERE account_id = ? AND email_id = ?;
            """,
            (account_id, email_id),
        ).fetchone()
        return dict(row) if row is not None else None

    def get_email_body(self, account_id: int, email_id: str) -> dict[str, Any] | None:
        """Carga perezosa explicita de cuerpos sanitizados (None para OTP o ausentes)."""
        row = self.db.get_connection().execute(
            """
            SELECT account_id, email_id, sanitized_plain, sanitized_html,
                   sanitized_clean_content, sanitization_applied, created_at_utc
            FROM email_bodies
            WHERE account_id = ? AND email_id = ?;
            """,
            (account_id, email_id),
        ).fetchone()
        return dict(row) if row is not None else None

    def list_email_label_states(self, account_id: int, email_id: str) -> list[dict[str, Any]]:
        """Consulta todas las etiquetas y estados asociados a un mismo correo."""
        rows = self.db.get_connection().execute(
            """
            SELECT elm.*, lbm.label_name
            FROM email_label_mappings elm
            JOIN label_bank_mappings lbm ON lbm.id = elm.label_mapping_id
            WHERE elm.account_id = ? AND elm.email_id = ?
            ORDER BY elm.label_mapping_id ASC;
            """,
            (account_id, email_id),
        ).fetchall()
        return [dict(r) for r in rows]

    def list_emails(
        self,
        account_id: int,
        *,
        label_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """Lista paginada de correos sin tocar `email_bodies`."""
        conn = self.db.get_connection()
        if label_id is None:
            rows = conn.execute(
                """
                SELECT account_id, email_id, thread_id, sender, subject,
                       email_date_iso, snippet, first_seen_run_id, last_seen_run_id
                FROM emails
                WHERE account_id = ?
                ORDER BY email_date_iso DESC, email_id DESC
                LIMIT ? OFFSET ?;
                """,
                (account_id, limit, offset),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT e.account_id, e.email_id, e.thread_id, e.sender, e.subject,
                       e.email_date_iso, e.snippet, elm.label_id, elm.bank_code,
                       elm.notification_type, elm.parse_status, elm.parser_version
                FROM email_label_mappings elm
                JOIN emails e
                  ON e.account_id = elm.account_id AND e.email_id = elm.email_id
                WHERE elm.account_id = ? AND elm.label_id = ?
                ORDER BY e.email_date_iso DESC, e.email_id DESC
                LIMIT ? OFFSET ?;
                """,
                (account_id, label_id.strip(), limit, offset),
            ).fetchall()
        return [dict(r) for r in rows]

    def count_status_by_label(self, account_id: int, label_id: str) -> dict[str, int]:
        """Conteo cubierto por indice `idx_elm_account_label_status` sin leer `emails`."""
        rows = self.db.get_connection().execute(
            """
            SELECT parse_status, COUNT(*) AS total
            FROM email_label_mappings
            WHERE account_id = ? AND label_id = ?
            GROUP BY parse_status;
            """,
            (account_id, label_id.strip()),
        ).fetchall()
        return {str(r["parse_status"]): int(r["total"]) for r in rows}

    def count_status_by_account(
        self,
        account_id: int,
        *,
        label_id: str | None = None,
    ) -> dict[str, int]:
        """Conteo agregado de estados en `email_label_mappings` sin tocar `email_bodies`."""
        clauses = ["account_id = ?"]
        params: list[Any] = [account_id]
        if label_id is not None:
            clauses.append("label_id = ?")
            params.append(label_id.strip())
        rows = self.db.get_connection().execute(
            f"SELECT parse_status, COUNT(*) AS total FROM email_label_mappings "
            f"WHERE {' AND '.join(clauses)} GROUP BY parse_status;",
            params,
        ).fetchall()
        return {str(r["parse_status"]): int(r["total"]) for r in rows}

    def list_skipped_emails(
        self,
        account_id: int,
        *,
        label_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[dict[str, Any]], int]:
        """Lista paginada de correos omitidos o no parseados (nunca lee `email_bodies`)."""
        clauses = ["elm.account_id = ?", "elm.parse_status != 'OK'"]
        params: list[Any] = [account_id]
        if label_id is not None:
            clauses.append("elm.label_id = ?")
            params.append(label_id.strip())
        where = " AND ".join(clauses)

        conn = self.db.get_connection()
        total_row = conn.execute(
            f"SELECT COUNT(*) FROM email_label_mappings elm WHERE {where};",
            params,
        ).fetchone()
        total = int(total_row[0]) if total_row is not None else 0

        rows = conn.execute(
            f"""
            SELECT elm.email_id,
                   elm.label_id,
                   lbm.label_name,
                   elm.bank_code,
                   elm.validation_status,
                   elm.notification_type,
                   elm.is_transactional,
                   elm.cleaning_status,
                   elm.parse_status,
                   elm.parse_errors_json,
                   elm.parser_version,
                   e.sender,
                   e.subject,
                   e.email_date_iso,
                   e.snippet
            FROM email_label_mappings elm
            JOIN emails e
              ON e.account_id = elm.account_id AND e.email_id = elm.email_id
            LEFT JOIN label_bank_mappings lbm
              ON lbm.id = elm.label_mapping_id
            WHERE {where}
            ORDER BY e.email_date_iso DESC, elm.email_id DESC
            LIMIT ? OFFSET ?;
            """,
            [*params, int(limit), int(offset)],
        ).fetchall()
        items: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            try:
                item["parse_errors"] = json.loads(item.pop("parse_errors_json", "[]") or "[]")
            except Exception:
                item["parse_errors"] = []
            items.append(item)
        return items, total

    def filter_candidate_email_ids(
        self,
        account_id: int,
        label_mapping_id: int,
        candidate_ids: list[str] | tuple[str, ...],
        *,
        bank_code: str,
        parser_version: str,
        reprocess_statuses: tuple[str, ...] = ("PARSE_ERROR", "SKIPPED_NOT_READY"),
        reprocess_on_version_change: bool = False,
    ) -> EmailCandidateFilterResult:
        """Clasifica lotes de `email_id` antes de descargar RAW (cero N+1)."""
        seen: set[str] = set()
        unique_ids: list[str] = []
        for raw_id in candidate_ids:
            eid = str(raw_id or "").strip()
            if eid and eid not in seen:
                seen.add(eid)
                unique_ids.append(eid)

        if not unique_ids:
            return EmailCandidateFilterResult((), (), (), ())

        norm_bank = bank_code.strip().lower()
        reprocess_set = set(reprocess_statuses)
        processed_map = self.get_processed_status_map(account_id, label_mapping_id, unique_ids)
        existing_banks = self._fetch_existing_banks_by_email(account_id, unique_ids)

        new_ids: list[str] = []
        reprocess_ids: list[str] = []
        already_processed_ids: list[str] = []
        conflict_ids: list[str] = []

        for eid in unique_ids:
            prior_banks = existing_banks.get(eid, set())
            if prior_banks - {norm_bank}:
                conflict_ids.append(eid)
                continue

            entry = processed_map.get(eid)
            if entry is None:
                new_ids.append(eid)
                continue

            existing_status, existing_ver = entry
            if existing_status == STATUS_BANK_CONFLICT:
                conflict_ids.append(eid)
            elif existing_status in reprocess_set:
                reprocess_ids.append(eid)
            elif reprocess_on_version_change and existing_ver != parser_version:
                reprocess_ids.append(eid)
            else:
                already_processed_ids.append(eid)

        return EmailCandidateFilterResult(
            new_ids=tuple(new_ids),
            reprocess_ids=tuple(reprocess_ids),
            already_processed_ids=tuple(already_processed_ids),
            conflict_ids=tuple(conflict_ids),
        )

    def get_label_internal_date_bounds(
        self,
        account_id: int,
        label_mapping_id: int,
    ) -> tuple[int | None, int | None]:
        """Devuelve (min_internal_date_ms, max_internal_date_ms) para una etiqueta guardada."""
        row = self.db.get_connection().execute(
            """
            SELECT MIN(e.internal_date_ms) AS min_ms,
                   MAX(e.internal_date_ms) AS max_ms
            FROM email_label_mappings elm
            JOIN emails e
              ON e.account_id = elm.account_id AND e.email_id = elm.email_id
            WHERE elm.account_id = ?
              AND elm.label_mapping_id = ?
              AND e.internal_date_ms IS NOT NULL;
            """,
            (account_id, label_mapping_id),
        ).fetchone()
        if row is None:
            return None, None
        min_val = int(row["min_ms"]) if row["min_ms"] is not None else None
        max_val = int(row["max_ms"]) if row["max_ms"] is not None else None
        return min_val, max_val
