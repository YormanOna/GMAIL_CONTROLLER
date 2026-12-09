"""Prueba 35 (Fase 6.4): Integracion completa de sincronizacion sobre los 50 correos reales y CLI."""

from copy import deepcopy
from decimal import Decimal
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from banks import create_default_registry
from config.settings import EXPORTS_DIR, PARSER_VERSION
from main import _print_sync_cycle_report
from models.bank import BankLabelMapping
from services.bank_service import BankFlowService
from services.gmail_service import GmailHistoryDelta, GmailMessagePage, GmailService
from services.own_account_service import OwnAccountService, REL_EXTERNAL_OUTFLOW, REL_INTERNAL_OWN
from services.sync_service import SyncPolicy, SyncService
from storage import AccountRepository, EmailRepository, SQLiteDatabase, SyncCheckpointRepository, TransactionRepository

RAW_50_FILE = EXPORTS_DIR / "raw_50_pichincha_transacciones.json"
OTP_EMAIL_ID = "1a20dff587178069"


class _RealSampleStubGmailService(GmailService):
    """Simula Gmail sobre los 50 mensajes reales divididos entre historial, ya importados y nuevos."""

    def __init__(self, all_messages: list[dict], *, preloaded_slice: slice) -> None:
        super().__init__(max_retries=1, retry_base_seconds=0.0, sleep_fn=lambda _: None)
        # raw_50 esta ordenado del mas nuevo [0] al mas antiguo [49]
        self.all_messages = all_messages
        self.by_id = {m["id"]: deepcopy(m) for m in all_messages}
        self.raw_calls: list[str] = []
        self.profile_history_id = "9001"
        self.preloaded_slice = preloaded_slice

        # Simula historyId incremental que descubre mensajes mas nuevos y un correo antiguo recien etiquetado
        self.history_added_ids: tuple[str, ...] = ()

    def get_profile(self) -> dict:
        return {"emailAddress": "onayorman98@gmail.com", "historyId": self.profile_history_id}

    def get_label_detail_or_none(self, label_id: str) -> dict | None:
        if label_id == "Label_2843959135197230882":
            return {
                "id": label_id,
                "name": "PICHINCHA TRANSACCIONES",
                "type": "user",
                "messages_total": len(self.all_messages),
            }
        return None

    def list_messages_page(
        self,
        label_id: str,
        *,
        max_results: int = 25,
        page_token: str | None = None,
        query: str | None = None,
    ) -> GmailMessagePage:
        pool = self.all_messages
        if query and query.startswith("before:"):
            cutoff_ms = int(query.split(":", 1)[1]) * 1000
            pool = [m for m in self.all_messages if int(m.get("internalDate", 0)) < cutoff_ms]
        elif query and query.startswith("after:"):
            cutoff_ms = int(query.split(":", 1)[1]) * 1000
            pool = [m for m in self.all_messages if int(m.get("internalDate", 0)) >= cutoff_ms]

        start = int(page_token) if page_token is not None else 0
        end = start + max_results
        chunk = pool[start:end]
        next_tok = str(end) if end < len(pool) else None
        return GmailMessagePage(
            messages=tuple({"id": m["id"], "threadId": m.get("threadId")} for m in chunk),
            next_page_token=next_tok,
            result_size_estimate=len(pool),
        )

    def list_history(
        self,
        start_history_id: str,
        *,
        label_id: str | None = None,
        history_types: tuple[str, ...] = ("messageAdded", "labelAdded"),
        page_token: str | None = None,
        max_results: int = 500,
    ) -> GmailHistoryDelta:
        return GmailHistoryDelta(
            added_message_ids=self.history_added_ids,
            latest_history_id=self.profile_history_id,
            history_expired=False,
            pages_fetched=1,
        )

    def get_message_raw(self, message_id: str) -> dict:
        self.raw_calls.append(message_id)
        return deepcopy(self.by_id[message_id])


