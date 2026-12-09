"""Repositorio de cuentas Gmail y asociaciones etiqueta-banco (Fase 5.2)."""

from dataclasses import dataclass
from datetime import datetime, timezone

from models.bank import BankLabelMapping
from storage.database import SQLiteDatabase


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class BankAssociationConflictError(Exception):
    """Se produce al intentar cambiar silenciosamente el banco de una etiqueta con historial."""


@dataclass(frozen=True)
class GmailAccountRecord:
    id: int
    email_address: str
    created_at_utc: str
    updated_at_utc: str


@dataclass(frozen=True)
class LabelMappingRecord:
    id: int
    account_id: int
    label_id: str
    label_name: str
    bank_code: str
    is_active: bool
    created_at_utc: str
    updated_at_utc: str

    def to_domain(self) -> BankLabelMapping:
        return BankLabelMapping(
            label_id=self.label_id,
            label_name=self.label_name,
            bank_code=self.bank_code,
        )


class AccountRepository:
    """Gestiona `gmail_accounts` y `label_bank_mappings` en SQLite."""

    def __init__(self, db: SQLiteDatabase) -> None:
        self.db = db

    def get_gmail_account_by_email(self, email_address: str) -> GmailAccountRecord | None:
        norm = email_address.strip().lower()
        row = self.db.get_connection().execute(
            "SELECT id, email_address, created_at_utc, updated_at_utc "
            "FROM gmail_accounts WHERE email_address = ?;",
            (norm,),
        ).fetchone()
        if row is None:
            return None
        return GmailAccountRecord(
            id=int(row["id"]),
            email_address=str(row["email_address"]),
            created_at_utc=str(row["created_at_utc"]),
            updated_at_utc=str(row["updated_at_utc"]),
        )

    def get_or_create_gmail_account(self, email_address: str) -> GmailAccountRecord:
        norm = email_address.strip().lower()
        if not norm:
            raise ValueError("email_address no puede estar vacio.")
        existing = self.get_gmail_account_by_email(norm)
        if existing is not None:
            return existing

        now = _utc_now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO gmail_accounts (email_address, created_at_utc, updated_at_utc)
                VALUES (?, ?, ?)
                ON CONFLICT(email_address) DO UPDATE SET updated_at_utc = excluded.updated_at_utc;
                """,
                (norm, now, now),
            )
        created = self.get_gmail_account_by_email(norm)
        assert created is not None
        return created

    def list_gmail_accounts(self) -> list[GmailAccountRecord]:
        rows = self.db.get_connection().execute(
            "SELECT id, email_address, created_at_utc, updated_at_utc "
            "FROM gmail_accounts ORDER BY id ASC;"
        ).fetchall()
        return [
            GmailAccountRecord(
                id=int(row["id"]),
                email_address=str(row["email_address"]),
                created_at_utc=str(row["created_at_utc"]),
                updated_at_utc=str(row["updated_at_utc"]),
            )
            for row in rows
        ]

    def get_label_mapping(self, account_id: int, label_id: str) -> LabelMappingRecord | None:
        row = self.db.get_connection().execute(
            """
            SELECT id, account_id, label_id, label_name, bank_code, is_active, created_at_utc, updated_at_utc
            FROM label_bank_mappings
            WHERE account_id = ? AND label_id = ?;
            """,
            (account_id, label_id.strip()),
        ).fetchone()
        if row is None:
            return None
        return self._row_to_mapping(row)

    def upsert_label_mapping(
        self,
        account_id: int,
        mapping: BankLabelMapping,
        *,
        allow_bank_reassignment: bool = False,
    ) -> LabelMappingRecord:
        """Persiste o actualiza el nombre de la etiqueta identificada por (account_id, label_id)."""
        label_id = mapping.label_id.strip()
        label_name = mapping.label_name.strip()
        bank_code = mapping.bank_code.strip().lower()
        if not label_id or not bank_code:
            raise ValueError("label_id y bank_code son obligatorios en LabelBankMapping.")

        existing = self.get_label_mapping(account_id, label_id)
        if existing is not None and existing.bank_code != bank_code and not allow_bank_reassignment:
            raise BankAssociationConflictError(
                f"La etiqueta '{label_id}' ya esta asociada al banco '{existing.bank_code}'. "
                f"No se puede reasignar silenciosamente a '{bank_code}'."
            )

        now = _utc_now_iso()
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO label_bank_mappings (
                    account_id, label_id, label_name, bank_code, is_active, created_at_utc, updated_at_utc
                )
                VALUES (?, ?, ?, ?, 1, ?, ?)
                ON CONFLICT(account_id, label_id) DO UPDATE SET
                    label_name = excluded.label_name,
                    bank_code = excluded.bank_code,
                    is_active = 1,
                    updated_at_utc = excluded.updated_at_utc;
                """,
                (account_id, label_id, label_name, bank_code, now, now),
            )

        saved = self.get_label_mapping(account_id, label_id)
        assert saved is not None
        return saved

    def list_label_mappings(
        self,
        account_id: int,
        *,
        bank_code: str | None = None,
        active_only: bool = True,
    ) -> list[LabelMappingRecord]:
        clauses = ["account_id = ?"]
        params: list = [account_id]
        if active_only:
            clauses.append("is_active = 1")
        if bank_code is not None:
            clauses.append("bank_code = ?")
            params.append(bank_code.strip().lower())

        sql = (
            "SELECT id, account_id, label_id, label_name, bank_code, is_active, created_at_utc, updated_at_utc "
            f"FROM label_bank_mappings WHERE {' AND '.join(clauses)} "
            "ORDER BY label_name COLLATE NOCASE ASC, label_id ASC;"
        )
        rows = self.db.get_connection().execute(sql, params).fetchall()
        return [self._row_to_mapping(r) for r in rows]

    def deactivate_label_mapping(self, account_id: int, label_id: str) -> bool:
        now = _utc_now_iso()
        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                UPDATE label_bank_mappings
                SET is_active = 0, updated_at_utc = ?
                WHERE account_id = ? AND label_id = ? AND is_active = 1;
                """,
                (now, account_id, label_id.strip()),
            )
            return cur.rowcount > 0

    @staticmethod
    def _row_to_mapping(row) -> LabelMappingRecord:
        return LabelMappingRecord(
            id=int(row["id"]),
            account_id=int(row["account_id"]),
            label_id=str(row["label_id"]),
            label_name=str(row["label_name"]),
            bank_code=str(row["bank_code"]),
            is_active=bool(row["is_active"]),
            created_at_utc=str(row["created_at_utc"]),
            updated_at_utc=str(row["updated_at_utc"]),
        )
