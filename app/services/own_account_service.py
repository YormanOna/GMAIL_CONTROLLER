"""Servicio de administracion de cuentas/tarjetas propias y conciliacion estricta (Fase 5.3)."""

from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
import unicodedata

from storage.database import SQLiteDatabase
from storage.repositories.own_account_repo import (
    BankProfileRecord,
    OwnAccountLookupIndex,
    OwnAccountRecord,
    OwnAccountRepository,
    OwnCardRecord,
)
from storage.repositories.transaction_repo import TransactionRepository

REL_INTERNAL_OWN = "INTERNAL_OWN"
REL_EXTERNAL_OUTFLOW = "EXTERNAL_OUTFLOW"
REL_EXTERNAL_INFLOW = "EXTERNAL_INFLOW"
REL_UNKNOWN = "UNKNOWN"


def _norm(text: str | None) -> str:
    if not text:
        return ""
    nfd = unicodedata.normalize("NFD", text)
    return "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn").casefold().strip()


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class ReconciliationReport:
    total_evaluated: int
    internal_own: int
    external_outflow: int
    external_inflow: int
    unknown: int
    ambiguous_matches: int
    updated_rows: int


class OwnAccountService:
    """Administra cuentas y tarjetas propias sin inferir titularidad automaticamente."""

    def __init__(
        self,
        db: SQLiteDatabase,
        own_repo: OwnAccountRepository | None = None,
        tx_repo: TransactionRepository | None = None,
    ) -> None:
        self.db = db
        self.own_repo = own_repo or OwnAccountRepository(db)
        self.tx_repo = tx_repo or TransactionRepository(db)

    # --- Administracion explicita de cuentas, tarjetas y completitud ---

    def register_account(
        self,
        *,
        bank_code: str,
        account_type: str,
        account_number_masked: str,
        alias: str | None = None,
        currency: str = "USD",
    ) -> OwnAccountRecord:
        return self.own_repo.register_own_account(
            bank_code=bank_code,
            account_type=account_type,
            account_number_masked=account_number_masked,
            alias=alias,
            currency=currency,
        )

    def register_card(
        self,
        *,
        bank_code: str,
        card_type: str,
        card_number_masked: str,
        alias: str | None = None,
        linked_own_account_id: int | None = None,
    ) -> OwnCardRecord:
        return self.own_repo.register_own_card(
            bank_code=bank_code,
            card_type=card_type,
            card_number_masked=card_number_masked,
            alias=alias,
            linked_own_account_id=linked_own_account_id,
        )

    def link_card_to_account(self, card_id: int, own_account_id: int | None) -> bool:
        return self.own_repo.link_card_to_account(card_id, own_account_id)

    def set_own_accounts_complete(self, bank_code: str, complete: bool) -> BankProfileRecord:
        return self.own_repo.set_own_accounts_complete(bank_code, complete)

    def list_bank_profiles(self) -> list[BankProfileRecord]:
        return self.own_repo.list_bank_profiles()

    def list_accounts(self, *, bank_code: str | None = None) -> list[OwnAccountRecord]:
        return self.own_repo.list_own_accounts(bank_code=bank_code, active_only=True)

    def list_cards(self, *, bank_code: str | None = None) -> list[OwnCardRecord]:
        return self.own_repo.list_own_cards(bank_code=bank_code, active_only=True)

    # --- Conciliacion estricta sin N+1 ---

    @staticmethod
    def _classify_row(
        row,
        lookup: OwnAccountLookupIndex,
    ) -> tuple[int | None, int | None, int | None, str, int, bool]:
        """Devuelve (src_own_id, dst_own_id, own_card_id, relationship, is_internal, is_ambiguous)."""
        bank_code = str(row["bank_code"]).strip().lower()
        bank_name_norm = _norm(row["bank_name"])
        direction = str(row["direction"])

        src_state, src_rec = lookup.match_account(bank_code, row["source_account_masked"])
        card_state, card_rec = lookup.match_card(bank_code, row["card_number_masked"])

        is_ambiguous = src_state == "AMBIGUOUS" or card_state == "AMBIGUOUS"

        src_own_id: int | None = src_rec.id if (not is_ambiguous and src_rec is not None) else None
        own_card_id: int | None = card_rec.id if (not is_ambiguous and card_rec is not None) else None

        if (
            not is_ambiguous
            and src_own_id is None
            and card_rec is not None
            and card_rec.linked_own_account_id is not None
            and card_rec.linked_own_account_id in lookup.accounts_by_id
        ):
            src_own_id = card_rec.linked_own_account_id

        # Evaluar destino y evidencia externa
        dest_bank = (row["destination_bank"] or "").strip()
        dest_bank_norm = _norm(dest_bank)
        dest_is_other_entity = bool(
            dest_bank_norm and dest_bank_norm not in {bank_code, bank_name_norm}
        )

        dst_own_id: int | None = None
        if dest_is_other_entity:
            dst_state = "EXTERNAL_COUNTERPARTY"
        elif row["destination_account_masked"]:
            dst_state, dst_rec = lookup.match_account(bank_code, row["destination_account_masked"])
            if dst_state == "AMBIGUOUS":
                is_ambiguous = True
            elif dst_rec is not None:
                dst_own_id = dst_rec.id
        elif any(
            (row[col] or "").strip()
            for col in ("merchant", "atm_location", "service_provider")
        ):
            dst_state = "EXTERNAL_COUNTERPARTY"
        else:
            dst_state = "ABSENT"

        if is_ambiguous:
            # Ante ambiguedad en cualquier extremo, no asignar relacion ni cuentas dudosas.
            return None, None, None, REL_UNKNOWN, 0, True

        if (
            src_own_id is not None
            and dst_own_id is not None
            and src_own_id != dst_own_id
        ):
            return src_own_id, dst_own_id, own_card_id, REL_INTERNAL_OWN, 1, False

        if direction == "OUTFLOW" and src_own_id is not None:
            has_external_evidence = (dst_state == "EXTERNAL_COUNTERPARTY") or (
                dst_state == "NOT_FOUND" and lookup.is_bank_complete(bank_code)
            )
            rel = REL_EXTERNAL_OUTFLOW if has_external_evidence else REL_UNKNOWN
            return src_own_id, dst_own_id, own_card_id, rel, 0, False

        if direction == "INFLOW" and dst_own_id is not None:
            has_external_evidence = (src_state == "EXTERNAL_COUNTERPARTY") or (
                src_state == "NOT_FOUND" and lookup.is_bank_complete(bank_code)
            )
            rel = REL_EXTERNAL_INFLOW if has_external_evidence else REL_UNKNOWN
            return src_own_id, dst_own_id, own_card_id, rel, 0, False

        return src_own_id, dst_own_id, own_card_id, REL_UNKNOWN, 0, False

    def reconcile_account_transactions(
        self,
        account_id: int,
        *,
        bank_code: str | None = None,
    ) -> ReconciliationReport:
        """Recalcula relaciones contra cuentas propias en 1 lote SQL (sin consultas N+1)."""
        lookup = self.own_repo.load_lookup_index()

        clauses = ["account_id = ?"]
        params: list = [account_id]
        if bank_code is not None:
            clauses.append("bank_code = ?")
            params.append(bank_code.strip().lower())

        rows = self.db.get_connection().execute(
            f"""
            SELECT id, bank_code, bank_name, direction,
                   source_account_masked, destination_account_masked, destination_bank,
                   card_number_masked, merchant, atm_location, service_provider,
                   source_own_account_id, destination_own_account_id, own_card_id,
                   account_relationship, is_internal_transfer
            FROM bank_transactions
            WHERE {' AND '.join(clauses)};
            """,
            params,
        ).fetchall()

        if not rows:
            return ReconciliationReport(0, 0, 0, 0, 0, 0, 0)

        now = _utc_now_iso()
        updates: list[tuple] = []
        counts = {
            REL_INTERNAL_OWN: 0,
            REL_EXTERNAL_OUTFLOW: 0,
            REL_EXTERNAL_INFLOW: 0,
            REL_UNKNOWN: 0,
        }
        ambiguous_count = 0

        for row in rows:
            src_id, dst_id, card_id, rel, is_int, is_amb = self._classify_row(row, lookup)
            counts[rel] += 1
            if is_amb:
                ambiguous_count += 1

            changed = (
                row["source_own_account_id"] != src_id
                or row["destination_own_account_id"] != dst_id
                or row["own_card_id"] != card_id
                or row["account_relationship"] != rel
                or int(row["is_internal_transfer"]) != is_int
            )
            if changed:
                updates.append((src_id, dst_id, card_id, rel, is_int, now, int(row["id"])))

        if updates:
            with self.db.transaction() as conn:
                conn.executemany(
                    """
                    UPDATE bank_transactions
                    SET source_own_account_id = ?,
                        destination_own_account_id = ?,
                        own_card_id = ?,
                        account_relationship = ?,
                        is_internal_transfer = ?,
                        updated_at_utc = ?
                    WHERE id = ?;
                    """,
                    updates,
                )

        return ReconciliationReport(
            total_evaluated=len(rows),
            internal_own=counts[REL_INTERNAL_OWN],
            external_outflow=counts[REL_EXTERNAL_OUTFLOW],
            external_inflow=counts[REL_EXTERNAL_INFLOW],
            unknown=counts[REL_UNKNOWN],
            ambiguous_matches=ambiguous_count,
            updated_rows=len(updates),
        )

    def summarize_by_relationship(self, account_id: int) -> dict[str, dict[str, dict[str, Decimal]]]:
        """Totales exactos en Decimal agrupados por relacion -> moneda -> direccion."""
        rows = self.db.get_connection().execute(
            """
            SELECT account_relationship, currency, direction, amount_str
            FROM bank_transactions
            WHERE account_id = ?;
            """,
            (account_id,),
        ).fetchall()

        summary: dict[str, dict[str, dict[str, Decimal]]] = {}
        for row in rows:
            rel = str(row["account_relationship"])
            curr = str(row["currency"])
            direction = str(row["direction"])
            amt = Decimal(str(row["amount_str"]))
            dir_bucket = summary.setdefault(rel, {}).setdefault(curr, {})
            dir_bucket[direction] = dir_bucket.get(direction, Decimal("0")) + amt
        return summary
