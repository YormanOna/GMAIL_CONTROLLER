"""Prueba 29 (Fase 5.3): Cuentas propias, tarjetas independientes, ambiguedad y clasificacion estricta."""

from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
import sys
import unittest

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from models.bank import BankLabelMapping, CLEANING_OK, VALIDATION_VALID
from models.email_message import EmailMessage
from models.transaction import (
    BankTransaction,
    BatchRunResult,
    BatchStatus,
    CurrencySource,
    ParseResult,
    ParseStatus,
    ProcessingSummary,
    TransactionDirection,
    TransactionType,
)
from services.own_account_service import (
    OwnAccountService,
    REL_EXTERNAL_INFLOW,
    REL_EXTERNAL_OUTFLOW,
    REL_INTERNAL_OWN,
    REL_UNKNOWN,
)
from storage import (
    AccountRepository,
    EmailRepository,
    EmailStorageEntry,
    SQLiteDatabase,
    SyncRunRepository,
    TransactionRepository,
)


def _seed_tx(
    email_repo: EmailRepository,
    tx_repo: TransactionRepository,
    *,
    account_id: int,
    mapping_id: int,
    run_id: str,
    email_id: str,
    tx_type: TransactionType,
    direction: TransactionDirection,
    amount: str,
    source_account: str | None = None,
    dest_account: str | None = None,
    dest_bank: str | None = None,
    card_masked: str | None = None,
    merchant: str | None = None,
    service_provider: str | None = None,
) -> None:
    em = EmailMessage(
        id=email_id,
        sender="Banco Pichincha <banco@pichincha.com>",
        subject="NOTIFICACION",
        email_date=datetime(2026, 12, 8, 10, 0, tzinfo=timezone.utc),
        raw_html="<p>Demo</p>",
        original_content="<p>Demo</p>",
        clean_content="Demo",
    )
    email_repo.save_batch(
        [EmailStorageEntry(em, VALIDATION_VALID, "DEMO", True, CLEANING_OK, "OK")],
        account_id=account_id,
        label_mapping_id=mapping_id,
        label_id="Label_1",
        bank_code="pichincha",
        parser_version="4.7.5",
        run_id=run_id,
    )
    tx = BankTransaction(
        email_id=email_id,
        bank_code="pichincha",
        bank_name="Banco Pichincha",
        notification_type="DEMO",
        transaction_type=tx_type,
        direction=direction,
        amount=Decimal(amount),
        currency="USD",
        currency_source=CurrencySource.BANK_CONFIG,
        source_account=source_account,
        destination_account=dest_account,
        destination_bank=dest_bank,
        card_number_masked=card_masked,
        merchant=merchant,
        service_provider=service_provider,
        transaction_date=date(2026, 12, 8),
    )
    tx_repo.save_batch(
        [ParseResult(ParseStatus.OK, email_id, "pichincha", "Banco Pichincha", "DEMO", "P", tx)],
        account_id=account_id,
        label_mapping_id=mapping_id,
        bank_code="pichincha",
        run_id=run_id,
        parser_version="4.7.5",
    )


