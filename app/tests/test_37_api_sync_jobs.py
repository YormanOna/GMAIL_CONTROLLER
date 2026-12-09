"""Prueba 37 (Fase 7.2): SyncJobManager, lock atomico, cancelacion, check-new y cooldowns."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

from fastapi.testclient import TestClient

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from api.app import create_app
from api.config import APISettings
from banks import BankModule, create_default_registry
from config.settings import EXPORTS_DIR, PARSER_VERSION
from models.bank import BankConfig, BankLabelMapping
from services.gmail_service import (
    GmailAuthExpiredError,
    GmailHistoryDelta,
    GmailMessagePage,
    GmailRateLimitError,
    GmailService,
)
from storage import AccountRepository, SQLiteDatabase, SyncCheckpointRepository, SyncJobRepository, TransactionRepository

RAW_50_FILE = EXPORTS_DIR / "raw_50_pichincha_transacciones.json"
TOKEN = "test-local-token-fase-72-1234567890"


def _load_template_msg() -> dict:
    return deepcopy(json.loads(RAW_50_FILE.read_text(encoding="utf-8"))["messages"][0])


def _clone_raw(tpl: dict, msg_id: str, internal_ms: int, label_id: str = "Label_Sync") -> dict:
    item = deepcopy(tpl)
    item["id"] = msg_id
    item["threadId"] = f"thr_{msg_id}"
    item["internalDate"] = str(internal_ms)
    item["labelIds"] = [label_id]
    return item


class _ControlledGmailClient(GmailService):
    """Doble de Gmail thread-safe (factory crea uno por worker) con eventos de control."""

    def __init__(self, shared_state: dict) -> None:
        super().__init__(max_retries=0, retry_base_seconds=0.0, sleep_fn=lambda _: None)
        self.state = shared_state

    def inspect_auth_status(self, *, initialize_client: bool = False) -> dict:
        return {
            "has_credentials_file": True,
            "has_saved_token": True,
            "connected": True,
            "needs_reauth": False,
            "auth_source": "token_guardado",
            "detail": "OK",
        }

    def connect_from_saved_token(self) -> dict:
        if self.state.get("auth_expired"):
            raise GmailAuthExpiredError("Token revocado o expirado.")
        return self.inspect_auth_status(initialize_client=True)

    def get_profile(self) -> dict:
        return {"emailAddress": "sync72@ejemplo.test", "historyId": self.state.get("history_id", "2000")}

    def get_label_detail_or_none(self, label_id: str) -> dict | None:
        if self.state.get("unexpected_error"):
            raise RuntimeError(self.state["unexpected_error"])
        if self.state.get("rate_limit_on_detail"):
            raise GmailRateLimitError("HTTP 429 simulado en Gmail")
        ev = self.state.get("enter_detail_event")
        if ev is not None:
            ev.set()
        block_ev = self.state.get("release_detail_event")
        if block_ev is not None:
            block_ev.wait(timeout=3.0)
        return {"id": label_id, "name": "PICHINCHA SYNC", "type": "user", "messages_total": 10}

    def list_messages_page(
        self,
        label_id: str,
        *,
        max_results: int = 50,
        page_token: str | None = None,
        query: str | None = None,
    ) -> GmailMessagePage:
        self.state.setdefault("list_calls", []).append((page_token, query))
        pages = self.state.get("pages", {})
        return pages.get((page_token, query), GmailMessagePage(messages=(), next_page_token=None))

    def list_history(
        self,
        start_history_id: str,
        *,
        label_id: str | None = None,
        history_types: tuple[str, ...] = ("messageAdded", "labelAdded"),
        page_token: str | None = None,
        max_results: int = 500,
    ) -> GmailHistoryDelta:
        return self.state.get(
            "history_delta",
            GmailHistoryDelta((), self.state.get("history_id", "2000"), False, 1),
        )

    def get_message_raw(self, message_id: str) -> dict:
        if message_id in self.state.get("fail_raw_ids", set()):
            raise GmailRateLimitError("429 descargando RAW a mitad")
        self.state.setdefault("raw_calls", []).append(message_id)
        return deepcopy(self.state["raw_store"][message_id])


def _wait_job_done(client: TestClient, job_id: str, timeout: float = 4.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        res = client.get(f"/api/sync/jobs/{job_id}").json()
        if res["status"] in {"COMPLETED", "CANCELLED", "FAILED"}:
            return res
        time.sleep(0.02)
    raise AssertionError(f"Timeout esperando finalizacion de {job_id}")


class Subphase72SyncJobsTests(unittest.TestCase):
    """Pruebas rigurosas de concurrencia, locks SQLite, cancelacion, errores y retencion."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tpl = _load_template_msg()

    def _build_app(self, db_path: Path, shared_state: dict):
        settings = APISettings(
            local_token=TOKEN,
            allowed_hosts=("localhost", "127.0.0.1", "testserver"),
        )
        return create_app(
            db_path=db_path,
            registry=create_default_registry(),
            settings=settings,
            gmail_factory=lambda: _ControlledGmailClient(shared_state),
        )

    def test_concurrent_posts_same_label_only_one_202_and_one_409_plus_check_new_excludes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "race.db"
            release_ev = threading.Event()
            enter_ev = threading.Event()
            m1 = _clone_raw(self.tpl, "race_1", 1796600000000)
            state = {
                "enter_detail_event": enter_ev,
                "release_detail_event": release_ev,
                "pages": {(None, None): GmailMessagePage(({"id": "race_1"},), None)},
                "raw_store": {"race_1": m1},
            }
            app = self._build_app(db_path, state)
            headers = {"X-Local-Token": TOKEN}

            with TestClient(app) as client:
                # Sembrar cuenta en SQLite primero
                client.get("/api/auth/status")

                barrier = threading.Barrier(2)

                def _post_job():
                    barrier.wait(timeout=2.0)
                    return client.post(
                        "/api/sync/jobs",
                        headers=headers,
                        json={"label_id": "Label_Sync", "label_name": "SYNC", "bank_code": "pichincha"},
                    )

                with ThreadPoolExecutor(max_workers=2) as pool:
                    f1 = pool.submit(_post_job)
                    f2 = pool.submit(_post_job)
                    r1, r2 = f1.result(), f2.result()

                codes = sorted([r1.status_code, r2.status_code])
                self.assertEqual(codes, [202, 409])
                loser = r1 if r1.status_code == 409 else r2
                winner = r1 if r1.status_code == 202 else r2
                self.assertEqual(loser.json()["error"]["code"], "JOB_ALREADY_RUNNING")
                job_id = winner.json()["job_id"]
                self.assertEqual(winner.json()["batch_size"], 50)

                # Mientras el worker esta RUNNING dentro de la etiqueta, check-new la omite por el mismo lock
                self.assertTrue(enter_ev.wait(timeout=2.0))
                chk = client.post("/api/sync/check-new", headers=headers).json()
                self.assertEqual(len(chk["skipped_labels"]), 1)
                self.assertEqual(chk["skipped_labels"][0]["reason"], "JOB_ALREADY_RUNNING")

                release_ev.set()
                done = _wait_job_done(client, job_id)
                self.assertEqual(done["status"], "COMPLETED")
                self.assertEqual(done["new_transactions"], 1)

    def test_backfill_uses_page_token_across_jobs_and_cancel_between_batches(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "backfill_cancel.db"
            m1 = _clone_raw(self.tpl, "bf_1", 1796600000000)
            m2 = _clone_raw(self.tpl, "bf_2", 1796500000000)
            m3 = _clone_raw(self.tpl, "bf_3", 1796400000000)

            enter_ev = threading.Event()
            release_ev = threading.Event()
            state = {
                "pages": {
                    (None, None): GmailMessagePage(({"id": "bf_1"},), "tok_page_2"),
                    ("tok_page_2", None): GmailMessagePage(({"id": "bf_2"},), "tok_page_3"),
                    ("tok_page_3", None): GmailMessagePage(({"id": "bf_3"},), None),
                },
                "raw_store": {"bf_1": m1, "bf_2": m2, "bf_3": m3},
            }
            app = self._build_app(db_path, state)
            headers = {"X-Local-Token": TOKEN}

            with TestClient(app) as client:
                # Validacion de max_batches 1..10
                bad_mb = client.post(
                    "/api/sync/jobs",
                    headers=headers,
                    json={"label_id": "Label_Sync", "bank_code": "pichincha", "max_batches": 11},
                )
                self.assertEqual(bad_mb.status_code, 422)

                # Job 1 backfill: 1 bloque -> pagina 1 (bf_1), guarda tok_page_2
                j1 = client.post(
                    "/api/sync/jobs",
                    headers=headers,
                    json={"label_id": "Label_Sync", "bank_code": "pichincha", "mode": "backfill"},
                ).json()
                d1 = _wait_job_done(client, j1["job_id"])
                self.assertEqual(d1["status"], "COMPLETED")
                self.assertFalse(d1["backfill_completed"])
                self.assertEqual(d1["new_transactions"], 1)

                # Job 2 con max_batches=2 + cancelacion durante bloque 1 -> debe terminar CANCELLED sin ejecutar bloque 2
                state["enter_detail_event"] = enter_ev
                state["release_detail_event"] = release_ev
                j2 = client.post(
                    "/api/sync/jobs",
                    headers=headers,
                    json={
                        "label_id": "Label_Sync",
                        "bank_code": "pichincha",
                        "mode": "backfill",
                        "max_batches": 2,
                    },
                ).json()
                self.assertTrue(enter_ev.wait(timeout=2.0))
                can = client.post(f"/api/sync/jobs/{j2['job_id']}/cancel", headers=headers).json()
                self.assertTrue(can["cancel_requested"])
                release_ev.set()

                d2 = _wait_job_done(client, j2["job_id"])
                self.assertEqual(d2["status"], "CANCELLED")
                self.assertEqual(d2["batch_number"], 1)
                self.assertEqual(d2["new_transactions"], 1)

                # Verificar que el segundo job uso tok_page_2 sin repetir (None, None)
                self.assertEqual(state["list_calls"], [(None, None), ("tok_page_2", None)])

    def test_worker_unexpected_exception_cooldown_retry_after_token_expired_and_check_new_history_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "errors.db"
            m1 = _clone_raw(self.tpl, "ok_1", 1796600000000)
            m2 = _clone_raw(self.tpl, "fail_2", 1796700000000)
            state = {
                "unexpected_error": "Fallo inesperado codigo OTP 654321",
                "pages": {(None, None): GmailMessagePage(({"id": "ok_1"},), None)},
                "raw_store": {"ok_1": m1, "fail_2": m2},
            }
            app = self._build_app(db_path, state)
            headers = {"X-Local-Token": TOKEN}

            with TestClient(app) as client:
                # 1) Excepcion inesperada en worker deja FAILED (nunca RUNNING) y sanitizada, y libera lock
                j_err = client.post(
                    "/api/sync/jobs",
                    headers=headers,
                    json={"label_id": "Label_Sync", "bank_code": "pichincha"},
                ).json()
                d_err = _wait_job_done(client, j_err["job_id"])
                self.assertEqual(d_err["status"], "FAILED")
                self.assertNotIn("654321", d_err["error_message"] or "")

                # 2) Cooldown activo devuelve 503/429 con header Retry-After y details.retry_after
                blocked = client.post(
                    "/api/sync/jobs",
                    headers=headers,
                    json={"label_id": "Label_Sync", "bank_code": "pichincha"},
                )
                self.assertIn(blocked.status_code, {429, 503})
                self.assertIn("retry-after", {k.lower() for k in blocked.headers.keys()})
                self.assertGreater(blocked.json()["error"]["details"]["retry_after"], 0)

                # Limpiar cooldown para probar fallo a mitad en check-new y TOKEN_EXPIRED
                db_check = SQLiteDatabase(db_path)
                acc = AccountRepository(db_check).get_gmail_account_by_email("sync72@ejemplo.test")
                lmap = AccountRepository(db_check).get_label_mapping(acc.id, "Label_Sync")
                SyncCheckpointRepository(db_check).mark_incremental_success(
                    acc.id,
                    lmap.id,
                    label_id="Label_Sync",
                    last_history_id="1000",
                    newest_internal_date_ms=1796600000000,
                )
                db_check.close()

                # 3) Fallo a mitad en check-new (fail_2 da 429) NO avanza last_history_id
                state["unexpected_error"] = None
                state["history_id"] = "3000"
                state["history_delta"] = GmailHistoryDelta(("ok_1", "fail_2"), "3000", False, 1)
                state["fail_raw_ids"] = {"fail_2"}
                chk_fail = client.post("/api/sync/check-new", headers=headers).json()
                self.assertEqual(chk_fail["label_reports"][0]["error_code"], "GMAIL_RATE_LIMITED")

                db_check2 = SQLiteDatabase(db_path)
                cp_after = SyncCheckpointRepository(db_check2).get_checkpoint(acc.id, lmap.id)
                self.assertEqual(cp_after.last_history_id, "1000")
                db_check2.close()

                # 4) TOKEN_EXPIRED en worker deja job en FAILED con error_code=TOKEN_EXPIRED
                db_clear = SQLiteDatabase(db_path)
                SyncCheckpointRepository(db_clear).mark_incremental_success(
                    acc.id,
                    lmap.id,
                    label_id="Label_Sync",
                    last_history_id="1000",
                )
                db_clear.close()
                state["auth_expired"] = True
                j_tok = client.post(
                    "/api/sync/jobs",
                    headers=headers,
                    json={"label_id": "Label_Sync", "bank_code": "pichincha"},
                ).json()
                d_tok = _wait_job_done(client, j_tok["job_id"])
                self.assertEqual(d_tok["status"], "FAILED")
                self.assertEqual(d_tok["error_code"], "TOKEN_EXPIRED")

                # 5) BANK_REASSIGNMENT_BLOCKED respetado en POST /api/sync/jobs
                # Registrar temporalmente un segundo banco en el registry de la app para probar 409
                class _DummySecondBank(BankModule):
                    config = BankConfig(code="otro_banco", name="Otro Banco", country="EC", default_currency="USD")

                    def _classify_valid_email(self, email):
                        return ("DESCONOCIDA", False, "dummy")

                app.state.container.registry.register(_DummySecondBank())
                re_err = client.post(
                    "/api/sync/jobs",
                    headers=headers,
                    json={"label_id": "Label_Sync", "bank_code": "otro_banco"},
                )
                self.assertEqual(re_err.status_code, 409)
                self.assertEqual(re_err.json()["error"]["code"], "BANK_REASSIGNMENT_BLOCKED")

                # Paginacion GET /api/sync/jobs y verificar que worker anterior ya cerro
                _wait_job_done(client, j_tok["job_id"])
                jobs_page = client.get("/api/sync/jobs?limit=2&offset=0").json()
                self.assertEqual(len(jobs_page["items"]), 2)
                self.assertGreaterEqual(jobs_page["total"], 2)

    def test_restart_recovers_running_job_releases_lock_and_fast_shutdown(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "restart.db"
            db_seed = SQLiteDatabase(db_path)
            db_seed.initialize()
            acc = AccountRepository(db_seed).get_or_create_gmail_account("sync72@ejemplo.test")
            lmap = AccountRepository(db_seed).upsert_label_mapping(
                acc.id,
                BankLabelMapping("Label_Sync", "SYNC", "pichincha"),
            )
            SyncJobRepository(db_seed).create_job(
                job_id="job_stuck_running",
                account_id=acc.id,
                label_mapping_id=lmap.id,
                label_id="Label_Sync",
                bank_code="pichincha",
                mode="auto",
                status="RUNNING",
                stage="FETCHING_RAW",
            )
            db_seed.close()

            enter_ev = threading.Event()
            release_ev = threading.Event()
            state = {
                "enter_detail_event": enter_ev,
                "release_detail_event": release_ev,
                "pages": {},
                "raw_store": {},
            }
            app = self._build_app(db_path, state)
            headers = {"X-Local-Token": TOKEN}

            t_start = time.monotonic()
            with TestClient(app) as client:
                old = client.get("/api/sync/jobs/job_stuck_running").json()
                self.assertEqual(old["status"], "FAILED")
                self.assertEqual(old["error_code"], "INTERRUPTED")

                # El lock por label_id debe haber quedado libre tras la recuperacion
                new_j = client.post(
                    "/api/sync/jobs",
                    headers=headers,
                    json={"label_id": "Label_Sync", "bank_code": "pichincha"},
                )
                self.assertEqual(new_j.status_code, 202)
                self.assertTrue(enter_ev.wait(timeout=2.0))
                # Salimos del lifespan con el worker aun bloqueado -> shutdown no debe colgar
                t_shutdown = time.monotonic()
            shutdown_elapsed = time.monotonic() - t_shutdown
            release_ev.set()

            self.assertLess(shutdown_elapsed, 1.5)
            self.assertLess(time.monotonic() - t_start, 5.0)


if __name__ == "__main__":
    print("=" * 76)
    print("   FASE 7.2 - SYNCJOBMANAGER, LOCK ATOMICO, CANCELACION Y CHECK-NEW")
    print("=" * 76)
    unittest.main(verbosity=2)
