"""Prueba 32 (Fase 6.1): Migracion v2, sync_checkpoints y filtrado de candidatos sin N+1."""

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from models.bank import BankLabelMapping, CLEANING_OK, VALIDATION_VALID
from models.email_message import EmailMessage
from models.transaction import (
    BatchRunResult,
    BatchStatus,
    ParseStatus,
    ProcessingSummary,
)
from storage import (
    AccountRepository,
    EmailRepository,
    EmailStorageEntry,
    MigrationRunner,
    OTP_REDACTED_PLACEHOLDER,
    SQLiteDatabase,
    SyncCheckpointRepository,
    SyncRunRepository,
)


def _make_entry(
    email_id: str,
    *,
    internal_date_ms: int,
    parse_status: str = "OK",
) -> EmailStorageEntry:
    dt = datetime.fromtimestamp(internal_date_ms / 1000, tz=timezone.utc)
    em = EmailMessage(
        id=email_id,
        thread_id=f"thr_{email_id}",
        source_label="ETIQUETA TEST",
        label_ids=("Label_Test",),
        sender="notificaciones@ejemplo.test",
        subject="Notificacion de movimiento",
        email_date=dt,
        internal_date_ms=internal_date_ms,
        snippet="Detalle sintetico",
        raw_plain="Detalle sintetico",
        clean_content="Detalle sintetico",
    )
    return EmailStorageEntry(
        email=em,
        validation_status=VALIDATION_VALID,
        notification_type="TRANSFERENCIA_ENVIADA",
        is_transactional=True,
        cleaning_status=CLEANING_OK,
        parse_status=parse_status,
    )


