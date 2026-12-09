"""Repositorio de movimientos bancarios (`bank_transactions`) con escritura por lotes y paginacion SQL (Fase 5.2)."""

from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from decimal import Decimal
from decimal import Decimal
from typing import Any, Iterable

from models.transaction import (
    BankTransaction,
    CurrencySource,
    ParseResult,
    ParseStatus,
    TransactionDirection,
    TransactionType,
)
from storage.database import SQLiteDatabase
from storage.sanitizer import TextSanitizer

_CHUNK_SIZE = 500


def _utc_now_iso() -> str:
    return datetime.now().astimezone().isoformat()


def _chunks(items: list[str], size: int = _CHUNK_SIZE) -> Iterable[list[str]]:
    for idx in range(0, len(items), size):
        yield items[idx:idx + size]


@dataclass(frozen=True)
class TransactionSaveReport:
    inserted: int
    updated: int
    deleted_obsolete: int
    skipped_existing: int
    blocked_conflicts: tuple[str, ...] = ()


class TransactionRepository:
    """Gestiona `bank_transactions` con identidad `(account_id, email_id, item_index)` y `Decimal` exacto."""

    def __init__(
        self,
        db: SQLiteDatabase,
        sanitizer: TextSanitizer | None = None,
    ) -> None:
        self.db = db
        self.sanitizer = sanitizer or TextSanitizer()

    def _fetch_existing_tx_map(
        self,
        account_id: int,
        email_ids: list[str],
    ) -> dict[str, dict[int, tuple[int, str, str]]]:
        """Devuelve {email_id: {item_index: (row_id, bank_code, parser_version)}} sin N+1."""
        result: dict[str, dict[int, tuple[int, str, str]]] = {}
        if not email_ids:
            return result
        conn = self.db.get_connection()
        for batch in _chunks(email_ids):
            placeholders = ",".join("?" for _ in batch)
            rows = conn.execute(
                f"SELECT id, email_id, item_index, bank_code, parser_version "
                f"FROM bank_transactions "
                f"WHERE account_id = ? AND email_id IN ({placeholders});",
                [account_id, *batch],
            ).fetchall()
            for row in rows:
                eid = str(row["email_id"])
                result.setdefault(eid, {})[int(row["item_index"])] = (
                    int(row["id"]),
                    str(row["bank_code"]),
                    str(row["parser_version"]),
                )
        return result

    def save_batch(
        self,
        parse_results: list[ParseResult],
        *,
        account_id: int,
        label_mapping_id: int | None,
        bank_code: str,
        run_id: str,
        parser_version: str,
        reprocess: bool = False,
        conflict_email_ids: set[str] | None = None,
    ) -> TransactionSaveReport:
        """Persiste o actualiza movimientos en bloque, manteniendo Decimal exacto y sin duplicados."""
        if not parse_results:
            return TransactionSaveReport(0, 0, 0, 0, ())

        norm_bank = bank_code.strip().lower()
        conflicts = set(conflict_email_ids or ())
        email_ids = [res.email_id for res in parse_results]
        existing_map = self._fetch_existing_tx_map(account_id, email_ids)

        now = datetime.now(timezone.utc).isoformat()
        insert_rows: list[tuple] = []
        update_rows: list[tuple] = []
        obsolete_email_ids: list[str] = []
        blocked_conflicts: list[str] = []
        skipped_existing = 0

        for res in parse_results:
            eid = res.email_id
            existing_items = existing_map.get(eid, {})

            # Verificar conflicto entre bancos distintos para el mismo correo.
            existing_banks = {meta[1] for meta in existing_items.values()}
            if eid in conflicts or (existing_banks and norm_bank not in existing_banks):
                blocked_conflicts.append(eid)
                continue

            if res.status != ParseStatus.OK or res.transaction is None:
                # Si se esta reprocesando y el movimiento previo dejo de ser OK, limpiar obsoleto.
                if existing_items:
                    prior_versions = {meta[2] for meta in existing_items.values()}
                    if reprocess or parser_version not in prior_versions:
                        obsolete_email_ids.append(eid)
                continue

            tx = res.transaction
            item_index = 0
            existing_meta = existing_items.get(item_index)

            if existing_meta is not None:
                existing_row_id, _, existing_ver = existing_meta
                if not reprocess and existing_ver == parser_version:
                    skipped_existing += 1
                    continue

            safe_fields = self.sanitizer.sanitize_transaction_fields(tx.to_dict())
            tx_date_str = tx.transaction_date.isoformat() if tx.transaction_date else None
            tx_time_str = tx.transaction_time.isoformat() if tx.transaction_time else None
            email_date_iso = tx.email_date.isoformat() if tx.email_date else None

            if existing_meta is None:
                insert_rows.append((
                    account_id,
                    tx.email_id,
                    item_index,
                    label_mapping_id,
                    run_id,
                    tx.bank_code,
                    tx.bank_name,
                    tx.notification_type,
                    tx.transaction_type.value,
                    tx.direction.value,
                    str(tx.amount),
                    tx.currency,
                    tx.currency_source.value,
                    safe_fields.get("source_account"),
                    safe_fields.get("destination_account"),
                    safe_fields.get("destination_bank"),
                    safe_fields.get("card_number_masked"),
                    safe_fields.get("merchant"),
                    safe_fields.get("atm_location"),
                    safe_fields.get("service_provider"),
                    safe_fields.get("service_reference"),
                    str(tx.base_amount) if tx.base_amount is not None else None,
                    str(tx.fee_amount) if tx.fee_amount is not None else None,
                    safe_fields.get("beneficiary"),
                    safe_fields.get("description"),
                    safe_fields.get("reference"),
                    tx_date_str,
                    tx_time_str,
                    email_date_iso,
                    parser_version,
                    now,
                    now,
                ))
            else:
                existing_row_id = existing_meta[0]
                update_rows.append((
                    label_mapping_id,
                    run_id,
                    tx.bank_name,
                    tx.notification_type,
                    tx.transaction_type.value,
                    tx.direction.value,
                    str(tx.amount),
                    tx.currency,
                    tx.currency_source.value,
                    safe_fields.get("source_account"),
                    safe_fields.get("destination_account"),
                    safe_fields.get("destination_bank"),
                    safe_fields.get("card_number_masked"),
                    safe_fields.get("merchant"),
                    safe_fields.get("atm_location"),
                    safe_fields.get("service_provider"),
                    safe_fields.get("service_reference"),
                    str(tx.base_amount) if tx.base_amount is not None else None,
                    str(tx.fee_amount) if tx.fee_amount is not None else None,
                    safe_fields.get("beneficiary"),
                    safe_fields.get("description"),
                    safe_fields.get("reference"),
                    tx_date_str,
                    tx_time_str,
                    email_date_iso,
                    parser_version,
                    now,
                    existing_row_id,
                ))

        deleted_obsolete = 0
        with self.db.transaction() as conn:
            if insert_rows:
                conn.executemany(
                    """
                    INSERT INTO bank_transactions (
                        account_id, email_id, item_index, label_mapping_id, run_id,
                        bank_code, bank_name, notification_type, transaction_type, direction,
                        amount_str, currency, currency_source,
                        source_account_masked, destination_account_masked, destination_bank,
                        card_number_masked, merchant, atm_location,
                        service_provider, service_reference, base_amount_str, fee_amount_str,
                        beneficiary, description, reference,
                        transaction_date, transaction_time, email_date_iso,
                        parser_version, created_at_utc, updated_at_utc
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    insert_rows,
                )

            if update_rows:
                conn.executemany(
                    """
                    UPDATE bank_transactions
                    SET label_mapping_id = ?, run_id = ?, bank_name = ?,
                        notification_type = ?, transaction_type = ?, direction = ?,
                        amount_str = ?, currency = ?, currency_source = ?,
                        source_account_masked = ?, destination_account_masked = ?, destination_bank = ?,
                        card_number_masked = ?, merchant = ?, atm_location = ?,
                        service_provider = ?, service_reference = ?, base_amount_str = ?, fee_amount_str = ?,
                        beneficiary = ?, description = ?, reference = ?,
                        transaction_date = ?, transaction_time = ?, email_date_iso = ?,
                        parser_version = ?, updated_at_utc = ?
                    WHERE id = ?;
                    """,
                    update_rows,
                )

            if obsolete_email_ids:
                cur_del = conn.executemany(
                    "DELETE FROM bank_transactions WHERE account_id = ? AND email_id = ?;",
                    [(account_id, eid) for eid in obsolete_email_ids],
                )
                deleted_obsolete = max(0, cur_del.rowcount)

        return TransactionSaveReport(
            inserted=len(insert_rows),
            updated=len(update_rows),
            deleted_obsolete=deleted_obsolete,
            skipped_existing=skipped_existing,
            blocked_conflicts=tuple(blocked_conflicts),
        )

    @staticmethod
    def _build_filter_clauses(
        account_id: int,
        *,
        bank_code: str | None = None,
        label_id: str | None = None,
        transaction_type: str | None = None,
        account_relationship: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        search: str | None = None,
    ) -> tuple[list[str], list[Any]]:
        clauses = ["account_id = ?"]
        params: list[Any] = [account_id]

        if bank_code is not None:
            clauses.append("bank_code = ?")
            params.append(bank_code.strip().lower())
        if label_id is not None:
            clauses.append(
                "label_mapping_id IN ("
                "SELECT id FROM label_bank_mappings WHERE account_id = ? AND label_id = ?"
                ")"
            )
            params.extend([account_id, label_id.strip()])
        if transaction_type is not None:
            clauses.append("transaction_type = ?")
            params.append(transaction_type)
        if account_relationship is not None:
            clauses.append("account_relationship = ?")
            params.append(account_relationship)
        if date_from is not None:
            clauses.append("transaction_date >= ?")
            params.append(date_from.strip())
        if date_to is not None:
            clauses.append("transaction_date <= ?")
            params.append(date_to.strip())
        if search is not None and search.strip():
            escaped = (
                search.strip()
                .replace("\\", "\\\\")
                .replace("%", "\\%")
                .replace("_", "\\_")
            )
            like = f"%{escaped}%"
            clauses.append(
                "("
                "COALESCE(reference, '') LIKE ? ESCAPE '\\' OR "
                "COALESCE(beneficiary, '') LIKE ? ESCAPE '\\' OR "
                "COALESCE(merchant, '') LIKE ? ESCAPE '\\' OR "
                "COALESCE(atm_location, '') LIKE ? ESCAPE '\\' OR "
                "COALESCE(service_provider, '') LIKE ? ESCAPE '\\' OR "
                "COALESCE(description, '') LIKE ? ESCAPE '\\' OR "
                "COALESCE(source_account_masked, '') LIKE ? ESCAPE '\\' OR "
                "COALESCE(destination_account_masked, '') LIKE ? ESCAPE '\\'"
                ")"
            )
            params.extend([like] * 8)

        return clauses, params

    def list_transactions_page(
        self,
        account_id: int,
        *,
        limit: int = 50,
        offset: int = 0,
        cursor: tuple[str, int] | None = None,
        bank_code: str | None = None,
        label_id: str | None = None,
        transaction_type: str | None = None,
        account_relationship: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        search: str | None = None,
    ) -> list[dict[str, Any]]:
        """Consulta paginada exclusivamente sobre `bank_transactions` (nunca lee `email_bodies`)."""
        clauses, params = self._build_filter_clauses(
            account_id,
            bank_code=bank_code,
            label_id=label_id,
            transaction_type=transaction_type,
            account_relationship=account_relationship,
            date_from=date_from,
            date_to=date_to,
            search=search,
        )

        if cursor is not None:
            cursor_date, cursor_id = cursor
            clauses.append("(transaction_date, id) < (?, ?)")
            params.extend([cursor_date, int(cursor_id)])

        sql = (
            f"SELECT * FROM bank_transactions WHERE {' AND '.join(clauses)} "
            "ORDER BY transaction_date DESC, id DESC LIMIT ?"
        )
        params.append(int(limit))
        if cursor is None and offset > 0:
            sql += " OFFSET ?"
            params.append(int(offset))
        sql += ";"

        rows = self.db.get_connection().execute(sql, params).fetchall()
        return [self._hydrate_row(r) for r in rows]

    def get_transaction_detail(self, account_id: int, transaction_id: int) -> dict[str, Any] | None:
        """Obtiene el detalle completo de un movimiento y, bajo demanda, su texto limpio sanitizado."""
        conn = self.db.get_connection()
        row = conn.execute(
            """
            SELECT bt.*,
                   e.subject AS email_subject,
                   e.sender AS email_sender,
                   e.snippet AS email_snippet,
                   lbm.label_id AS mapping_label_id,
                   lbm.label_name AS mapping_label_name,
                   elm.parse_status AS email_parse_status
            FROM bank_transactions bt
            JOIN emails e
              ON e.account_id = bt.account_id AND e.email_id = bt.email_id
            LEFT JOIN label_bank_mappings lbm
              ON lbm.id = bt.label_mapping_id
            LEFT JOIN email_label_mappings elm
              ON elm.account_id = bt.account_id
             AND elm.email_id = bt.email_id
             AND elm.label_mapping_id = bt.label_mapping_id
            WHERE bt.account_id = ? AND bt.id = ?;
            """,
            (account_id, int(transaction_id)),
        ).fetchone()
        if row is None:
            return None

        detail = self._hydrate_row(row)
        body_row = conn.execute(
            "SELECT sanitized_clean_content FROM email_bodies WHERE account_id = ? AND email_id = ?;",
            (account_id, str(detail["email_id"])),
        ).fetchone()
        detail["sanitized_clean_content"] = (
            str(body_row["sanitized_clean_content"])
            if body_row is not None and body_row["sanitized_clean_content"] is not None
            else None
        )
        return detail

    def get_by_email_id(self, account_id: int, email_id: str) -> list[dict[str, Any]]:
        rows = self.db.get_connection().execute(
            """
            SELECT * FROM bank_transactions
            WHERE account_id = ? AND email_id = ?
            ORDER BY item_index ASC;
            """,
            (account_id, email_id),
        ).fetchall()
        return [self._hydrate_row(r) for r in rows]

    def count_transactions(
        self,
        account_id: int,
        *,
        bank_code: str | None = None,
        label_id: str | None = None,
        transaction_type: str | None = None,
        account_relationship: str | None = None,
        date_from: str | None = None,
        date_to: str | None = None,
        search: str | None = None,
    ) -> int:
        clauses, params = self._build_filter_clauses(
            account_id,
            bank_code=bank_code,
            label_id=label_id,
            transaction_type=transaction_type,
            account_relationship=account_relationship,
            date_from=date_from,
            date_to=date_to,
            search=search,
        )
        row = self.db.get_connection().execute(
            f"SELECT COUNT(*) FROM bank_transactions WHERE {' AND '.join(clauses)};",
            params,
        ).fetchone()
        return int(row[0]) if row is not None else 0

    def count_by_transaction_type(
        self,
        account_id: int,
        *,
        bank_code: str | None = None,
        label_id: str | None = None,
    ) -> dict[str, int]:
        clauses, params = self._build_filter_clauses(
            account_id,
            bank_code=bank_code,
            label_id=label_id,
        )
        rows = self.db.get_connection().execute(
            f"SELECT transaction_type, COUNT(*) AS total FROM bank_transactions "
            f"WHERE {' AND '.join(clauses)} GROUP BY transaction_type;",
            params,
        ).fetchall()
        return {str(r["transaction_type"]): int(r["total"]) for r in rows}

    def summarize_totals(
        self,
        account_id: int,
        *,
        bank_code: str | None = None,
        label_id: str | None = None,
        account_relationship: str | None = None,
        exclude_internal: bool = False,
    ) -> dict[str, dict[str, Decimal]]:
        """Calcula totales exactos en Decimal agrupados por moneda y direccion."""
        clauses, params = self._build_filter_clauses(
            account_id,
            bank_code=bank_code,
            label_id=label_id,
            account_relationship=account_relationship,
        )
        if exclude_internal:
            clauses.append("is_internal_transfer = 0")

        rows = self.db.get_connection().execute(
            f"SELECT currency, direction, amount_str FROM bank_transactions WHERE {' AND '.join(clauses)};",
            params,
        ).fetchall()

        totals: dict[str, dict[str, Decimal]] = {}
        for row in rows:
            curr = str(row["currency"])
            direction = str(row["direction"])
            amt = Decimal(str(row["amount_str"]))
            bucket = totals.setdefault(curr, {})
            bucket[direction] = bucket.get(direction, Decimal("0")) + amt
        return totals

    @staticmethod
    def _hydrate_row(row) -> dict[str, Any]:
        item = dict(row)
        item["amount"] = Decimal(str(item["amount_str"]))
        item["base_amount"] = (
            Decimal(str(item["base_amount_str"])) if item.get("base_amount_str") is not None else None
        )
        item["fee_amount"] = (
            Decimal(str(item["fee_amount_str"])) if item.get("fee_amount_str") is not None else None
        )
        item["is_internal_transfer"] = bool(item.get("is_internal_transfer"))
        return item

    @staticmethod
    def row_to_domain(row: dict[str, Any]) -> BankTransaction:
        """Convierte una fila hidratada de SQLite al modelo de dominio `BankTransaction`."""
        tx_date = date.fromisoformat(row["transaction_date"]) if row.get("transaction_date") else None
        tx_time = time.fromisoformat(row["transaction_time"]) if row.get("transaction_time") else None
        email_dt = datetime.fromisoformat(row["email_date_iso"]) if row.get("email_date_iso") else None
        return BankTransaction(
            email_id=str(row["email_id"]),
            bank_code=str(row["bank_code"]),
            bank_name=str(row["bank_name"]),
            notification_type=str(row["notification_type"]),
            transaction_type=TransactionType(str(row["transaction_type"])),
            direction=TransactionDirection(str(row["direction"])),
            amount=Decimal(str(row["amount_str"])),
            currency=str(row["currency"]),
            currency_source=CurrencySource(str(row["currency_source"])),
            source_account=row.get("source_account_masked"),
            destination_account=row.get("destination_account_masked"),
            destination_bank=row.get("destination_bank"),
            card_number_masked=row.get("card_number_masked"),
            merchant=row.get("merchant"),
            atm_location=row.get("atm_location"),
            service_provider=row.get("service_provider"),
            service_reference=row.get("service_reference"),
            base_amount=(
                Decimal(str(row["base_amount_str"])) if row.get("base_amount_str") is not None else None
            ),
            fee_amount=(
                Decimal(str(row["fee_amount_str"])) if row.get("fee_amount_str") is not None else None
            ),
            beneficiary=row.get("beneficiary"),
            description=row.get("description"),
            reference=row.get("reference"),
            transaction_date=tx_date,
            transaction_time=tx_time,
            email_date=email_dt,
        )
