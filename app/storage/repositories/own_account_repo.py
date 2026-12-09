"""Repositorio de cuentas propias, tarjetas independientes y perfiles por banco (Fase 5.3)."""

from dataclasses import dataclass
from datetime import datetime, timezone
import re

from storage.database import SQLiteDatabase


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def extract_last4(masked_value: str) -> str:
    """Extrae los ultimos 4 digitos de una cuenta o tarjeta."""
    digits = re.findall(r"\d", masked_value or "")
    if len(digits) < 4:
        raise ValueError(f"Se requieren al menos 4 digitos para identificar '{masked_value}'.")
    return "".join(digits[-4:])


def ensure_masked_value(raw_value: str) -> str:
    """Garantiza que nunca se almacenen numeros completos sin enmascarar en SQLite."""
    cleaned = (raw_value or "").strip()
    if not cleaned:
        raise ValueError("El numero de cuenta/tarjeta no puede estar vacio.")
    digits = re.findall(r"\d", cleaned)
    if len(digits) <= 4:
        return cleaned
    # Si trae mas de 4 digitos visibles sin mascara suficiente, enmascarar dejando ultimos 4.
    last4 = "".join(digits[-4:])
    masked_len = max(6, len(digits) - 4)
    return ("*" * masked_len) + last4


@dataclass(frozen=True)
class OwnAccountRecord:
    id: int
    bank_code: str
    account_type: str
    account_number_masked: str
    last4: str
    alias: str | None
    currency: str
    is_active: bool
    created_at_utc: str
    updated_at_utc: str


@dataclass(frozen=True)
class OwnCardRecord:
    id: int
    bank_code: str
    card_type: str
    card_number_masked: str
    last4: str
    alias: str | None
    linked_own_account_id: int | None
    is_active: bool
    created_at_utc: str
    updated_at_utc: str


@dataclass(frozen=True)
class BankProfileRecord:
    bank_code: str
    own_accounts_complete: bool
    updated_at_utc: str


@dataclass(frozen=True)
class OwnAccountLookupIndex:
    """Indice en memoria por lote (cargado con 3 consultas planas, cero N+1)."""

    accounts_by_id: dict[int, OwnAccountRecord]
    accounts_by_bank_last4: dict[tuple[str, str], tuple[OwnAccountRecord, ...]]
    cards_by_bank_last4: dict[tuple[str, str], tuple[OwnCardRecord, ...]]
    complete_banks: frozenset[str]

    def match_account(self, bank_code: str, masked_account: str | None) -> tuple[str, OwnAccountRecord | None]:
        """Devuelve ('ABSENT'|'NOT_FOUND'|'OWN'|'AMBIGUOUS', registro_o_None)."""
        if not masked_account or not masked_account.strip():
            return "ABSENT", None
        try:
            last4 = extract_last4(masked_account)
        except ValueError:
            return "ABSENT", None
        matches = self.accounts_by_bank_last4.get((bank_code.strip().lower(), last4), ())
        if not matches:
            return "NOT_FOUND", None
        if len(matches) == 1:
            return "OWN", matches[0]
        return "AMBIGUOUS", None

    def match_card(self, bank_code: str, masked_card: str | None) -> tuple[str, OwnCardRecord | None]:
        """Devuelve ('ABSENT'|'NOT_FOUND'|'OWN'|'AMBIGUOUS', registro_o_None)."""
        if not masked_card or not masked_card.strip():
            return "ABSENT", None
        try:
            last4 = extract_last4(masked_card)
        except ValueError:
            return "ABSENT", None
        matches = self.cards_by_bank_last4.get((bank_code.strip().lower(), last4), ())
        if not matches:
            return "NOT_FOUND", None
        if len(matches) == 1:
            return "OWN", matches[0]
        return "AMBIGUOUS", None

    def is_bank_complete(self, bank_code: str) -> bool:
        return bank_code.strip().lower() in self.complete_banks


