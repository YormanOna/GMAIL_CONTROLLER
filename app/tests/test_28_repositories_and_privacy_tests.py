"""Prueba 28 (Fase 5.2): Repositorios SQLite, multi-etiqueta, privacidad OTP y reprocesamiento."""

from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import sys
import unittest

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from models.bank import BankLabelMapping, CLEANING_OK, CLEANING_SKIPPED_NON_TRANSACTIONAL, VALIDATION_VALID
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
from storage import (
    AccountRepository,
    BankAssociationConflictError,
    EmailRepository,
    EmailStorageEntry,
    OTP_REDACTED_PLACEHOLDER,
    SECURITY_SNIPPET_PLACEHOLDER,
    SQLiteDatabase,
    STATUS_BANK_CONFLICT,
    SyncRunRepository,
    TransactionRepository,
)


def _make_email(
    email_id: str,
    *,
    thread_id: str = "thread_1",
    subject: str = "NOTIFICACION BANCO PICHINCHA",
    snippet: str = "Transferencia por 12.50",
    html: str = "<p>Contenido HTML de prueba</p>",
) -> EmailMessage:
    tz = timezone(timedelta(hours=-5))
    return EmailMessage(
        id=email_id,
        thread_id=thread_id,
        sender="Banco Pichincha <banco@pichincha.com>",
        subject=subject,
        date_header="Tue, 08 Dec 2026 15:00:00 +0000",
        email_date=datetime(2026, 12, 8, 10, 0, 0, tzinfo=tz),
        internal_date_ms=1796742000000,
        snippet=snippet,
        root_mime_type="text/html",
        selected_mime_type="text/html",
        raw_html=html,
        original_content=html,
        clean_content="Contenido limpio de prueba",
    )


def _make_parse_ok(
    email_id: str,
    *,
    bank_code: str = "pichincha",
    amount: str = "12.50",
    tx_date: date = date(2026, 12, 8),
    tx_time: time | None = None,
    base_amount: str | None = None,
    fee_amount: str | None = None,
    service_reference: str | None = None,
) -> ParseResult:
    tz = timezone(timedelta(hours=-5))
    tx = BankTransaction(
        email_id=email_id,
        bank_code=bank_code,
        bank_name="Banco Pichincha" if bank_code == "pichincha" else "Otro Banco",
        notification_type="PAGO_SERVICIOS" if base_amount else "TRANSFERENCIA_ENVIADA",
        transaction_type=TransactionType.PAYMENT if base_amount else TransactionType.TRANSFER,
        direction=TransactionDirection.OUTFLOW,
        amount=Decimal(amount),
        currency="USD",
        currency_source=CurrencySource.EXTRACTED,
        source_account="******1100",
        destination_account="******1101" if not base_amount else None,
        service_provider="TIGO" if base_amount else None,
        service_reference=service_reference,
        base_amount=Decimal(base_amount) if base_amount is not None else None,
        fee_amount=Decimal(fee_amount) if fee_amount is not None else None,
        reference="189396899" if not base_amount else None,
        transaction_date=tx_date,
        transaction_time=tx_time,
        email_date=datetime(2026, 12, 8, 10, 0, 0, tzinfo=tz),
    )
    return ParseResult(
        status=ParseStatus.OK,
        email_id=email_id,
        bank_code=bank_code,
        bank_name=tx.bank_name,
        notification_type=tx.notification_type,
        parser_name="TestParser",
        transaction=tx,
    )


def _make_run(run_id: str, mapping: BankLabelMapping, valid_count: int = 1) -> BatchRunResult:
    summary = ProcessingSummary(
        status=BatchStatus.SUCCESS,
        total_received=valid_count,
        within_limit=valid_count,
        unique_processed=valid_count,
        duplicate_occurrences=0,
        valid_transactions=valid_count,
    )
    return BatchRunResult(
        run_id=run_id,
        mapping=mapping,
        source="local_raw",
        account_email="cliente@ejemplo.test",
        summary=summary,
    )


