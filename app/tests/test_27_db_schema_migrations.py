"""Prueba 27 (Fase 5.1): Esquema SQLite, WAL, migraciones con checksum y sanitizacion de privacidad."""

from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from models.email_message import EmailMessage
from storage import (
    ID_REDACTED_PLACEHOLDER,
    MigrationError,
    OTP_REDACTED_PLACEHOLDER,
    SECURITY_SNIPPET_PLACEHOLDER,
    SQLiteDatabase,
    TextSanitizer,
)


class Subphase51DatabaseAndSanitizerTests(unittest.TestCase):
    def test_memory_initialization_schema_tables_and_indexes(self) -> None:
        db = SQLiteDatabase(":memory:")
        try:
            applied = db.initialize()
            self.assertEqual(applied, [1, 2, 3, 4])
            self.assertEqual(db.get_pragma("foreign_keys"), 1)
            # Re-ejecucion idempotente
            self.assertEqual(db.initialize(), [])

            conn = db.get_connection()
            # Reutiliza exactamente la misma conexion en el mismo hilo
            self.assertIs(conn, db.get_connection())

            tables = {
                r["name"]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%';"
                ).fetchall()
            }
            expected_tables = {
                "schema_migrations",
                "gmail_accounts",
                "bank_profiles",
                "label_bank_mappings",
                "own_accounts",
                "own_cards",
                "sync_runs",
                "emails",
                "email_bodies",
                "email_label_mappings",
                "bank_transactions",
                "sync_checkpoints",
                "sync_jobs",
            }
            self.assertEqual(tables, expected_tables)

            indexes = {
                r["name"]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='index' AND name NOT LIKE 'sqlite_%';"
                ).fetchall()
            }
            self.assertIn("idx_elm_account_label_status", indexes)
            self.assertIn("idx_tx_account_date_id", indexes)
            self.assertIn("idx_emails_account_date", indexes)
            self.assertIn("idx_sync_cp_account_retry", indexes)
            self.assertIn("idx_sync_jobs_label_status", indexes)
            self.assertIn("uq_sync_jobs_active_label", indexes)
        finally:
            db.close()

    def test_disk_database_uses_wal_and_persists_across_reopen(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_file = Path(tmp) / "fintrack_test.db"
            db = SQLiteDatabase(db_file)
            try:
                applied = db.initialize()
                self.assertEqual(applied, [1, 2, 3, 4])
                self.assertEqual(str(db.get_pragma("journal_mode")).lower(), "wal")
                self.assertEqual(db.get_pragma("foreign_keys"), 1)

                with db.transaction() as conn:
                    conn.execute(
                        "INSERT INTO gmail_accounts (email_address, created_at_utc, updated_at_utc) "
                        "VALUES (?, '2026-12-08T00:00:00Z', '2026-12-08T00:00:00Z');",
                        ("prueba@ejemplo.test",),
                    )
            finally:
                db.close()

            # Reabrir desde disco y confirmar persistencia e idempotencia
            db2 = SQLiteDatabase(db_file)
            try:
                self.assertEqual(db2.initialize(), [])
                row = db2.get_connection().execute(
                    "SELECT email_address FROM gmail_accounts;"
                ).fetchone()
                self.assertIsNotNone(row)
                self.assertEqual(row["email_address"], "prueba@ejemplo.test")
            finally:
                db2.close()

    def test_migration_checksum_mismatch_raises_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mig_dir = tmp_path / "sql"
            mig_dir.mkdir()
            mig_file = mig_dir / "001_init.sql"
            mig_file.write_text("CREATE TABLE demo (id INTEGER PRIMARY KEY);", encoding="utf-8")

            db = SQLiteDatabase(tmp_path / "demo.db", migrations_dir=mig_dir)
            try:
                self.assertEqual(db.initialize(), [1])
                # Alterar migracion ya aplicada -> debe fallar por checksum
                mig_file.write_text(
                    "CREATE TABLE demo (id INTEGER PRIMARY KEY, extra TEXT);",
                    encoding="utf-8",
                )
                with self.assertRaises(MigrationError):
                    db.initialize()
            finally:
                db.close()

    def test_transaction_rollback_and_foreign_key_enforcement(self) -> None:
        db = SQLiteDatabase(":memory:")
        try:
            db.initialize()
            # Violacion de FK: insertar mapping sin cuenta Gmail existente
            with self.assertRaises(sqlite3.IntegrityError):
                with db.transaction() as conn:
                    conn.execute(
                        "INSERT INTO label_bank_mappings "
                        "(account_id, label_id, label_name, bank_code, created_at_utc, updated_at_utc) "
                        "VALUES (999, 'Label_1', 'TEST', 'pichincha', '2026-12-08T00:00:00Z', '2026-12-08T00:00:00Z');"
                    )

            # Rollback completo cuando falla el segundo paso de una transaccion
            with self.assertRaises(RuntimeError):
                with db.transaction() as conn:
                    conn.execute(
                        "INSERT INTO gmail_accounts (email_address, created_at_utc, updated_at_utc) "
                        "VALUES ('rollback@ejemplo.test', '2026-12-08T00:00:00Z', '2026-12-08T00:00:00Z');"
                    )
                    raise RuntimeError("Fallo simulado")

            count = db.get_connection().execute(
                "SELECT COUNT(*) FROM gmail_accounts WHERE email_address='rollback@ejemplo.test';"
            ).fetchone()[0]
            self.assertEqual(count, 0)
        finally:
            db.close()

    def test_sanitizer_protects_otp_pan_and_personal_ids_without_breaking_references(self) -> None:
        sanitizer = TextSanitizer()

        # 1) Correo de seguridad OTP: no persiste cuerpos y redacta OTP en subject/snippet
        secret_otp = "847291"
        otp_email = EmailMessage(
            id="otp_1",
            subject=f"Código de seguridad {secret_otp}",
            snippet=f"El código de seguridad para realizar tu transacción es: {secret_otp}",
            raw_html=f"<p>El código de seguridad para realizar tu transacción es: {secret_otp}</p>",
            original_content=f"El código de seguridad para realizar tu transacción es: {secret_otp}",
            clean_content=f"El código de seguridad para realizar tu transacción es: {secret_otp}",
        )
        stored_otp = sanitizer.sanitize_email_for_storage(otp_email, is_security=True)
        self.assertIsNone(stored_otp["bodies"])
        self.assertEqual(stored_otp["snippet"], SECURITY_SNIPPET_PLACEHOLDER)
        self.assertNotIn(secret_otp, stored_otp["subject"])
        self.assertIn(OTP_REDACTED_PLACEHOLDER, stored_otp["subject"])
        # Objeto original en memoria permanece inmutable
        self.assertIn(secret_otp, otp_email.raw_html)

        # 2) Correo normal con PAN completo y cedula en HTML + texto
        full_pan = "4532 1234 5678 8197"
        fake_id = "1716300718"
        normal_email = EmailMessage(
            id="tx_1",
            subject=f"Consumo tarjeta {full_pan}",
            snippet=f"Tu cédula termina en: ******* 5241 | Tarjeta {full_pan}",
            raw_html=(
                f"<div>Tu <span>cédula</span> termina en: ******* <strong>5241</strong></div>"
                f"<table><tr><td>Identificación beneficiario:</td><td>{fake_id}</td></tr>"
                f"<tr><td>Tarjeta:</td><td>4532123456788197</td></tr></table>"
            ),
            clean_content=(
                f"Tu cédula termina en: ******* 5241\n"
                f"Identificación beneficiario: {fake_id}\n"
                f"Tarjeta: {full_pan}"
            ),
        )
        stored_normal = sanitizer.sanitize_email_for_storage(normal_email, is_security=False)
        self.assertNotIn("4532 1234 5678", stored_normal["subject"])
        self.assertIn("************8197", stored_normal["subject"])
        self.assertNotIn("5241", stored_normal["snippet"])
        self.assertIn(ID_REDACTED_PLACEHOLDER, stored_normal["snippet"])

        bodies = stored_normal["bodies"]
        assert bodies is not None
        self.assertNotIn(fake_id, bodies["sanitized_html"])
        self.assertNotIn("4532123456788197", bodies["sanitized_html"])
        self.assertNotIn("5241", bodies["sanitized_html"])
        self.assertIn("************8197", bodies["sanitized_html"])
        self.assertNotIn(fake_id, bodies["sanitized_clean_content"])

        # 3) Campos de transaccion: redacta PAN/cedula/OTP pero conserva referencias legitimas
        tx_fields = sanitizer.sanitize_transaction_fields({
            "reference": "189396899",
            "service_reference": "0998850132",
            "description": f"Pago con tarjeta 4532123456788197 y cédula {fake_id}",
            "beneficiary": f"Cliente Prueba CI {fake_id}",
        })
        self.assertEqual(tx_fields["reference"], "189396899")
        self.assertEqual(tx_fields["service_reference"], "0998850132")
        self.assertNotIn("453212345678", tx_fields["description"])
        self.assertIn("************8197", tx_fields["description"])
        self.assertNotIn(fake_id, tx_fields["description"])
        self.assertNotIn(fake_id, tx_fields["beneficiary"])


if __name__ == "__main__":
    print("=" * 74)
    print("   FASE 5.1 - PRUEBAS DE ESQUEMA SQLITE, WAL, MIGRACIONES Y PRIVACIDAD")
    print("=" * 74)
    unittest.main(verbosity=2)