class Subphase61CheckpointsTests(unittest.TestCase):
    """Valida migracion v1 -> v2, checkpoints, sanitizacion y filtro de candidatos."""

    def test_migration_v1_to_v2_preserves_existing_data_and_sync_mode_default(self) -> None:
        real_sql_dir = APP_DIR / "storage" / "sql"
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            mig_dir = tmp_path / "sql"
            mig_dir.mkdir()
            shutil.copy(real_sql_dir / "001_initial_schema.sql", mig_dir / "001_initial_schema.sql")

            db_path = tmp_path / "upgrade.db"
            db_v1 = SQLiteDatabase(db_path, migrations_dir=mig_dir)
            try:
                self.assertEqual(db_v1.initialize(), [1])
                acc = AccountRepository(db_v1).get_or_create_gmail_account("usuario@ejemplo.test")
                mapping = BankLabelMapping("Label_1", "MI BANCO", "bank_demo")
                lmap = AccountRepository(db_v1).upsert_label_mapping(acc.id, mapping)

                batch = BatchRunResult(
                    run_id="run_v1_001",
                    mapping=mapping,
                    source="local_raw",
                    account_email="usuario@ejemplo.test",
                    summary=ProcessingSummary(
                        status=BatchStatus.EMPTY,
                        total_received=0,
                        within_limit=0,
                        unique_processed=0,
                        duplicate_occurrences=0,
                        totals_by_currency_direction={"USD": {"OUTFLOW": Decimal("0")}},
                    ),
                )
                with db_v1.transaction() as conn:
                    conn.execute(
                        """
                        INSERT INTO sync_runs (
                            run_id, account_id, label_mapping_id, source, status,
                            parser_version, started_at_utc, finished_at_utc
                        )
                        VALUES (?, ?, ?, 'local_raw', 'EMPTY', '4.7.5', '2026-12-08T00:00:00Z', '2026-12-08T00:00:00Z');
                        """,
                        (batch.run_id, acc.id, lmap.id),
                    )
                applied_v1 = MigrationRunner(db_v1, mig_dir).get_applied_migrations()
                v1_checksum = applied_v1[1][1]
            finally:
                db_v1.close()

            # Incorporar migracion v2 manteniendo intacta 001
            shutil.copy(real_sql_dir / "002_sync_checkpoints.sql", mig_dir / "002_sync_checkpoints.sql")
            db_v2 = SQLiteDatabase(db_path, migrations_dir=mig_dir)
            try:
                self.assertEqual(db_v2.initialize(), [2])
                self.assertEqual(db_v2.initialize(), [])
                applied_v2 = MigrationRunner(db_v2, mig_dir).get_applied_migrations()
                self.assertEqual(applied_v2[1][1], v1_checksum)
                self.assertIn(2, applied_v2)

                run_row = SyncRunRepository(db_v2).get_run("run_v1_001")
                self.assertIsNotNone(run_row)
                self.assertEqual(run_row["sync_mode"], "manual")
            finally:
                db_v2.close()

    def test_checkpoint_lifecycle_retry_sanitization_and_bootstrap(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db = SQLiteDatabase(Path(tmpdir) / "cp.db")
            db.initialize()
            try:
                acc_repo = AccountRepository(db)
                acc = acc_repo.get_or_create_gmail_account("sync@ejemplo.test")
                mapping = BankLabelMapping("Label_Sync", "SYNC", "pichincha")
                lmap = acc_repo.upsert_label_mapping(acc.id, mapping)

                entries = [
                    _make_entry("m_old", internal_date_ms=1764000000000),
                    _make_entry("m_mid", internal_date_ms=1764500000000),
                    _make_entry("m_new", internal_date_ms=1765000000000),
                ]
                EmailRepository(db).save_batch(
                    entries,
                    account_id=acc.id,
                    label_mapping_id=lmap.id,
                    label_id=mapping.label_id,
                    bank_code=mapping.bank_code,
                    parser_version="6.1",
                    run_id=None,
                )

                cp_repo = SyncCheckpointRepository(db)
                boot = cp_repo.bootstrap_from_stored_emails(acc.id, lmap.id, mapping.label_id)
                self.assertEqual(boot.newest_internal_date_ms, 1765000000000)
                self.assertEqual(boot.backfill_before_epoch_sec, 1764000000 + 86400)
                self.assertFalse(boot.backfill_completed)

                # Avance incremental no debe retroceder newest_internal_date_ms
                inc = cp_repo.mark_incremental_success(
                    acc.id,
                    lmap.id,
                    last_history_id="987654",
                    newest_internal_date_ms=1764100000000,
                    sync_status="OK",
                )
                self.assertEqual(inc.last_history_id, "987654")
                self.assertEqual(inc.newest_internal_date_ms, 1765000000000)
                self.assertEqual(inc.consecutive_failures, 0)

                # Fallo con codigo OTP simulado -> sanitizado antes de persistir
                err_cp = cp_repo.record_failure(
                    acc.id,
                    lmap.id,
                    mode="INCREMENTAL",
                    error_summary="Error procesando codigo OTP 482913 en Gmail",
                    next_retry_at_utc="2099-01-01T00:00:00+00:00",
                )
                self.assertEqual(err_cp.consecutive_failures, 1)
                self.assertNotIn("482913", err_cp.last_error_summary or "")
                self.assertIn(OTP_REDACTED_PLACEHOLDER, err_cp.last_error_summary or "")
                # Con retry futuro, no debe aparecer como listo ahora
                self.assertEqual(
                    cp_repo.list_pending_backfill(acc.id, now_utc="2026-12-08T12:00:00+00:00"),
                    [],
                )

                # Avance y cierre de backfill limpia error y token
                cp_mid = cp_repo.advance_backfill(
                    acc.id,
                    lmap.id,
                    page_token="tok_page_2",
                    before_epoch_sec=1763000000,
                    completed=False,
                )
                self.assertEqual(cp_mid.backfill_page_token, "tok_page_2")
                self.assertEqual(cp_mid.consecutive_failures, 0)
                self.assertIsNone(cp_mid.last_error_summary)

                cp_done = cp_repo.advance_backfill(
                    acc.id,
                    lmap.id,
                    page_token="ignored_when_done",
                    before_epoch_sec=1762000000,
                    completed=True,
                )
                self.assertTrue(cp_done.backfill_completed)
                self.assertIsNone(cp_done.backfill_page_token)
                self.assertEqual(cp_repo.list_pending_backfill(acc.id), [])

                # Verificar plan de indice en sync_checkpoints
                plan = db.get_connection().execute(
                    "EXPLAIN QUERY PLAN SELECT * FROM sync_checkpoints "
                    "WHERE account_id = ? AND backfill_completed = 0 "
                    "AND (next_retry_at_utc IS NULL OR next_retry_at_utc <= ?);",
                    (acc.id, "2026-12-08T12:00:00+00:00"),
                ).fetchall()
                details = [str(r["detail"]) for r in plan]
                self.assertTrue(any("idx_sync_cp_account_retry" in d for d in details), details)
            finally:
                db.close()

    def test_filter_candidate_email_ids_classifies_without_n_plus_1(self) -> None:
        db = SQLiteDatabase(":memory:")
        db.initialize()
        try:
            acc_repo = AccountRepository(db)
            acc = acc_repo.get_or_create_gmail_account("filter@ejemplo.test")
            m_a = acc_repo.upsert_label_mapping(acc.id, BankLabelMapping("L_A", "A", "bank_a"))
            m_b = acc_repo.upsert_label_mapping(acc.id, BankLabelMapping("L_B", "B", "bank_b"))

            email_repo = EmailRepository(db)
            email_repo.save_batch(
                [
                    _make_entry("e_ok", internal_date_ms=1765000001000, parse_status=ParseStatus.OK.value),
                    _make_entry("e_err", internal_date_ms=1765000002000, parse_status=ParseStatus.PARSE_ERROR.value),
                    _make_entry("e_unsup", internal_date_ms=1765000003000, parse_status=ParseStatus.UNSUPPORTED_TYPE.value),
                ],
                account_id=acc.id,
                label_mapping_id=m_a.id,
                label_id="L_A",
                bank_code="bank_a",
                parser_version="5.0",
                run_id=None,
            )
            # Correo existente bajo bank_b para probar conflicto multi-banco
            email_repo.save_batch(
                [_make_entry("e_other_bank", internal_date_ms=1765000004000, parse_status=ParseStatus.OK.value)],
                account_id=acc.id,
                label_mapping_id=m_b.id,
                label_id="L_B",
                bank_code="bank_b",
                parser_version="5.0",
                run_id=None,
            )

            candidates = ["e_new_1", "e_ok", "e_err", "e_unsup", "e_other_bank", "e_new_1", "e_new_2"]

            conn = db.get_connection()
            traced: list[str] = []
            conn.set_trace_callback(traced.append)
            try:
                res_same_ver = email_repo.filter_candidate_email_ids(
                    acc.id,
                    m_a.id,
                    candidates,
                    bank_code="bank_a",
                    parser_version="6.0",
                    reprocess_on_version_change=False,
                )
            finally:
                conn.set_trace_callback(None)

            self.assertLessEqual(len(traced), 3)
            self.assertFalse(any("email_bodies" in q.lower() for q in traced))
            self.assertEqual(res_same_ver.new_ids, ("e_new_1", "e_new_2"))
            self.assertEqual(res_same_ver.reprocess_ids, ("e_err",))
            self.assertEqual(res_same_ver.already_processed_ids, ("e_ok", "e_unsup"))
            self.assertEqual(res_same_ver.conflict_ids, ("e_other_bank",))
            self.assertEqual(res_same_ver.to_fetch_ids, ("e_new_1", "e_new_2", "e_err"))

            res_upgrade = email_repo.filter_candidate_email_ids(
                acc.id,
                m_a.id,
                candidates,
                bank_code="bank_a",
                parser_version="6.0",
                reprocess_on_version_change=True,
            )
            self.assertEqual(res_upgrade.reprocess_ids, ("e_ok", "e_err", "e_unsup"))
            self.assertEqual(res_upgrade.already_processed_ids, ())
        finally:
            db.close()


if __name__ == "__main__":
    print("=" * 76)
    print("   FASE 6.1 - CHECKPOINTS, MIGRACION V2 Y FILTRADO DE CANDIDATOS")
    print("=" * 76)
    unittest.main(verbosity=2)
