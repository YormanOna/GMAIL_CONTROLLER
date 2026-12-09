"""Prueba 34 (Fase 6.3): Motor SyncService (incremental, history 404, backfill y conflictos)."""

from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest

from googleapiclient.errors import HttpError
import httplib2

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from banks import create_default_registry
from config.settings import EXPORTS_DIR
from models.bank import BankLabelMapping
from services.bank_service import BankFlowService
from services.gmail_service import (
    GmailHistoryDelta,
    GmailMessagePage,
    GmailService,
    GmailTransientError,
)
from services.sync_service import SyncInProgressError, SyncPolicy, SyncService
from storage import (
    AccountRepository,
    EmailRepository,
    SQLiteDatabase,
    SyncCheckpointRepository,
    SyncRunRepository,
    TransactionRepository,
)

RAW_50_FILE = EXPORTS_DIR / "raw_50_pichincha_transacciones.json"


def _make_http_error(status: int, reason: str = "error") -> HttpError:
    resp = httplib2.Response({"status": str(status), "reason": reason})
    return HttpError(resp, b"{}")


def _load_sample_templates() -> tuple[dict, dict]:
    data = json.loads(RAW_50_FILE.read_text(encoding="utf-8"))
    msgs = data["messages"]
    transfer_msg = deepcopy(msgs[0])
    otp_msg = deepcopy(next(m for m in msgs if m["id"] == "1a20dff587178069"))
    return transfer_msg, otp_msg


def _clone_raw(template: dict, new_id: str, internal_ms: int, label_id: str) -> dict:
    item = deepcopy(template)
    item["id"] = new_id
    item["threadId"] = f"thr_{new_id}"
    item["internalDate"] = str(internal_ms)
    item["labelIds"] = [label_id]
    return item


class _FakeSyncGmailService(GmailService):
    """Doble controlado de GmailService sin red para probar todos los flujos de SyncService."""

    def __init__(self, label_name: str = "PICHINCHA TRANSACCIONES") -> None:
        super().__init__(max_retries=1, retry_base_seconds=0.0, sleep_fn=lambda _: None)
        self.label_details: dict[str, dict | None] = {
            "Label_Pich": {
                "id": "Label_Pich",
                "name": label_name,
                "type": "user",
                "messages_total": 10,
            }
        }
        self.profile_history_id = "1000"
        self.raw_store: dict[str, dict] = {}
        self.pages_by_key: dict[tuple[str, str | None, str | None], GmailMessagePage] = {}
        self.history_handler = None
        self.raw_calls: list[str] = []
        self.raise_transient_on_label_detail = False

    def get_profile(self) -> dict:
        return {"emailAddress": "sync_user@ejemplo.test", "historyId": self.profile_history_id}

    def get_label_detail_or_none(self, label_id: str) -> dict | None:
        if self.raise_transient_on_label_detail:
            raise GmailTransientError("429 simulado codigo 918273")
        return self.label_details.get(label_id)

    def list_messages_page(
        self,
        label_id: str,
        *,
        max_results: int = 10,
        page_token: str | None = None,
        query: str | None = None,
    ) -> GmailMessagePage:
        key = (label_id, page_token, query)
        val = self.pages_by_key.get(key)
        if isinstance(val, Exception):
            raise val
        return val or GmailMessagePage(messages=(), next_page_token=None, result_size_estimate=0)

    def list_history(
        self,
        start_history_id: str,
        *,
        label_id: str | None = None,
        history_types: tuple[str, ...] = ("messageAdded", "labelAdded"),
        page_token: str | None = None,
        max_results: int = 500,
    ) -> GmailHistoryDelta:
        if self.history_handler is None:
            return GmailHistoryDelta((), self.profile_history_id, history_expired=False, pages_fetched=1)
        return self.history_handler(start_history_id, label_id)

    def get_message_raw(self, message_id: str) -> dict:
        self.raw_calls.append(message_id)
        return deepcopy(self.raw_store[message_id])