class OwnAccountRepository:
    """Gestiona `own_accounts`, `own_cards` y `bank_profiles` en SQLite."""

    def __init__(self, db: SQLiteDatabase) -> None:
        self.db = db

    def list_bank_profiles(self) -> list[BankProfileRecord]:
        rows = self.db.get_connection().execute(
            "SELECT bank_code, own_accounts_complete, updated_at_utc FROM bank_profiles ORDER BY bank_code ASC;"
        ).fetchall()
        return [
            BankProfileRecord(
                bank_code=str(r["bank_code"]),
                own_accounts_complete=bool(r["own_accounts_complete"]),
                updated_at_utc=str(r["updated_at_utc"]),
            )
            for r in rows
        ]

    def register_own_account(
        self,
        *,
        bank_code: str,
        account_type: str,
        account_number_masked: str,
        alias: str | None = None,
        currency: str = "USD",
    ) -> OwnAccountRecord:
        norm_bank = bank_code.strip().lower()
        safe_masked = ensure_masked_value(account_number_masked)
        last4 = extract_last4(safe_masked)
        now = _utc_now_iso()

        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO own_accounts (
                    bank_code, account_type, account_number_masked, last4,
                    alias, currency, is_active, created_at_utc, updated_at_utc
                )
                VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?);
                """,
                (
                    norm_bank,
                    account_type.strip().upper(),
                    safe_masked,
                    last4,
                    alias.strip() if alias else None,
                    currency.strip().upper(),
                    now,
                    now,
                ),
            )
            new_id = int(cur.lastrowid)

        created = self.get_own_account(new_id)
        assert created is not None
        return created

    def get_own_account(self, account_id: int) -> OwnAccountRecord | None:
        row = self.db.get_connection().execute(
            "SELECT * FROM own_accounts WHERE id = ?;",
            (account_id,),
        ).fetchone()
        return self._row_to_account(row) if row is not None else None

    def list_own_accounts(
        self,
        *,
        bank_code: str | None = None,
        active_only: bool = True,
    ) -> list[OwnAccountRecord]:
        clauses: list[str] = []
        params: list = []
        if active_only:
            clauses.append("is_active = 1")
        if bank_code is not None:
            clauses.append("bank_code = ?")
            params.append(bank_code.strip().lower())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self.db.get_connection().execute(
            f"SELECT * FROM own_accounts {where} ORDER BY bank_code ASC, id ASC;",
            params,
        ).fetchall()
        return [self._row_to_account(r) for r in rows]

    def deactivate_own_account(self, account_id: int) -> bool:
        now = _utc_now_iso()
        with self.db.transaction() as conn:
            cur = conn.execute(
                "UPDATE own_accounts SET is_active = 0, updated_at_utc = ? WHERE id = ? AND is_active = 1;",
                (now, account_id),
            )
            return cur.rowcount > 0

    def register_own_card(
        self,
        *,
        bank_code: str,
        card_type: str,
        card_number_masked: str,
        alias: str | None = None,
        linked_own_account_id: int | None = None,
    ) -> OwnCardRecord:
        norm_bank = bank_code.strip().lower()
        safe_masked = ensure_masked_value(card_number_masked)
        last4 = extract_last4(safe_masked)
        now = _utc_now_iso()

        if linked_own_account_id is not None:
            linked = self.get_own_account(linked_own_account_id)
            if linked is None or not linked.is_active:
                raise ValueError(f"La cuenta vinculada id={linked_own_account_id} no existe o no esta activa.")
            if linked.bank_code != norm_bank:
                raise ValueError(
                    f"La tarjeta pertenece a '{norm_bank}' pero la cuenta vinculada pertenece a '{linked.bank_code}'."
                )

        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO own_cards (
                    bank_code, card_type, card_number_masked, last4,
                    alias, linked_own_account_id, is_active, created_at_utc, updated_at_utc
                )
                VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?);
                """,
                (
                    norm_bank,
                    card_type.strip().upper(),
                    safe_masked,
                    last4,
                    alias.strip() if alias else None,
                    linked_own_account_id,
                    now,
                    now,
                ),
            )
            new_id = int(cur.lastrowid)

        created = self.get_own_card(new_id)
        assert created is not None
        return created

    def get_own_card(self, card_id: int) -> OwnCardRecord | None:
        row = self.db.get_connection().execute(
            "SELECT * FROM own_cards WHERE id = ?;",
            (card_id,),
        ).fetchone()
        return self._row_to_card(row) if row is not None else None

    def list_own_cards(
        self,
        *,
        bank_code: str | None = None,
        active_only: bool = True,
    ) -> list[OwnCardRecord]:
        clauses: list[str] = []
        params: list = []
        if active_only:
            clauses.append("is_active = 1")
        if bank_code is not None:
            clauses.append("bank_code = ?")
            params.append(bank_code.strip().lower())
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self.db.get_connection().execute(
            f"SELECT * FROM own_cards {where} ORDER BY bank_code ASC, id ASC;",
            params,
        ).fetchall()
        return [self._row_to_card(r) for r in rows]

    def link_card_to_account(self, card_id: int, own_account_id: int | None) -> bool:
        card = self.get_own_card(card_id)
        if card is None:
            return False
        if own_account_id is not None:
            acc = self.get_own_account(own_account_id)
            if acc is None or not acc.is_active or acc.bank_code != card.bank_code:
                raise ValueError("La cuenta destino para vincular la tarjeta no es valida.")
        now = _utc_now_iso()
        with self.db.transaction() as conn:
            cur = conn.execute(
                "UPDATE own_cards SET linked_own_account_id = ?, updated_at_utc = ? WHERE id = ?;",
                (own_account_id, now, card_id),
            )
            return cur.rowcount > 0

    def deactivate_own_card(self, card_id: int) -> bool:
        now = _utc_now_iso()
        with self.db.transaction() as conn:
            cur = conn.execute(
                "UPDATE own_cards SET is_active = 0, updated_at_utc = ? WHERE id = ? AND is_active = 1;",
                (now, card_id),
            )
            return cur.rowcount > 0

    def set_own_accounts_complete(self, bank_code: str, complete: bool) -> BankProfileRecord:
        norm_bank = bank_code.strip().lower()
        now = _utc_now_iso()
        flag = 1 if complete else 0
        with self.db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO bank_profiles (bank_code, own_accounts_complete, updated_at_utc)
                VALUES (?, ?, ?)
                ON CONFLICT(bank_code) DO UPDATE SET
                    own_accounts_complete = excluded.own_accounts_complete,
                    updated_at_utc = excluded.updated_at_utc;
                """,
                (norm_bank, flag, now),
            )
        return BankProfileRecord(
            bank_code=norm_bank,
            own_accounts_complete=bool(flag),
            updated_at_utc=now,
        )

    def is_own_accounts_complete(self, bank_code: str) -> bool:
        row = self.db.get_connection().execute(
            "SELECT own_accounts_complete FROM bank_profiles WHERE bank_code = ?;",
            (bank_code.strip().lower(),),
        ).fetchone()
        return bool(row["own_accounts_complete"]) if row is not None else False

    def list_bank_profiles(self) -> list[BankProfileRecord]:
        """Lista los perfiles de completitud registrados por banco."""
        rows = self.db.get_connection().execute(
            """
            SELECT bank_code, own_accounts_complete, updated_at_utc
            FROM bank_profiles
            ORDER BY bank_code ASC;
            """
        ).fetchall()
        return [
            BankProfileRecord(
                bank_code=str(row["bank_code"]),
                own_accounts_complete=bool(row["own_accounts_complete"]),
                updated_at_utc=str(row["updated_at_utc"]),
            )
            for row in rows
        ]

    def load_lookup_index(self) -> OwnAccountLookupIndex:
        """Carga todas las cuentas, tarjetas activas y perfiles en 3 consultas planas."""
        conn = self.db.get_connection()
        acc_rows = conn.execute("SELECT * FROM own_accounts WHERE is_active = 1;").fetchall()
        card_rows = conn.execute("SELECT * FROM own_cards WHERE is_active = 1;").fetchall()
        prof_rows = conn.execute(
            "SELECT bank_code FROM bank_profiles WHERE own_accounts_complete = 1;"
        ).fetchall()

        accounts_by_id: dict[int, OwnAccountRecord] = {}
        acc_buckets: dict[tuple[str, str], list[OwnAccountRecord]] = {}
        for row in acc_rows:
            rec = self._row_to_account(row)
            accounts_by_id[rec.id] = rec
            acc_buckets.setdefault((rec.bank_code, rec.last4), []).append(rec)

        card_buckets: dict[tuple[str, str], list[OwnCardRecord]] = {}
        for row in card_rows:
            rec = self._row_to_card(row)
            card_buckets.setdefault((rec.bank_code, rec.last4), []).append(rec)

        return OwnAccountLookupIndex(
            accounts_by_id=accounts_by_id,
            accounts_by_bank_last4={k: tuple(v) for k, v in acc_buckets.items()},
            cards_by_bank_last4={k: tuple(v) for k, v in card_buckets.items()},
            complete_banks=frozenset(str(r["bank_code"]) for r in prof_rows),
        )

    @staticmethod
    def _row_to_account(row) -> OwnAccountRecord:
        return OwnAccountRecord(
            id=int(row["id"]),
            bank_code=str(row["bank_code"]),
            account_type=str(row["account_type"]),
            account_number_masked=str(row["account_number_masked"]),
            last4=str(row["last4"]),
            alias=row["alias"],
            currency=str(row["currency"]),
            is_active=bool(row["is_active"]),
            created_at_utc=str(row["created_at_utc"]),
            updated_at_utc=str(row["updated_at_utc"]),
        )

    @staticmethod
    def _row_to_card(row) -> OwnCardRecord:
        return OwnCardRecord(
            id=int(row["id"]),
            bank_code=str(row["bank_code"]),
            card_type=str(row["card_type"]),
            card_number_masked=str(row["card_number_masked"]),
            last4=str(row["last4"]),
            alias=row["alias"],
            linked_own_account_id=(
                int(row["linked_own_account_id"])
                if row["linked_own_account_id"] is not None
                else None
            ),
            is_active=bool(row["is_active"]),
            created_at_utc=str(row["created_at_utc"]),
            updated_at_utc=str(row["updated_at_utc"]),
        )