class Subphase53OwnAccountsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = SQLiteDatabase(":memory:")
        self.db.initialize()
        self.account_repo = AccountRepository(self.db)
        self.run_repo = SyncRunRepository(self.db)
        self.email_repo = EmailRepository(self.db)
        self.tx_repo = TransactionRepository(self.db)
        self.own_service = OwnAccountService(self.db, tx_repo=self.tx_repo)

        self.acc = self.account_repo.get_or_create_gmail_account("titular@ejemplo.test")
        self.mapping = self.account_repo.upsert_label_mapping(
            self.acc.id, BankLabelMapping("Label_1", "PICHINCHA", "pichincha")
        )
        run = BatchRunResult(
            run_id="run_53",
            mapping=self.mapping.to_domain(),
            source="local_raw",
            account_email="titular@ejemplo.test",
            summary=ProcessingSummary(BatchStatus.EMPTY, 0, 0, 0, 0),
        )
        self.run_repo.save_run(
            run, account_id=self.acc.id, label_mapping_id=self.mapping.id, parser_version="4.7.5"
        )

    def tearDown(self) -> None:
        self.db.close()

    def test_strict_classification_without_assuming_external_until_confirmed(self) -> None:
        # 1) Propia 1100 (******1100 y XXXXXX1100 comparten last4=1100)
        acc_1100 = self.own_service.register_account(
            bank_code="pichincha",
            account_type="CHECKING",
            account_number_masked="******1100",
            alias="Corriente 1100",
        )

        # Transferencia interna aun sin registrar 1101 -> UNKNOWN (NO asumir que 1101 es externa)
        _seed_tx(
            self.email_repo, self.tx_repo, account_id=self.acc.id, mapping_id=self.mapping.id, run_id="run_53",
            email_id="tx_to_1101", tx_type=TransactionType.TRANSFER, direction=TransactionDirection.OUTFLOW,
            amount="11.00", source_account="******1100", dest_account="******1101",
        )
        # Transferencia a cuenta desconocida 7293 SIN banco externo -> UNKNOWN hasta confirmar catalogo completo
        _seed_tx(
            self.email_repo, self.tx_repo, account_id=self.acc.id, mapping_id=self.mapping.id, run_id="run_53",
            email_id="tx_to_7293_samebank", tx_type=TransactionType.TRANSFER, direction=TransactionDirection.OUTFLOW,
            amount="20.00", source_account="******1100", dest_account="******7293",
        )
        # Transferencia interbancaria con banco externo explicito DE UNA -> EXTERNAL_OUTFLOW de inmediato
        _seed_tx(
            self.email_repo, self.tx_repo, account_id=self.acc.id, mapping_id=self.mapping.id, run_id="run_53",
            email_id="tx_deuna", tx_type=TransactionType.TRANSFER, direction=TransactionDirection.OUTFLOW,
            amount="2.15", source_account="******1100", dest_account="******7293", dest_bank="DE UNA",
        )
        # Pago de servicios usando XXXXXX1100 (misma cuenta 1100) -> EXTERNAL_OUTFLOW
        _seed_tx(
            self.email_repo, self.tx_repo, account_id=self.acc.id, mapping_id=self.mapping.id, run_id="run_53",
            email_id="tx_service", tx_type=TransactionType.PAYMENT, direction=TransactionDirection.OUTFLOW,
            amount="2.00", source_account="XXXXXX1100", service_provider="TIGO",
        )
        # Ingreso desde cuenta 9999 hacia propia 1100 -> UNKNOWN mientras catalogo no este completo
        _seed_tx(
            self.email_repo, self.tx_repo, account_id=self.acc.id, mapping_id=self.mapping.id, run_id="run_53",
            email_id="tx_inflow", tx_type=TransactionType.DEPOSIT, direction=TransactionDirection.INFLOW,
            amount="100.00", source_account="******9999", dest_account="******1100",
        )

        rep1 = self.own_service.reconcile_account_transactions(self.acc.id)
        self.assertEqual(rep1.internal_own, 0)
        self.assertEqual(rep1.external_outflow, 2)  # tx_deuna + tx_service
        self.assertEqual(rep1.external_inflow, 0)
        self.assertEqual(rep1.unknown, 3)

        # 2) Registrar cuenta propia 1101 y marcar catalogo completo
        acc_1101 = self.own_service.register_account(
            bank_code="pichincha",
            account_type="SAVINGS",
            account_number_masked="******1101",
            alias="Ahorros 1101",
        )
        self.own_service.set_own_accounts_complete("pichincha", True)

        rep2 = self.own_service.reconcile_account_transactions(self.acc.id)
        self.assertEqual(rep2.internal_own, 1)      # tx_to_1101
        self.assertEqual(rep2.external_outflow, 3)  # tx_deuna + tx_service + tx_to_7293_samebank
        self.assertEqual(rep2.external_inflow, 1)   # tx_inflow
        self.assertEqual(rep2.unknown, 0)

        row_int = self.tx_repo.get_by_email_id(self.acc.id, "tx_to_1101")[0]
        self.assertEqual(row_int["source_own_account_id"], acc_1100.id)
        self.assertEqual(row_int["destination_own_account_id"], acc_1101.id)
        self.assertTrue(row_int["is_internal_transfer"])

        totals_rel = self.own_service.summarize_by_relationship(self.acc.id)
        self.assertEqual(totals_rel[REL_INTERNAL_OWN]["USD"]["OUTFLOW"], Decimal("11.00"))
        self.assertEqual(totals_rel[REL_EXTERNAL_OUTFLOW]["USD"]["OUTFLOW"], Decimal("24.15"))
        self.assertEqual(totals_rel[REL_EXTERNAL_INFLOW]["USD"]["INFLOW"], Decimal("100.00"))

    def test_ambiguous_last4_prevents_automatic_assignment(self) -> None:
        # Dos cuentas distintas en Pichincha compartiendo los ultimos 4 digitos '1100'
        self.own_service.register_account(
            bank_code="pichincha", account_type="CHECKING", account_number_masked="******1100", alias="Cuenta A"
        )
        self.own_service.register_account(
            bank_code="pichincha", account_type="SAVINGS", account_number_masked="******1100", alias="Cuenta B"
        )
        self.own_service.set_own_accounts_complete("pichincha", True)

        _seed_tx(
            self.email_repo, self.tx_repo, account_id=self.acc.id, mapping_id=self.mapping.id, run_id="run_53",
            email_id="tx_ambig", tx_type=TransactionType.PAYMENT, direction=TransactionDirection.OUTFLOW,
            amount="5.00", source_account="******1100", service_provider="TIGO",
        )

        rep = self.own_service.reconcile_account_transactions(self.acc.id)
        self.assertEqual(rep.ambiguous_matches, 1)
        self.assertEqual(rep.unknown, 1)

        row = self.tx_repo.get_by_email_id(self.acc.id, "tx_ambig")[0]
        self.assertIsNone(row["source_own_account_id"])
        self.assertEqual(row["account_relationship"], REL_UNKNOWN)
        self.assertFalse(row["is_internal_transfer"])

    def test_independent_card_entity_and_underlying_account_linking(self) -> None:
        acc_1100 = self.own_service.register_account(
            bank_code="pichincha", account_type="CHECKING", account_number_masked="******1100", alias="Principal"
        )
        # Registrar tarjeta SIN vincular todavia a su cuenta subyacente (con numero completo -> se enmascara)
        card = self.own_service.register_card(
            bank_code="pichincha",
            card_type="DEBIT_CARD",
            card_number_masked="4532123456788197",
            alias="Debito Principal",
            linked_own_account_id=None,
        )
        self.assertEqual(card.card_number_masked, "************8197")
        self.assertEqual(card.last4, "8197")

        _seed_tx(
            self.email_repo, self.tx_repo, account_id=self.acc.id, mapping_id=self.mapping.id, run_id="run_53",
            email_id="tx_card_1", tx_type=TransactionType.CARD_PAYMENT, direction=TransactionDirection.OUTFLOW,
            amount="4.99", card_masked="************8197", merchant="GOOGLE Google One",
        )

        # Sin cuenta subyacente vinculada: own_card_id se asigna, pero source_own_account_id es None y relacion UNKNOWN
        rep_unlinked = self.own_service.reconcile_account_transactions(self.acc.id)
        self.assertEqual(rep_unlinked.unknown, 1)
        row1 = self.tx_repo.get_by_email_id(self.acc.id, "tx_card_1")[0]
        self.assertEqual(row1["own_card_id"], card.id)
        self.assertIsNone(row1["source_own_account_id"])

        # Vincular tarjeta a su cuenta bancaria subyacente y verificar cero N+1 al conciliar
        self.assertTrue(self.own_service.link_card_to_account(card.id, acc_1100.id))

        traced: list[str] = []
        conn = self.db.get_connection()
        conn.set_trace_callback(traced.append)
        try:
            rep_linked = self.own_service.reconcile_account_transactions(self.acc.id)
        finally:
            conn.set_trace_callback(None)

        self.assertEqual(rep_linked.external_outflow, 1)
        row2 = self.tx_repo.get_by_email_id(self.acc.id, "tx_card_1")[0]
        self.assertEqual(row2["own_card_id"], card.id)
        self.assertEqual(row2["source_own_account_id"], acc_1100.id)
        self.assertEqual(row2["account_relationship"], REL_EXTERNAL_OUTFLOW)
        # Numero acotado de consultas planas (3 lookup + 1 select txs + BEGIN/UPDATE/COMMIT)
        self.assertLessEqual(len(traced), 10)

    def test_self_transfer_same_account_id_never_classified_as_internal(self) -> None:
        self.own_service.register_account(
            bank_code="pichincha", account_type="CHECKING", account_number_masked="******1100", alias="Unica"
        )
        self.own_service.set_own_accounts_complete("pichincha", True)
        _seed_tx(
            self.email_repo, self.tx_repo, account_id=self.acc.id, mapping_id=self.mapping.id, run_id="run_53",
            email_id="tx_same", tx_type=TransactionType.TRANSFER, direction=TransactionDirection.OUTFLOW,
            amount="10.00", source_account="******1100", dest_account="******1100",
        )
        rep = self.own_service.reconcile_account_transactions(self.acc.id)
        self.assertEqual(rep.internal_own, 0)
        self.assertEqual(rep.unknown, 1)


if __name__ == "__main__":
    print("=" * 76)
    print("   FASE 5.3 - PRUEBAS UNITARIAS DE CUENTAS PROPIAS Y TARJETAS")
    print("=" * 76)
    unittest.main(verbosity=2)