class Subphase63SyncServiceTests(unittest.TestCase):
    """Pruebas unitarias e integradas sin red para SyncService."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.transfer_tpl, cls.otp_tpl = _load_sample_templates()

    def test_incremental_history_skips_known_detects_new_and_protects_otp(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db = SQLiteDatabase(Path(tmpdir) / "sync_inc.db")
            db.initialize()
            try:
                fake_gmail = _FakeSyncGmailService()
                m1 = _clone_raw(self.transfer_tpl, "msg_1", 1796682000000, "Label_Pich")
                m2 = _clone_raw(self.transfer_tpl, "msg_2", 1796683000000, "Label_Pich")
                m_otp = _clone_raw(self.otp_tpl, "msg_otp", 1796684000000, "Label_Pich")
                fake_gmail.raw_store = {"msg_1": m1, "msg_2": m2, "msg_otp": m_otp}

                # Primera corrida sin historyId -> fallback acotado encuentra msg_1 y fija historyId=1000
                fake_gmail.pages_by_key[("Label_Pich", None, None)] = GmailMessagePage(
                    messages=({"id": "msg_1"},),
                    next_page_token=None,
                    result_size_estimate=1,
                )

                acc = AccountRepository(db).get_or_create_gmail_account("sync_user@ejemplo.test")
                lmap = AccountRepository(db).upsert_label_mapping(
                    acc.id,
                    BankLabelMapping("Label_Pich", "PICHINCHA TRANSACCIONES", "pichincha"),
                )

                sync = SyncService(db, gmail_service=fake_gmail, parser_version="6.3.0")
                rep1 = sync.sync_account("sync_user@ejemplo.test", mode="incremental")

                self.assertEqual(rep1.total_fetched, 1)
                self.assertEqual(rep1.total_new_transactions, 1)
                self.assertEqual(fake_gmail.raw_calls, ["msg_1"])

                # Segunda corrida via history.list: incluye msg_1 (ya procesado), msg_2 (nuevo) y msg_otp (seguridad)
                fake_gmail.raw_calls.clear()
                fake_gmail.profile_history_id = "1050"
                fake_gmail.history_handler = lambda start, lid: GmailHistoryDelta(
                    added_message_ids=("msg_1", "msg_2", "msg_otp"),
                    latest_history_id="1050",
                    history_expired=False,
                    pages_fetched=1,
                )

                rep2 = sync.sync_account("sync_user@ejemplo.test", mode="incremental")
                self.assertEqual(rep2.total_discovered, 3)
                self.assertEqual(rep2.total_skipped, 1)  # msg_1 omitido SIN descargar RAW
                self.assertEqual(rep2.total_fetched, 2)
                self.assertEqual(rep2.total_new_transactions, 1)
                self.assertEqual(fake_gmail.raw_calls, ["msg_2", "msg_otp"])

                email_repo = EmailRepository(db)
                tx_repo = TransactionRepository(db)
                self.assertEqual(tx_repo.count_transactions(acc.id), 2)
                self.assertIsNone(email_repo.get_email_body(acc.id, "msg_otp"))

                cp = SyncCheckpointRepository(db).get_checkpoint(acc.id, lmap.id)
                self.assertIsNotNone(cp)
                self.assertEqual(cp.last_history_id, "1050")
                self.assertEqual(cp.newest_internal_date_ms, 1796684000000)

                runs = SyncRunRepository(db).list_runs(acc.id)
                self.assertEqual(runs[0]["sync_mode"], "incremental")
            finally:
                db.close()

    def test_expired_history_404_falls_back_to_after_query_and_recovers(self) -> None:
        db = SQLiteDatabase(":memory:")
        db.initialize()
        try:
            fake_gmail = _FakeSyncGmailService()
            m1 = _clone_raw(self.transfer_tpl, "m_old_ok", 1796000000000, "Label_Pich")
            m2 = _clone_raw(self.transfer_tpl, "m_missed", 1796690000000, "Label_Pich")
            fake_gmail.raw_store = {"m_old_ok": m1, "m_missed": m2}

            acc = AccountRepository(db).get_or_create_gmail_account("sync_user@ejemplo.test")
            lmap = AccountRepository(db).upsert_label_mapping(
                acc.id,
                BankLabelMapping("Label_Pich", "PICHINCHA TRANSACCIONES", "pichincha"),
            )

            # Sembrar m_old_ok + checkpoint con historyId expirado
            flow = BankFlowService(registry=create_default_registry(), db=db, parser_version="6.3.0")
            flow.run_full_pipeline(
                [m1],
                BankLabelMapping("Label_Pich", "PICHINCHA TRANSACCIONES", "pichincha"),
                account_email="sync_user@ejemplo.test",
                persist=True,
            )
            cp_repo = SyncCheckpointRepository(db)
            cp_repo.mark_incremental_success(
                acc.id,
                lmap.id,
                label_id="Label_Pich",
                last_history_id="100",
                newest_internal_date_ms=1796000000000,
            )

            expected_after = f"after:{(1796000000000 // 1000) - 86400}"
            fake_gmail.profile_history_id = "2500"
            fake_gmail.history_handler = lambda start, lid: GmailHistoryDelta(
                added_message_ids=(),
                latest_history_id=None,
                history_expired=True,
                pages_fetched=0,
            )
            fake_gmail.pages_by_key[("Label_Pich", None, expected_after)] = GmailMessagePage(
                messages=({"id": "m_missed"}, {"id": "m_old_ok"}),
                next_page_token=None,
                result_size_estimate=2,
            )

            sync = SyncService(db, gmail_service=fake_gmail, parser_version="6.3.0")
            rep = sync.sync_account("sync_user@ejemplo.test", mode="incremental")

            self.assertEqual(rep.total_fetched, 1)
            self.assertEqual(rep.total_new_transactions, 1)
            self.assertEqual(rep.total_skipped, 1)
            self.assertEqual(fake_gmail.raw_calls, ["m_missed"])
            self.assertEqual(TransactionRepository(db).count_transactions(acc.id), 2)

            cp = cp_repo.get_checkpoint(acc.id, lmap.id)
            self.assertEqual(cp.last_history_id, "2500")
        finally:
            db.close()

    def test_backfill_paginated_recovers_from_expired_page_token_and_completes(self) -> None:
        db = SQLiteDatabase(":memory:")
        db.initialize()
        try:
            fake_gmail = _FakeSyncGmailService()
            # 4 mensajes antiguos escalonados en el tiempo
            m_a = _clone_raw(self.transfer_tpl, "bf_4", 1794000000000, "Label_Pich")
            m_b = _clone_raw(self.transfer_tpl, "bf_3", 1793000000000, "Label_Pich")
            m_c = _clone_raw(self.transfer_tpl, "bf_2", 1792000000000, "Label_Pich")
            m_d = _clone_raw(self.transfer_tpl, "bf_1", 1791000000000, "Label_Pich")
            fake_gmail.raw_store = {"bf_4": m_a, "bf_3": m_b, "bf_2": m_c, "bf_1": m_d}

            # Pagina 1 entrega bf_4 y bf_3 con token 'tok_expirable'
            fake_gmail.pages_by_key[("Label_Pich", None, None)] = GmailMessagePage(
                messages=({"id": "bf_4"}, {"id": "bf_3"}),
                next_page_token="tok_expirable",
            )
            # Token 'tok_expirable' falla luego con HTTP 400 (simula expiracion entre sesiones)
            fake_gmail.pages_by_key[("Label_Pich", "tok_expirable", None)] = _make_http_error(400, "Invalid token")
            # Fallback automatico usa query before:(min_ms//1000 + overlap)
            expected_before = f"before:{(1793000000000 // 1000) + 86400}"
            fake_gmail.pages_by_key[("Label_Pich", None, expected_before)] = GmailMessagePage(
                messages=({"id": "bf_3"}, {"id": "bf_2"}, {"id": "bf_1"}),
                next_page_token=None,
            )

            acc = AccountRepository(db).get_or_create_gmail_account("sync_user@ejemplo.test")
            lmap = AccountRepository(db).upsert_label_mapping(
                acc.id,
                BankLabelMapping("Label_Pich", "PICHINCHA TRANSACCIONES", "pichincha"),
            )

            policy = SyncPolicy(backfill_batch_size=2, max_backfill_batches_per_cycle=1, overlap_seconds=86400)
            sync = SyncService(db, gmail_service=fake_gmail, parser_version="6.3.0")

            # Ciclo 1 backfill: procesa bf_4 y bf_3
            r1 = sync.sync_account("sync_user@ejemplo.test", mode="backfill", policy=policy)
            self.assertEqual(r1.total_new_transactions, 2)
            self.assertFalse(r1.label_reports[0].backfill_completed)

            # Ciclo 2 backfill: 'tok_expirable' falla 400 -> cae a before:, omite bf_3 y procesa bf_2, bf_1 -> completado
            fake_gmail.raw_calls.clear()
            r2 = sync.sync_account("sync_user@ejemplo.test", mode="backfill", policy=policy)
            self.assertEqual(r2.total_new_transactions, 2)
            self.assertEqual(r2.total_skipped, 1)  # bf_3 ya existente no se vuelve a descargar
            self.assertEqual(fake_gmail.raw_calls, ["bf_2", "bf_1"])
            self.assertTrue(r2.label_reports[0].backfill_completed)
            self.assertEqual(TransactionRepository(db).count_transactions(acc.id), 4)

            cp = SyncCheckpointRepository(db).get_checkpoint(acc.id, lmap.id)
            self.assertTrue(cp.backfill_completed)
            self.assertIsNone(cp.backfill_page_token)
        finally:
            db.close()

    def test_rename_conflict_deleted_label_transient_cooldown_and_reprocess_version(self) -> None:
        db = SQLiteDatabase(":memory:")
        db.initialize()
        try:
            fake_gmail = _FakeSyncGmailService(label_name="NUEVO NOMBRE PICHINCHA")
            m_conflict = _clone_raw(self.transfer_tpl, "conflict_id", 1796500000000, "Label_Pich")
            m_reproc = _clone_raw(self.transfer_tpl, "reproc_id", 1796600000000, "Label_Pich")
            fake_gmail.raw_store = {"conflict_id": m_conflict, "reproc_id": m_reproc}

            acc = AccountRepository(db).get_or_create_gmail_account("sync_user@ejemplo.test")
            lmap_other = AccountRepository(db).upsert_label_mapping(
                acc.id,
                BankLabelMapping("Label_Other", "OTRO BANCO", "other_bank"),
            )
            lmap_pich = AccountRepository(db).upsert_label_mapping(
                acc.id,
                BankLabelMapping("Label_Pich", "NOMBRE ANTERIOR", "pichincha"),
            )

            # Sembrar conflict_id bajo 'other_bank' y reproc_id bajo version vieja en 'pichincha'
            email_repo = EmailRepository(db)
            from models.bank import CLEANING_OK, VALIDATION_VALID
            from models.email_message import EmailMessage
            from storage import EmailStorageEntry
            from datetime import datetime, timezone

            email_repo.save_batch(
                [
                    EmailStorageEntry(
                        email=EmailMessage(
                            id="conflict_id",
                            email_date=datetime.now(timezone.utc),
                            internal_date_ms=1796500000000,
                        ),
                        validation_status=VALIDATION_VALID,
                        notification_type="TRANSFERENCIA_ENVIADA",
                        is_transactional=True,
                        cleaning_status=CLEANING_OK,
                        parse_status="OK",
                    )
                ],
                account_id=acc.id,
                label_mapping_id=lmap_other.id,
                label_id="Label_Other",
                bank_code="other_bank",
                parser_version="5.0",
                run_id=None,
            )
            flow_old = BankFlowService(registry=create_default_registry(), db=db, parser_version="5.0")
            flow_old.run_full_pipeline(
                [m_reproc],
                BankLabelMapping("Label_Pich", "NOMBRE ANTERIOR", "pichincha"),
                account_email="sync_user@ejemplo.test",
                persist=True,
            )

            # 1) Fallo transitorio activa cooldown y redacta posible codigo en mensaje de error
            fake_gmail.raise_transient_on_label_detail = True
            sync = SyncService(db, gmail_service=fake_gmail, parser_version="6.3.0")
            err_rep = sync.sync_label(acc.id, acc.email_address, lmap_pich, mode="incremental")
            self.assertEqual(err_rep.status, "ERROR")
            self.assertNotIn("918273", err_rep.message or "")

            # Siguiente llamada sin ignore_cooldown omite sin tocar Gmail
            skip_rep = sync.sync_label(acc.id, acc.email_address, lmap_pich, mode="incremental")
            self.assertEqual(skip_rep.mode_executed, "SKIPPED_COOLDOWN")

            # 2) Recuperacion: renombra etiqueta en SQLite, omite conflicto y reprocesa reproc_id por cambio de version
            fake_gmail.raise_transient_on_label_detail = False
            fake_gmail.pages_by_key[("Label_Pich", None, "after:1796513600")] = GmailMessagePage(
                messages=({"id": "conflict_id"}, {"id": "reproc_id"}),
                next_page_token=None,
            )
            policy_upgrade = SyncPolicy(reprocess_on_version_change=True)
            ok_rep = sync.sync_label(
                acc.id,
                acc.email_address,
                lmap_pich,
                mode="incremental",
                policy=policy_upgrade,
                ignore_cooldown=True,
            )
            self.assertEqual(ok_rep.status, "OK")
            self.assertEqual(ok_rep.label_name, "NUEVO NOMBRE PICHINCHA")
            self.assertEqual(ok_rep.skipped_conflicts, 1)
            self.assertEqual(ok_rep.fetched_and_processed, 1)
            self.assertEqual(fake_gmail.raw_calls, ["reproc_id"])

            updated_map = AccountRepository(db).get_label_mapping(acc.id, "Label_Pich")
            self.assertEqual(updated_map.label_name, "NUEVO NOMBRE PICHINCHA")

            # 3) Etiqueta borrada en Gmail (404 -> None) desactiva mapping conservando datos
            fake_gmail.label_details["Label_Pich"] = None
            del_rep = sync.sync_label(acc.id, acc.email_address, updated_map, mode="incremental")
            self.assertEqual(del_rep.mode_executed, "LABEL_DEACTIVATED")
            self.assertFalse(AccountRepository(db).get_label_mapping(acc.id, "Label_Pich").is_active)
            self.assertEqual(TransactionRepository(db).count_transactions(acc.id), 1)
        finally:
            db.close()

    def test_sync_lock_blocks_overlapping_runs_and_polling_loop_runs_exact_cycles(self) -> None:
        db = SQLiteDatabase(":memory:")
        db.initialize()
        try:
            fake_gmail = _FakeSyncGmailService()
            sleeps: list[float] = []
            sync = SyncService(db, gmail_service=fake_gmail, sleep_fn=sleeps.append)
            AccountRepository(db).get_or_create_gmail_account("sync_user@ejemplo.test")

            reports = sync.run_polling_loop(
                "sync_user@ejemplo.test",
                policy=SyncPolicy(poll_interval_seconds=30),
                max_cycles=2,
            )
            self.assertEqual(len(reports), 2)
            self.assertEqual(sleeps, [30])

            # Lock activo impide ejecuciones simultaneas
            sync._sync_lock.acquire()
            try:
                with self.assertRaises(SyncInProgressError):
                    sync.sync_account("sync_user@ejemplo.test")
            finally:
                sync._sync_lock.release()
        finally:
            db.close()


if __name__ == "__main__":
    print("=" * 76)
    print("   FASE 6.3 - MOTOR DE SINCRONIZACION (INCREMENTAL + BACKFILL)")
    print("=" * 76)
    unittest.main(verbosity=2)
