"""Prueba 30 (Fase 5.4): Importacion real de 50 correos e integracion SQLite."""

from decimal import Decimal
import json
from pathlib import Path
import re
import sys
import tempfile
import unittest

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from config.settings import EXPORTS_DIR
from services.import_service import ImportService
from services.own_account_service import (
    OwnAccountService,
    REL_EXTERNAL_OUTFLOW,
    REL_INTERNAL_OWN,
    REL_UNKNOWN,
)
from storage import EmailRepository, SQLiteDatabase, TransactionRepository
from storage.sanitizer import SECURITY_SNIPPET_PLACEHOLDER

RAW_50_FILE = EXPORTS_DIR / "raw_50_pichincha_transacciones.json"
CANONICAL_46_JSON = EXPORTS_DIR / "transactions_pichincha_pichincha_transacciones_97230882_20261208_164332_751.json"
OTP_EMAIL_ID = "1a20dff587178069"


class Subphase54RealImportTests(unittest.TestCase):
    """Valida importacion de los 50 correos reales, idempotencia, privacidad y conciliacion."""

    def test_import_50_raw_emails_persists_matches_canonical_json_and_protects_privacy(self) -> None:
        self.assertTrue(RAW_50_FILE.exists(), f"Falta archivo RAW: {RAW_50_FILE}")
        self.assertTrue(CANONICAL_46_JSON.exists(), f"Falta JSON canonico: {CANONICAL_46_JSON}")

        canonical_payload = json.loads(CANONICAL_46_JSON.read_text(encoding="utf-8"))
        canonical_by_id = {tx["email_id"]: tx for tx in canonical_payload["transactions"]}
        self.assertEqual(len(canonical_by_id), 43)

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "fintrack_50.db"
            db = SQLiteDatabase(db_path)
            db.initialize()
            try:
                importer = ImportService(db)
                report1 = importer.import_from_raw_file(RAW_50_FILE, bank_code="pichincha")

                self.assertEqual(report1.batch_result.summary.total_received, 50)
                self.assertEqual(report1.batch_result.summary.valid_transactions, 43)
                self.assertEqual(report1.batch_result.summary.skipped_non_transactional, 7)
                self.assertEqual(report1.emails_inserted, 50)
                self.assertEqual(report1.emails_existing, 0)
                self.assertEqual(report1.transactions_inserted, 43)
                self.assertEqual(report1.transactions_skipped_existing, 0)

                email_repo = EmailRepository(db)
                tx_repo = TransactionRepository(db)

                self.assertEqual(tx_repo.count_transactions(report1.account_id), 43)
                status_counts = email_repo.count_status_by_label(
                    report1.account_id,
                    "Label_2843959135197230882",
                )
                self.assertEqual(status_counts.get("OK"), 43)
                self.assertEqual(status_counts.get("SKIPPED_NON_TRANSACTIONAL"), 7)

                # Privacidad OTP: nunca guardar cuerpo ni snippet original de OTP
                self.assertIsNone(email_repo.get_email_body(report1.account_id, OTP_EMAIL_ID))
                otp_meta = email_repo.get_email_metadata(report1.account_id, OTP_EMAIL_ID)
                self.assertIsNotNone(otp_meta)
                self.assertIn(SECURITY_SNIPPET_PLACEHOLDER, otp_meta["snippet"])

                # Exactitud Decimal y comparacion campo a campo con JSON canonico Fase 4.6
                totals = tx_repo.summarize_totals(report1.account_id)
                self.assertEqual(totals["USD"]["OUTFLOW"], Decimal("531.84"))

                rows = tx_repo.list_transactions_page(report1.account_id, limit=100, offset=0)
                self.assertEqual(len(rows), 43)
                for row in rows:
                    domain_dict = tx_repo.row_to_domain(row).to_dict()
                    expected = canonical_by_id[domain_dict["email_id"]]
                    self.assertEqual(domain_dict, expected)
                    self.assertEqual(row["account_relationship"], REL_UNKNOWN)

                # Verificar que no se persisten PAN completos ni cedulas sin enmascarar
                conn = db.get_connection()
                body_count = conn.execute("SELECT COUNT(*) FROM email_bodies;").fetchone()[0]
                self.assertEqual(body_count, 49)
                all_bodies = conn.execute(
                    "SELECT COALESCE(sanitized_plain, '') || ' ' || COALESCE(sanitized_html, '') || ' ' || COALESCE(sanitized_clean_content, '') FROM email_bodies;"
                ).fetchall()
                for (text_blob,) in all_bodies:
                    self.assertIsNone(re.search(r"(?<![\d*X])[2-6]\d{12,18}(?![\d*X])", text_blob))

                # Re-importacion idempotente
                report2 = importer.import_from_raw_file(RAW_50_FILE, bank_code="pichincha")
                self.assertEqual(report2.emails_inserted, 0)
                self.assertEqual(report2.emails_existing, 50)
                self.assertEqual(report2.transactions_inserted, 0)
                self.assertEqual(report2.transactions_updated, 0)
                self.assertEqual(report2.transactions_skipped_existing, 43)
                self.assertEqual(tx_repo.count_transactions(report1.account_id), 43)
                self.assertEqual(
                    tx_repo.summarize_totals(report1.account_id)["USD"]["OUTFLOW"],
                    Decimal("531.84"),
                )
            finally:
                db.close()

    def test_strict_own_account_reconciliation_on_real_43_transactions(self) -> None:
        self.assertTrue(RAW_50_FILE.exists(), f"Falta archivo RAW: {RAW_50_FILE}")
        db = SQLiteDatabase(":memory:")
        db.initialize()
        try:
            importer = ImportService(db)
            own_service = OwnAccountService(db)
            tx_repo = TransactionRepository(db)

            report = importer.import_from_raw_file(RAW_50_FILE, bank_code="pichincha")
            self.assertEqual(report.unknown_count, 43)

            acc_1100 = own_service.register_account(
                bank_code="pichincha",
                account_type="CHECKING",
                account_number_masked="******1100",
                alias="Corriente Principal",
            )
            own_service.register_account(
                bank_code="pichincha",
                account_type="SAVINGS",
                account_number_masked="******1101",
                alias="Ahorros Propia",
            )
            own_service.register_card(
                bank_code="pichincha",
                card_type="DEBIT_CARD",
                card_number_masked="************8197",
                alias="Debito Principal",
                linked_own_account_id=acc_1100.id,
            )
            rec_partial = own_service.reconcile_account_transactions(report.account_id, bank_code="pichincha")
            self.assertEqual(rec_partial.total_evaluated, 43)
            self.assertEqual(rec_partial.internal_own, 36)
            self.assertEqual(rec_partial.external_outflow, 5)
            self.assertEqual(rec_partial.external_inflow, 0)
            self.assertEqual(rec_partial.unknown, 2)
            self.assertEqual(rec_partial.ambiguous_matches, 0)

            own_service.set_own_accounts_complete("pichincha", True)

            rec = own_service.reconcile_account_transactions(report.account_id, bank_code="pichincha")
            self.assertEqual(rec.total_evaluated, 43)
            self.assertEqual(rec.internal_own, 36)
            self.assertEqual(rec.external_outflow, 7)
            self.assertEqual(rec.external_inflow, 0)
            self.assertEqual(rec.unknown, 0)
            self.assertEqual(rec.ambiguous_matches, 0)

            rel_summary = own_service.summarize_by_relationship(report.account_id)
            self.assertEqual(rel_summary[REL_INTERNAL_OWN]["USD"]["OUTFLOW"], Decimal("450.70"))
            self.assertEqual(rel_summary[REL_EXTERNAL_OUTFLOW]["USD"]["OUTFLOW"], Decimal("81.14"))

            real_outflows = tx_repo.summarize_totals(report.account_id, exclude_internal=True)
            self.assertEqual(real_outflows["USD"]["OUTFLOW"], Decimal("81.14"))
        finally:
            db.close()

    def test_import_from_canonical_transactions_json_is_idempotent(self) -> None:
        self.assertTrue(CANONICAL_46_JSON.exists(), f"Falta JSON canonico: {CANONICAL_46_JSON}")
        db = SQLiteDatabase(":memory:")
        db.initialize()
        try:
            importer = ImportService(db)
            tx_repo = TransactionRepository(db)

            rep1 = importer.import_from_transactions_json(
                CANONICAL_46_JSON,
                account_email="onayorman98@gmail.com",
            )
            self.assertEqual(rep1.emails_inserted, 50)
            self.assertEqual(rep1.transactions_inserted, 43)
            self.assertEqual(tx_repo.count_transactions(rep1.account_id), 43)
            self.assertEqual(tx_repo.summarize_totals(rep1.account_id)["USD"]["OUTFLOW"], Decimal("531.84"))

            body_rows = db.get_connection().execute("SELECT COUNT(*) FROM email_bodies;").fetchone()[0]
            self.assertEqual(body_rows, 0)

            rep2 = importer.import_from_transactions_json(
                CANONICAL_46_JSON,
                account_email="onayorman98@gmail.com",
            )
            self.assertEqual(rep2.emails_inserted, 0)
            self.assertEqual(rep2.emails_existing, 50)
            self.assertEqual(rep2.transactions_inserted, 0)
            self.assertEqual(rep2.transactions_skipped_existing, 43)
            self.assertEqual(tx_repo.count_transactions(rep1.account_id), 43)
        finally:
            db.close()


if __name__ == "__main__":
    print("=" * 76)
    print("   FASE 5.4 - IMPORTACION REAL DE 50 CORREOS E INTEGRACION SQLITE")
    print("=" * 76)
    unittest.main(verbosity=2)
