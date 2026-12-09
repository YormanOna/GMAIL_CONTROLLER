"""Prueba 31 (Fase 5.5): Rendimiento SQLite, WAL, paginacion keyset, ausencia de N+1 y EXPLAIN QUERY PLAN."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
import sys
import tempfile
import time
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
from services.own_account_service import OwnAccountService
from storage import (
    AccountRepository,
    EmailRepository,
    EmailStorageEntry,
    SQLiteDatabase,
    SyncRunRepository,
    TransactionRepository,
)


def _count_sql_phases(statements: list[str]) -> dict[str, int]:
    """Resume conteos por tipo de sentencia SQL sin imprimir lotes grandes."""
    selects = 0
    commits = 0
    writes = 0
    for stmt in statements:
        head = stmt.strip().rstrip(";").split(None, 1)[0].upper() if stmt.strip() else ""
        if head == "SELECT":
            selects += 1
        elif head == "COMMIT":
            commits += 1
        elif head in {"INSERT", "UPDATE", "DELETE"}:
            writes += 1
    return {"selects": selects, "commits": commits, "writes": writes}


def _make_synthetic_batch(
    start_idx: int,
    count: int,
    *,
    bank_code: str = "pichincha",
    label_id: str = "Label_Perf",
) -> tuple[list[EmailStorageEntry], list[ParseResult], Decimal]:
    """Genera un lote ligero en memoria de correos y transacciones sinteticas."""
    entries: list[EmailStorageEntry] = []
    parse_results: list[ParseResult] = []
    total = Decimal("0.00")
    base_date = date(2026, 1, 1)

    for offset in range(count):
        seq = start_idx + offset
        eid = f"{bank_code[:3]}_perf_{seq:05d}"
        tx_date = base_date + timedelta(days=seq % 330)
        email_dt = datetime(tx_date.year, tx_date.month, tx_date.day, 12, 0, tzinfo=timezone.utc)
        amount = Decimal(f"{(seq % 90) + 1}.25")
        total += amount
        is_alt = (seq % 4 == 0)

        em = EmailMessage(
            id=eid,
            thread_id=f"thr_{seq // 5:04d}",
            source_label="PERF_LABEL",
            label_ids=(label_id,),
            sender="notificaciones@ejemplo.com",
            subject="Notificacion de prueba",
            email_date=email_dt,
            raw_plain="Movimiento sintetico",
            clean_content="Movimiento sintetico",
        )
        entries.append(
            EmailStorageEntry(
                email=em,
                validation_status=VALIDATION_VALID,
                notification_type="TRANSFERENCIA_ENVIADA",
                is_transactional=True,
                cleaning_status=CLEANING_OK,
                parse_status=ParseStatus.OK.value if not is_alt else ParseStatus.SKIPPED_NON_TRANSACTIONAL.value,
            )
        )
        tx = BankTransaction(
            email_id=eid,
            bank_code=bank_code,
            bank_name=f"Banco {bank_code.title()}",
            notification_type="TRANSFERENCIA_ENVIADA",
            transaction_type=TransactionType.TRANSFER if not is_alt else TransactionType.PAYMENT,
            direction=TransactionDirection.OUTFLOW,
            amount=amount,
            currency="USD",
            currency_source=CurrencySource.BANK_CONFIG,
            source_account="******1100",
            destination_account="******1101" if not is_alt else "******9999",
            reference=f"REF{seq:06d}",
            transaction_date=tx_date,
            email_date=email_dt,
        )
        parse_results.append(
            ParseResult(
                status=ParseStatus.OK,
                email_id=eid,
                bank_code=bank_code,
                bank_name=f"Banco {bank_code.title()}",
                notification_type="TRANSFERENCIA_ENVIADA",
                parser_name="synthetic_perf",
                transaction=tx,
            )
        )
    return entries, parse_results, total


def _seed_batch(
    db: SQLiteDatabase,
    account_id: int,
    label_mapping_id: int,
    mapping: BankLabelMapping,
    run_id: str,
    start_idx: int,
    count: int,
) -> Decimal:
    entries, parse_results, batch_total = _make_synthetic_batch(
        start_idx,
        count,
        bank_code=mapping.bank_code,
        label_id=mapping.label_id,
    )
    summary = ProcessingSummary(
        status=BatchStatus.SUCCESS,
        total_received=count,
        within_limit=count,
        unique_processed=count,
        duplicate_occurrences=0,
        valid_transactions=count,
        totals_by_currency_direction={"USD": {"OUTFLOW": batch_total}},
    )
    batch = BatchRunResult(
        run_id=run_id,
        mapping=mapping,
        source="local_raw",
        account_email="perf@ejemplo.com",
        summary=summary,
        transactions=tuple(pr.transaction for pr in parse_results if pr.transaction is not None),
        parse_results=tuple(parse_results),
    )
    SyncRunRepository(db).save_run(
        batch,
        account_id=account_id,
        label_mapping_id=label_mapping_id,
        parser_version="5.5-perf",
    )
    EmailRepository(db).save_batch(
        entries,
        account_id=account_id,
        label_mapping_id=label_mapping_id,
        label_id=mapping.label_id,
        bank_code=mapping.bank_code,
        parser_version="5.5-perf",
        run_id=run_id,
    )
    TransactionRepository(db).save_batch(
        parse_results,
        account_id=account_id,
        label_mapping_id=label_mapping_id,
        bank_code=mapping.bank_code,
        run_id=run_id,
        parser_version="5.5-perf",
    )
    return batch_total


class Subphase55PerformanceTests(unittest.TestCase):
    """Pruebas ligeras de planes de ejecucion, WAL, batching, keyset y ausencia de N+1."""

    def test_explain_query_plan_uses_indexes_and_avoids_email_bodies_and_temp_sort(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db = SQLiteDatabase(Path(tmpdir) / "eqp.db")
            db.initialize()
            try:
                acc_repo = AccountRepository(db)
                acc1 = acc_repo.get_or_create_gmail_account("uno@ejemplo.com")
                acc2 = acc_repo.get_or_create_gmail_account("dos@ejemplo.com")

                m1 = BankLabelMapping("Label_A", "BANCO A", "bank_a")
                m2 = BankLabelMapping("Label_B", "BANCO B", "bank_b")
                lm1 = acc_repo.upsert_label_mapping(acc1.id, m1)
                lm2 = acc_repo.upsert_label_mapping(acc2.id, m2)

                _seed_batch(db, acc1.id, lm1.id, m1, "run_a", 1, 150)
                _seed_batch(db, acc2.id, lm2.id, m2, "run_b", 151, 150)

                own = OwnAccountService(db)
                own.register_account(
                    bank_code="bank_a",
                    account_type="CHECKING",
                    account_number_masked="******1100",
                )
                own.register_account(
                    bank_code="bank_a",
                    account_type="SAVINGS",
                    account_number_masked="******1101",
                )
                own.register_card(
                    bank_code="bank_a",
                    card_type="DEBIT_CARD",
                    card_number_masked="************8197",
                )
                own.set_own_accounts_complete("bank_a", True)
                own.reconcile_account_transactions(acc1.id, bank_code="bank_a")

                conn = db.get_connection()
                conn.execute("ANALYZE;")

                def explain(sql: str, params: tuple) -> list[str]:
                    rows = conn.execute("EXPLAIN QUERY PLAN " + sql, params).fetchall()
                    return [str(r["detail"]) for r in rows]

                plan_page = explain(
                    "SELECT * FROM bank_transactions WHERE account_id = ? "
                    "ORDER BY transaction_date DESC, id DESC LIMIT ?",
                    (acc1.id, 25),
                )
                self.assertTrue(any("idx_tx_account_date_id" in d for d in plan_page), plan_page)
                self.assertFalse(any("TEMP B-TREE" in d or "SCAN" in d or "email_bodies" in d for d in plan_page), plan_page)

                plan_keyset = explain(
                    "SELECT * FROM bank_transactions WHERE account_id = ? "
                    "AND (transaction_date, id) < (?, ?) "
                    "ORDER BY transaction_date DESC, id DESC LIMIT ?",
                    (acc1.id, "2026-06-01", 100, 25),
                )
                self.assertTrue(
                    any("idx_tx_account_date_id" in d and "transaction_date<?" in d for d in plan_keyset),
                    plan_keyset,
                )
                self.assertFalse(any("TEMP B-TREE" in d or "SCAN" in d for d in plan_keyset), plan_keyset)

                plan_rel = explain(
                    "SELECT * FROM bank_transactions WHERE account_id = ? "
                    "AND account_relationship = ? ORDER BY transaction_date DESC LIMIT ?",
                    (acc1.id, "EXTERNAL_OUTFLOW", 25),
                )
                self.assertTrue(any("idx_tx_account_rel_date" in d for d in plan_rel), plan_rel)
                self.assertFalse(any("TEMP B-TREE" in d or "SCAN" in d for d in plan_rel), plan_rel)

                plan_bank_type = explain(
                    "SELECT * FROM bank_transactions WHERE account_id = ? "
                    "AND bank_code = ? AND transaction_type = ?",
                    (acc1.id, "bank_a", "PAGO"),
                )
                self.assertTrue(any("idx_tx_account_bank_type" in d for d in plan_bank_type), plan_bank_type)
                self.assertFalse(any("SCAN" in d for d in plan_bank_type), plan_bank_type)

                plan_elm = explain(
                    "SELECT parse_status, COUNT(*) FROM email_label_mappings "
                    "WHERE account_id = ? AND label_id = ? GROUP BY parse_status",
                    (acc1.id, "Label_A"),
                )
                self.assertTrue(any("idx_elm_account_label_status" in d for d in plan_elm), plan_elm)
                self.assertFalse(any("SCAN" in d for d in plan_elm), plan_elm)

                plan_emails = explain(
                    "SELECT email_id FROM emails WHERE account_id = ? "
                    "ORDER BY email_date_iso DESC, email_id DESC LIMIT ?",
                    (acc1.id, 25),
                )
                self.assertTrue(any("idx_emails_account_date" in d for d in plan_emails), plan_emails)

                plan_own_acc = explain(
                    "SELECT id FROM own_accounts WHERE bank_code = ? AND is_active = 1",
                    ("bank_a",),
                )
                self.assertTrue(any("idx_own_accounts_lookup" in d for d in plan_own_acc), plan_own_acc)

                plan_own_card = explain(
                    "SELECT id FROM own_cards WHERE bank_code = ? AND is_active = 1",
                    ("bank_a",),
                )
                self.assertTrue(any("idx_own_cards_lookup" in d for d in plan_own_card), plan_own_card)
            finally:
                db.close()

    def test_batch_write_lazy_cold_open_connection_reuse_and_no_n_plus_1(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "perf_1000.db"
            db = SQLiteDatabase(db_path)
            db.initialize()
            expected_total = Decimal("0.00")

            try:
                conn = db.get_connection()
                self.assertIs(db.get_connection(), conn)
                self.assertEqual(str(conn.execute("PRAGMA journal_mode;").fetchone()[0]).lower(), "wal")
                self.assertEqual(int(conn.execute("PRAGMA foreign_keys;").fetchone()[0]), 1)

                acc_repo = AccountRepository(db)
                acc = acc_repo.get_or_create_gmail_account("perf@ejemplo.com")
                mapping = BankLabelMapping("Label_Perf", "PICHINCHA PERF", "pichincha")
                lmap = acc_repo.upsert_label_mapping(acc.id, mapping)

                entries_1, prs_1, total_1 = _make_synthetic_batch(1, 500)
                expected_total += total_1
                SyncRunRepository(db).save_run(
                    BatchRunResult(
                        run_id="run_b1",
                        mapping=mapping,
                        source="local_raw",
                        account_email="perf@ejemplo.com",
                        summary=ProcessingSummary(
                            status=BatchStatus.SUCCESS,
                            total_received=500,
                            within_limit=500,
                            unique_processed=500,
                            duplicate_occurrences=0,
                            valid_transactions=500,
                            totals_by_currency_direction={"USD": {"OUTFLOW": total_1}},
                        ),
                        transactions=tuple(p.transaction for p in prs_1 if p.transaction),
                        parse_results=tuple(prs_1),
                    ),
                    account_id=acc.id,
                    label_mapping_id=lmap.id,
                    parser_version="5.5",
                )

                traced_email_sql: list[str] = []
                conn.set_trace_callback(traced_email_sql.append)
                try:
                    t0 = time.perf_counter()
                    EmailRepository(db).save_batch(
                        entries_1,
                        account_id=acc.id,
                        label_mapping_id=lmap.id,
                        label_id=mapping.label_id,
                        bank_code=mapping.bank_code,
                        parser_version="5.5",
                        run_id="run_b1",
                    )
                    email_elapsed = time.perf_counter() - t0
                finally:
                    conn.set_trace_callback(None)

                # Con executemany, 500 correos usan solo 2 SELECTs y 1 COMMIT (cero N+1)
                email_phases = _count_sql_phases(traced_email_sql)
                self.assertLessEqual(email_phases["selects"], 3, f"Demasiados SELECTs: {email_phases}")
                self.assertEqual(email_phases["commits"], 1, f"Se esperaba 1 COMMIT: {email_phases}")
                self.assertLess(email_elapsed, 2.0)

                traced_tx_sql: list[str] = []
                conn.set_trace_callback(traced_tx_sql.append)
                try:
                    t1 = time.perf_counter()
                    TransactionRepository(db).save_batch(
                        prs_1,
                        account_id=acc.id,
                        label_mapping_id=lmap.id,
                        bank_code=mapping.bank_code,
                        run_id="run_b1",
                        parser_version="5.5",
                    )
                    tx_elapsed = time.perf_counter() - t1
                finally:
                    conn.set_trace_callback(None)

                tx_phases = _count_sql_phases(traced_tx_sql)
                self.assertLessEqual(tx_phases["selects"], 2, f"Demasiados SELECTs: {tx_phases}")
                self.assertEqual(tx_phases["commits"], 1, f"Se esperaba 1 COMMIT: {tx_phases}")
                self.assertLess(tx_elapsed, 2.0)

                expected_total += _seed_batch(db, acc.id, lmap.id, mapping, "run_b2", 501, 500)
                account_id = acc.id
            finally:
                db.close()

            # Reapertura en frio: no debe cargar los 1,000 registros a memoria
            db2 = SQLiteDatabase(db_path)
            t_open = time.perf_counter()
            db2.initialize()
            tx_repo2 = TransactionRepository(db2)
            conn2 = db2.get_connection()

            traced_page_sql: list[str] = []
            conn2.set_trace_callback(traced_page_sql.append)
            try:
                first_page = tx_repo2.list_transactions_page(account_id, limit=25, offset=0)
            finally:
                conn2.set_trace_callback(None)
            open_and_page_elapsed = time.perf_counter() - t_open

            try:
                self.assertEqual(len(first_page), 25)
                self.assertEqual(len(traced_page_sql), 1)
                self.assertNotIn("email_bodies", traced_page_sql[0].lower())
                self.assertLess(open_and_page_elapsed, 1.0)
                self.assertEqual(tx_repo2.summarize_totals(account_id)["USD"]["OUTFLOW"], expected_total)
            finally:
                db2.close()

    def test_keyset_vs_offset_pagination_consistency_and_no_n_plus_1_reconciliation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db = SQLiteDatabase(Path(tmpdir) / "pagination_1000.db")
            db.initialize()
            try:
                acc_repo = AccountRepository(db)
                acc = acc_repo.get_or_create_gmail_account("perf@ejemplo.com")
                mapping = BankLabelMapping("Label_Perf", "PICHINCHA PERF", "pichincha")
                lmap = acc_repo.upsert_label_mapping(acc.id, mapping)
                expected_total = _seed_batch(db, acc.id, lmap.id, mapping, "run_p1", 1, 500)
                expected_total += _seed_batch(db, acc.id, lmap.id, mapping, "run_p2", 501, 500)

                own = OwnAccountService(db)
                own.register_account(
                    bank_code="pichincha",
                    account_type="CHECKING",
                    account_number_masked="******1100",
                )
                own.register_account(
                    bank_code="pichincha",
                    account_type="SAVINGS",
                    account_number_masked="******1101",
                )
                own.set_own_accounts_complete("pichincha", True)

                conn = db.get_connection()
                traced_rec: list[str] = []
                conn.set_trace_callback(traced_rec.append)
                try:
                    t_rec = time.perf_counter()
                    rec = own.reconcile_account_transactions(acc.id, bank_code="pichincha")
                    rec_elapsed = time.perf_counter() - t_rec
                finally:
                    conn.set_trace_callback(None)

                # Sin N+1: solo 4 SELECTs de carga + 1 transaccion executemany sobre las 1,000 filas
                rec_phases = _count_sql_phases(traced_rec)
                self.assertLessEqual(rec_phases["selects"], 5, f"SELECTs excesivos en reconciliacion: {rec_phases}")
                self.assertEqual(rec_phases["commits"], 1, f"Se esperaba 1 COMMIT en reconciliacion: {rec_phases}")
                self.assertEqual(rec.total_evaluated, 1000)
                self.assertEqual(rec.internal_own, 750)
                self.assertEqual(rec.external_outflow, 250)
                self.assertLess(rec_elapsed, 1.5)

                tx_repo = TransactionRepository(db)

                # Paginacion por OFFSET
                offset_ids: list[int] = []
                for page_idx in range(20):
                    rows = tx_repo.list_transactions_page(acc.id, limit=50, offset=page_idx * 50)
                    offset_ids.extend(int(r["id"]) for r in rows)

                # Paginacion por CURSOR (keyset)
                keyset_ids: list[int] = []
                cursor = None
                t_keyset = time.perf_counter()
                while True:
                    rows = tx_repo.list_transactions_page(acc.id, limit=50, cursor=cursor)
                    if not rows:
                        break
                    keyset_ids.extend(int(r["id"]) for r in rows)
                    last = rows[-1]
                    cursor = (str(last["transaction_date"]), int(last["id"]))
                keyset_elapsed = time.perf_counter() - t_keyset

                self.assertEqual(len(offset_ids), 1000)
                self.assertEqual(len(set(keyset_ids)), 1000)
                self.assertEqual(keyset_ids, offset_ids)
                self.assertLess(keyset_elapsed, 1.0)
                self.assertEqual(tx_repo.summarize_totals(acc.id)["USD"]["OUTFLOW"], expected_total)
            finally:
                db.close()


if __name__ == "__main__":
    print("=" * 76)
    print("   FASE 5.5 - RENDIMIENTO SQLITE, WAL, KEYSET Y EXPLAIN QUERY PLAN")
    print("=" * 76)
    unittest.main(verbosity=2)