class Subphase52RepositoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = SQLiteDatabase(":memory:")
        self.db.initialize()
        self.account_repo = AccountRepository(self.db)
        self.run_repo = SyncRunRepository(self.db)
        self.email_repo = EmailRepository(self.db)
        self.tx_repo = TransactionRepository(self.db)

    def tearDown(self) -> None:
        self.db.close()

    def test_composite_identity_across_accounts_and_shared_thread_id(self) -> None:
        acc1 = self.account_repo.get_or_create_gmail_account("cuenta1@ejemplo.test")
        acc2 = self.account_repo.get_or_create_gmail_account("cuenta2@ejemplo.test")
        m1 = self.account_repo.upsert_label_mapping(
            acc1.id, BankLabelMapping("Label_A", "PICHINCHA", "pichincha")
        )
        m2 = self.account_repo.upsert_label_mapping(
            acc2.id, BankLabelMapping("Label_A", "PICHINCHA", "pichincha")
        )
        self.run_repo.save_run(_make_run("run_1", m1.to_domain(), 2), account_id=acc1.id, label_mapping_id=m1.id, parser_version="4.7.5")
        self.run_repo.save_run(_make_run("run_2", m2.to_domain(), 1), account_id=acc2.id, label_mapping_id=m2.id, parser_version="4.7.5")

        # Dos correos distintos compartiendo el mismo thread_id en cuenta 1
        e1 = _make_email("msg_shared_id", thread_id="thread_comun")
        e2 = _make_email("msg_second_in_thread", thread_id="thread_comun")
        entries_acc1 = [
            EmailStorageEntry(e1, VALIDATION_VALID, "TRANSFERENCIA_ENVIADA", True, CLEANING_OK, "OK"),
            EmailStorageEntry(e2, VALIDATION_VALID, "TRANSFERENCIA_ENVIADA", True, CLEANING_OK, "OK"),
        ]
        rep1 = self.email_repo.save_batch(
            entries_acc1,
            account_id=acc1.id,
            label_mapping_id=m1.id,
            label_id=m1.label_id,
            bank_code="pichincha",
            parser_version="4.7.5",
            run_id="run_1",
        )
        self.assertEqual(rep1.emails_inserted, 2)
        self.tx_repo.save_batch(
            [_make_parse_ok("msg_shared_id", amount="10.00"), _make_parse_ok("msg_second_in_thread", amount="10.00")],
            account_id=acc1.id,
            label_mapping_id=m1.id,
            bank_code="pichincha",
            run_id="run_1",
            parser_version="4.7.5",
        )

        # Mismo email_id en otra cuenta Gmail NO colisiona
        rep2 = self.email_repo.save_batch(
            [EmailStorageEntry(_make_email("msg_shared_id"), VALIDATION_VALID, "TRANSFERENCIA_ENVIADA", True, CLEANING_OK, "OK")],
            account_id=acc2.id,
            label_mapping_id=m2.id,
            label_id=m2.label_id,
            bank_code="pichincha",
            parser_version="4.7.5",
            run_id="run_2",
        )
        self.assertEqual(rep2.emails_inserted, 1)
        self.tx_repo.save_batch(
            [_make_parse_ok("msg_shared_id", amount="99.99")],
            account_id=acc2.id,
            label_mapping_id=m2.id,
            bank_code="pichincha",
            run_id="run_2",
            parser_version="4.7.5",
        )

        self.assertEqual(self.tx_repo.summarize_totals(acc1.id)["USD"]["OUTFLOW"], Decimal("20.00"))
        self.assertEqual(self.tx_repo.summarize_totals(acc2.id)["USD"]["OUTFLOW"], Decimal("99.99"))

    def test_multi_label_same_bank_and_cross_bank_conflict_blocked(self) -> None:
        acc = self.account_repo.get_or_create_gmail_account("multi@ejemplo.test")
        m_p1 = self.account_repo.upsert_label_mapping(
            acc.id, BankLabelMapping("Label_P1", "PICHINCHA A", "pichincha")
        )
        m_p2 = self.account_repo.upsert_label_mapping(
            acc.id, BankLabelMapping("Label_P2", "PICHINCHA B", "pichincha")
        )
        m_other = self.account_repo.upsert_label_mapping(
            acc.id, BankLabelMapping("Label_OTHER", "OTRO BANCO", "otro_banco")
        )

        # No permite reasignar silenciosamente una etiqueta a otro banco
        with self.assertRaises(BankAssociationConflictError):
            self.account_repo.upsert_label_mapping(
                acc.id, BankLabelMapping("Label_P1", "PICHINCHA A", "otro_banco")
            )

        self.run_repo.save_run(_make_run("r1", m_p1.to_domain()), account_id=acc.id, label_mapping_id=m_p1.id, parser_version="4.7.5")
        self.run_repo.save_run(_make_run("r2", m_p2.to_domain()), account_id=acc.id, label_mapping_id=m_p2.id, parser_version="4.7.5")
        self.run_repo.save_run(_make_run("r3", m_other.to_domain()), account_id=acc.id, label_mapping_id=m_other.id, parser_version="4.7.5")

        entry = EmailStorageEntry(_make_email("m_multi"), VALIDATION_VALID, "TRANSFERENCIA_ENVIADA", True, CLEANING_OK, "OK")
        # 1) Procesado bajo Label_P1 (pichincha)
        self.email_repo.save_batch([entry], account_id=acc.id, label_mapping_id=m_p1.id, label_id="Label_P1", bank_code="pichincha", parser_version="4.7.5", run_id="r1")
        tx_rep1 = self.tx_repo.save_batch([_make_parse_ok("m_multi", amount="25.00")], account_id=acc.id, label_mapping_id=m_p1.id, bank_code="pichincha", run_id="r1", parser_version="4.7.5")
        self.assertEqual(tx_rep1.inserted, 1)

        # 2) Mismo correo bajo segunda etiqueta Label_P2 del MISMO banco -> registra 2da etiqueta sin duplicar transaccion
        rep_p2 = self.email_repo.save_batch([entry], account_id=acc.id, label_mapping_id=m_p2.id, label_id="Label_P2", bank_code="pichincha", parser_version="4.7.5", run_id="r2")
        self.assertEqual(rep_p2.emails_existing, 1)
        self.assertEqual(rep_p2.bank_conflicts, ())
        tx_rep2 = self.tx_repo.save_batch([_make_parse_ok("m_multi", amount="25.00")], account_id=acc.id, label_mapping_id=m_p2.id, bank_code="pichincha", run_id="r2", parser_version="4.7.5")
        self.assertEqual(tx_rep2.inserted, 0)
        self.assertEqual(tx_rep2.skipped_existing, 1)
        self.assertEqual(self.tx_repo.count_transactions(acc.id), 1)

        # 3) Mismo correo bajo Label_OTHER de OTRO banco -> registra BANK_CONFLICT y bloquea sobrescritura
        rep_other = self.email_repo.save_batch([entry], account_id=acc.id, label_mapping_id=m_other.id, label_id="Label_OTHER", bank_code="otro_banco", parser_version="4.7.5", run_id="r3")
        self.assertEqual(rep_other.bank_conflicts, ("m_multi",))
        tx_rep3 = self.tx_repo.save_batch(
            [_make_parse_ok("m_multi", bank_code="otro_banco", amount="999.00")],
            account_id=acc.id,
            label_mapping_id=m_other.id,
            bank_code="otro_banco",
            run_id="r3",
            parser_version="4.7.5",
            conflict_email_ids=set(rep_other.bank_conflicts),
        )
        self.assertEqual(tx_rep3.blocked_conflicts, ("m_multi",))
        self.assertEqual(self.tx_repo.summarize_totals(acc.id)["USD"]["OUTFLOW"], Decimal("25.00"))

        states = self.email_repo.list_email_label_states(acc.id, "m_multi")
        self.assertEqual(len(states), 3)
        self.assertEqual(states[2]["parse_status"], STATUS_BANK_CONFLICT)

    def test_otp_not_persisted_and_queries_never_touch_email_bodies(self) -> None:
        acc = self.account_repo.get_or_create_gmail_account("priv@ejemplo.test")
        m = self.account_repo.upsert_label_mapping(
            acc.id, BankLabelMapping("Label_1", "PICHINCHA", "pichincha")
        )
        self.run_repo.save_run(_make_run("r_priv", m.to_domain(), 1), account_id=acc.id, label_mapping_id=m.id, parser_version="4.7.5")

        secret_otp = "739201"
        otp_email = _make_email(
            "m_otp",
            subject=f"Código de seguridad {secret_otp}",
            snippet=f"Tu código de seguridad es {secret_otp}",
            html=f"<p>El código de seguridad es {secret_otp}</p>",
        )
        tx_email = _make_email("m_tx", html="<p>HTML pesado de movimiento</p>")

        self.email_repo.save_batch(
            [
                EmailStorageEntry(
                    otp_email, VALIDATION_VALID, "SEGURIDAD_CODIGO_OTP", False,
                    CLEANING_SKIPPED_NON_TRANSACTIONAL, "SKIPPED_NON_TRANSACTIONAL", is_security=True,
                ),
                EmailStorageEntry(
                    tx_email, VALIDATION_VALID, "PAGO_SERVICIOS", True, CLEANING_OK, "OK",
                ),
            ],
            account_id=acc.id,
            label_mapping_id=m.id,
            label_id="Label_1",
            bank_code="pichincha",
            parser_version="4.7.5",
            run_id="r_priv",
        )
        self.tx_repo.save_batch(
            [_make_parse_ok("m_tx", amount="2.00", base_amount="2.00", fee_amount="0.00", service_reference="0998850132", tx_time=time(12, 48))],
            account_id=acc.id,
            label_mapping_id=m.id,
            bank_code="pichincha",
            run_id="r_priv",
            parser_version="4.7.5",
        )

        # Verificar OTP omitido por completo en email_bodies y redactado en emails
        self.assertIsNone(self.email_repo.get_email_body(acc.id, "m_otp"))
        otp_meta = self.email_repo.get_email_metadata(acc.id, "m_otp")
        assert otp_meta is not None
        self.assertEqual(otp_meta["snippet"], SECURITY_SNIPPET_PLACEHOLDER)
        self.assertNotIn(secret_otp, otp_meta["subject"])
        self.assertIn(OTP_REDACTED_PLACEHOLDER, otp_meta["subject"])

        # Verificar que consultar movimientos NUNCA toca email_bodies
        traced_sql: list[str] = []
        conn = self.db.get_connection()
        conn.set_trace_callback(traced_sql.append)
        try:
            page = self.tx_repo.list_transactions_page(acc.id, limit=10)
            counts = self.email_repo.count_status_by_label(acc.id, "Label_1")
        finally:
            conn.set_trace_callback(None)

        self.assertEqual(len(page), 1)
        self.assertFalse(any("email_bodies" in sql.lower() for sql in traced_sql))
        self.assertEqual(counts, {"OK": 1, "SKIPPED_NON_TRANSACTIONAL": 1})

        # Verificar covering index en conteo de estados y reconstruccion Decimal exacta
        plan = self.db.explain_query_plan(
            "SELECT parse_status, COUNT(*) FROM email_label_mappings "
            "WHERE account_id = ? AND label_id = ? GROUP BY parse_status;",
            (acc.id, "Label_1"),
        )
        self.assertTrue(any("COVERING INDEX" in row["detail"].upper() for row in plan))

        domain_tx = self.tx_repo.row_to_domain(page[0])
        self.assertEqual(domain_tx.amount, Decimal("2.00"))
        self.assertEqual(domain_tx.base_amount, Decimal("2.00"))
        self.assertEqual(domain_tx.fee_amount, Decimal("0.00"))
        self.assertEqual(domain_tx.service_reference, "0998850132")
        self.assertEqual(domain_tx.transaction_time, time(12, 48))

    def test_reprocessing_policy_updates_or_cleans_obsolete_on_parser_version_change(self) -> None:
        acc = self.account_repo.get_or_create_gmail_account("reproc@ejemplo.test")
        m = self.account_repo.upsert_label_mapping(
            acc.id, BankLabelMapping("Label_R", "PICHINCHA", "pichincha")
        )
        self.run_repo.save_run(_make_run("r_v1", m.to_domain()), account_id=acc.id, label_mapping_id=m.id, parser_version="4.7.5")
        self.run_repo.save_run(_make_run("r_v2", m.to_domain()), account_id=acc.id, label_mapping_id=m.id, parser_version="4.8.0")

        self.email_repo.save_batch(
            [EmailStorageEntry(_make_email("m_rep"), VALIDATION_VALID, "TRANSFERENCIA_ENVIADA", True, CLEANING_OK, "OK")],
            account_id=acc.id, label_mapping_id=m.id, label_id="Label_R", bank_code="pichincha", parser_version="4.7.5", run_id="r_v1",
        )
        self.tx_repo.save_batch(
            [_make_parse_ok("m_rep", amount="10.00")],
            account_id=acc.id, label_mapping_id=m.id, bank_code="pichincha", run_id="r_v1", parser_version="4.7.5",
        )

        # 1) Nuevo parser_version con nuevo monto -> actualiza sin duplicar
        rep_up = self.tx_repo.save_batch(
            [_make_parse_ok("m_rep", amount="15.75")],
            account_id=acc.id, label_mapping_id=m.id, bank_code="pichincha", run_id="r_v2", parser_version="4.8.0",
        )
        self.assertEqual(rep_up.updated, 1)
        self.assertEqual(self.tx_repo.count_transactions(acc.id), 1)
        self.assertEqual(self.tx_repo.summarize_totals(acc.id)["USD"]["OUTFLOW"], Decimal("15.75"))

        # 2) Reprocesamiento explicito donde el correo pasa a PARSE_ERROR -> elimina el movimiento obsoleto
        err_res = ParseResult(
            status=ParseStatus.PARSE_ERROR,
            email_id="m_rep",
            bank_code="pichincha",
            bank_name="Banco Pichincha",
            notification_type="TRANSFERENCIA_ENVIADA",
            parser_name="TestParser",
            transaction=None,
            errors=("Error detectado en nueva version",),
        )
        rep_del = self.tx_repo.save_batch(
            [err_res],
            account_id=acc.id, label_mapping_id=m.id, bank_code="pichincha", run_id="r_v2", parser_version="4.8.1",
        )
        self.assertEqual(rep_del.deleted_obsolete, 1)
        self.assertEqual(self.tx_repo.count_transactions(acc.id), 0)

    def test_keyset_and_offset_pagination_over_transactions(self) -> None:
        acc = self.account_repo.get_or_create_gmail_account("pag@ejemplo.test")
        m = self.account_repo.upsert_label_mapping(
            acc.id, BankLabelMapping("Label_P", "PICHINCHA", "pichincha")
        )
        self.run_repo.save_run(_make_run("r_pag", m.to_domain(), 7), account_id=acc.id, label_mapping_id=m.id, parser_version="4.7.5")

        entries = [
            EmailStorageEntry(_make_email(f"m_{i:02d}"), VALIDATION_VALID, "TRANSFERENCIA_ENVIADA", True, CLEANING_OK, "OK")
            for i in range(1, 8)
        ]
        parses = [
            _make_parse_ok(f"m_{i:02d}", amount="5.00", tx_date=date(2026, 12, i))
            for i in range(1, 8)
        ]
        self.email_repo.save_batch(entries, account_id=acc.id, label_mapping_id=m.id, label_id="Label_P", bank_code="pichincha", parser_version="4.7.5", run_id="r_pag")
        self.tx_repo.save_batch(parses, account_id=acc.id, label_mapping_id=m.id, bank_code="pichincha", run_id="r_pag", parser_version="4.7.5")

        p1 = self.tx_repo.list_transactions_page(acc.id, limit=3)
        self.assertEqual([r["email_id"] for r in p1], ["m_07", "m_06", "m_05"])

        last = p1[-1]
        p2_cursor = self.tx_repo.list_transactions_page(
            acc.id, limit=3, cursor=(last["transaction_date"], last["id"])
        )
        self.assertEqual([r["email_id"] for r in p2_cursor], ["m_04", "m_03", "m_02"])

        p3_offset = self.tx_repo.list_transactions_page(acc.id, limit=3, offset=6)
        self.assertEqual([r["email_id"] for r in p3_offset], ["m_01"])


if __name__ == "__main__":
    print("=" * 76)
    print("   FASE 5.2 - PRUEBAS UNITARIAS DE REPOSITORIOS Y MULTI-ETIQUETA")
    print("=" * 76)
    unittest.main(verbosity=2)