class Subphase64EndToEndSyncTests(unittest.TestCase):
    """Valida sincronizacion completa incremental + backfill sobre los 50 correos reales."""

    def test_50_real_emails_split_seed_incremental_and_backfill_converges_to_exact_43_and_531_84(self) -> None:
        self.assertTrue(RAW_50_FILE.exists(), f"Falta archivo RAW: {RAW_50_FILE}")
        raw_doc = json.loads(RAW_50_FILE.read_text(encoding="utf-8"))
        all_50: list[dict] = raw_doc["messages"]
        self.assertEqual(len(all_50), 50)

        # Escenario realista:
        # - Ya estaban en BD los mensajes intermedios [10:35] (25 correos de una sesion previa Fase 5)
        # - Hay 10 correos mas nuevos [0:10] por detectar via incremental
        # - Hay 15 correos mas antiguos [35:50] por detectar via backfill historico
        initial_25 = all_50[10:35]
        newer_10_ids = tuple(m["id"] for m in all_50[:10])

        mapping = BankLabelMapping(
            label_id="Label_2843959135197230882",
            label_name="PICHINCHA TRANSACCIONES",
            bank_code="pichincha",
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            db = SQLiteDatabase(Path(tmpdir) / "e2e_sync.db")
            db.initialize()
            try:
                flow = BankFlowService(registry=create_default_registry(), db=db, parser_version=PARSER_VERSION)
                flow.run_full_pipeline(
                    initial_25,
                    mapping,
                    source="local_raw",
                    account_email="onayorman98@gmail.com",
                    persist=True,
                )

                acc = AccountRepository(db).get_gmail_account_by_email("onayorman98@gmail.com")
                assert acc is not None
                lmap = AccountRepository(db).get_label_mapping(acc.id, mapping.label_id)
                assert lmap is not None

                # Simulamos que la sesion anterior ya tenia un historyId previo; ahora llegaron 10 nuevos
                cp_repo = SyncCheckpointRepository(db)
                cp_repo.bootstrap_from_stored_emails(acc.id, lmap.id, mapping.label_id)
                cp_repo.mark_incremental_success(
                    acc.id,
                    lmap.id,
                    last_history_id="8500",
                    sync_status="OK",
                )

                fake_gmail = _RealSampleStubGmailService(all_50, preloaded_slice=slice(10, 35))
                fake_gmail.history_added_ids = newer_10_ids

                sync = SyncService(db, gmail_service=fake_gmail, parser_version=PARSER_VERSION)
                policy = SyncPolicy(backfill_batch_size=10, incremental_batch_size=10)

                report = sync.sync_account(
                    "onayorman98@gmail.com",
                    mode="auto",
                    policy=policy,
                    drain_backfill=True,
                )

                # Ninguno de los 25 ya guardados debio descargarse como RAW nuevamente
                already_seeded_ids = {m["id"] for m in initial_25}
                self.assertTrue(already_seeded_ids.isdisjoint(set(fake_gmail.raw_calls)))
                self.assertEqual(len(fake_gmail.raw_calls), 25)
                self.assertTrue(report.label_reports[0].backfill_completed)

                # Salida de consola limpia (sin errores ni secretos)
                buf = io.StringIO()
                with redirect_stdout(buf):
                    _print_sync_cycle_report(report, cycle_num=1)
                self.assertIn("Sincronizacion", buf.getvalue())
                self.assertIn("backfill_completo=SI", buf.getvalue())

                email_repo = EmailRepository(db)
                tx_repo = TransactionRepository(db)
                self.assertEqual(tx_repo.count_transactions(acc.id), 43)
                self.assertEqual(tx_repo.summarize_totals(acc.id)["USD"]["OUTFLOW"], Decimal("531.84"))
                self.assertIsNone(email_repo.get_email_body(acc.id, OTP_EMAIL_ID))

                # Segunda corrida idempotente: 0 descargas RAW nuevas
                fake_gmail.raw_calls.clear()
                fake_gmail.history_added_ids = ()
                report2 = sync.sync_account("onayorman98@gmail.com", mode="auto", policy=policy)
                self.assertEqual(fake_gmail.raw_calls, [])
                self.assertEqual(report2.total_fetched, 0)
                self.assertEqual(tx_repo.count_transactions(acc.id), 43)

                # Reconciliacion estricta completa despues de sincronizacion automatica
                own = OwnAccountService(db)
                acc_1100 = own.register_account(
                    bank_code="pichincha",
                    account_type="CHECKING",
                    account_number_masked="******1100",
                )
                own.register_account(
                    bank_code="pichincha",
                    account_type="SAVINGS",
                    account_number_masked="******1101",
                )
                own.register_card(
                    bank_code="pichincha",
                    card_type="DEBIT_CARD",
                    card_number_masked="************8197",
                    linked_own_account_id=acc_1100.id,
                )
                own.set_own_accounts_complete("pichincha", True)
                rec = own.reconcile_account_transactions(acc.id, bank_code="pichincha")
                self.assertEqual(rec.internal_own, 36)
                self.assertEqual(rec.external_outflow, 7)

                rel_totals = own.summarize_by_relationship(acc.id)
                self.assertEqual(rel_totals[REL_INTERNAL_OWN]["USD"]["OUTFLOW"], Decimal("450.70"))
                self.assertEqual(rel_totals[REL_EXTERNAL_OUTFLOW]["USD"]["OUTFLOW"], Decimal("81.14"))
            finally:
                db.close()


if __name__ == "__main__":
    print("=" * 76)
    print("   FASE 6.4 - INTEGRACION COMPLETA SYNC AUTOMATICA (50 REALES)")
    print("=" * 76)
    unittest.main(verbosity=2)
