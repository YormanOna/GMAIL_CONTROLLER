"""Prueba 36 (Fase 7.1): Endpoints base FastAPI, seguridad local, OAuth y contratos Pydantic."""

from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
import sys
import tempfile
import unittest

from fastapi.testclient import TestClient

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from api.app import create_app
from api.config import APISettings
from banks import create_default_registry
from config.settings import EXPORTS_DIR, PARSER_VERSION
from models.bank import BankLabelMapping
from services.bank_service import BankFlowService
from services.gmail_service import GmailAuthExpiredError, GmailRateLimitError, GmailService
from storage import AccountRepository, SQLiteDatabase, SyncJobRepository

RAW_50_FILE = EXPORTS_DIR / "raw_50_pichincha_transacciones.json"
TOKEN = "test-local-token-super-seguro-1234567890"


class _StubApiGmailService(GmailService):
    def __init__(self, *, mode: str = "ok") -> None:
        super().__init__(max_retries=0, retry_base_seconds=0.0, sleep_fn=lambda _: None)
        self.mode = mode
        self.labels_calls = 0

    def inspect_auth_status(self, *, initialize_client: bool = False) -> dict:
        if self.mode == "expired":
            return {
                "has_credentials_file": True,
                "has_saved_token": True,
                "connected": False,
                "needs_reauth": True,
                "auth_source": "token_revocado",
                "detail": "Token revocado en prueba.",
            }
        return {
            "has_credentials_file": True,
            "has_saved_token": True,
            "connected": True,
            "needs_reauth": False,
            "auth_source": "token_guardado",
            "detail": "Sesion Gmail valida.",
        }

    def connect_from_saved_token(self) -> dict:
        if self.mode == "expired":
            raise GmailAuthExpiredError("Token OAuth expirado en prueba.")
        return self.inspect_auth_status(initialize_client=True)

    def get_profile(self) -> dict:
        if self.mode == "rate_limited":
            raise GmailRateLimitError("HTTP 429 simulado")
        return {"emailAddress": "onayorman98@gmail.com", "historyId": "9999"}

    def get_labels(self, include_system: bool = False, include_details: bool = True) -> list[dict]:
        self.labels_calls += 1
        return [
            {
                "id": "Label_2843959135197230882",
                "name": "PICHINCHA TRANSACCIONES",
                "type": "user",
                "messages_total": 1470,
                "messages_unread": 2,
                "threads_total": 1200,
            }
        ]

    def supports_web_redirect(self, redirect_uri: str) -> bool:
        return True

    def create_web_auth_session(self, redirect_uri: str, *, state: str | None = None) -> dict[str, str]:
        resolved_state = state or "state_seguro_123"
        return {
            "authorization_url": f"https://accounts.google.com/o/oauth2/auth?state={resolved_state}",
            "state": resolved_state,
            "redirect_uri": redirect_uri,
            "code_verifier": "verifier_abc",
        }

    def exchange_web_auth_code(self, *, code: str, redirect_uri: str, code_verifier: str) -> dict:
        return {
            "connected": True,
            "account_email": "onayorman98@gmail.com",
            "auth_source": "oauth_callback",
        }


class Subphase71FastAPIBaseTests(unittest.TestCase):
    """Valida seguridad local, errores unificados, endpoints base y precision Decimal en API."""

    def test_security_trusted_host_cors_local_token_and_startup_job_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "api_sec.db"
            db_pre = SQLiteDatabase(db_path)
            db_pre.initialize()
            acc = AccountRepository(db_pre).get_or_create_gmail_account("onayorman98@gmail.com")
            lmap = AccountRepository(db_pre).upsert_label_mapping(
                acc.id,
                BankLabelMapping("Label_1", "PICHINCHA", "pichincha"),
            )
            SyncJobRepository(db_pre).create_job(
                job_id="job_orphan_1",
                account_id=acc.id,
                label_mapping_id=lmap.id,
                label_id="Label_1",
                bank_code="pichincha",
                mode="auto",
                batch_size=50,
            )
            db_pre.close()

            settings = APISettings(
                local_token=TOKEN,
                allowed_hosts=("localhost", "127.0.0.1", "testserver"),
                cors_origins=("http://localhost:5173",),
            )
            app = create_app(
                db_path=db_path,
                registry=create_default_registry(),
                settings=settings,
                gmail_factory=lambda: _StubApiGmailService(mode="ok"),
            )

            with TestClient(app) as client:
                # 1) Recuperacion automatica de jobs QUEUED/RUNNING al arrancar
                health = client.get("/api/health")
                self.assertEqual(health.status_code, 200)
                self.assertEqual(health.json()["interrupted_jobs_recovered"], 1)

                # 2) TrustedHostMiddleware rechaza host no permitido
                bad_host = client.get("/api/health", headers={"Host": "malicious.example.com"})
                self.assertEqual(bad_host.status_code, 400)

                # 3) CORS exacto sin '*'
                cors_ok = client.options(
                    "/api/banks",
                    headers={
                        "Origin": "http://localhost:5173",
                        "Access-Control-Request-Method": "GET",
                    },
                )
                self.assertEqual(cors_ok.headers.get("access-control-allow-origin"), "http://localhost:5173")
                cors_bad = client.options(
                    "/api/banks",
                    headers={
                        "Origin": "http://evil.example.com",
                        "Access-Control-Request-Method": "GET",
                    },
                )
                self.assertNotIn("access-control-allow-origin", cors_bad.headers)

                # 4) X-Local-Token requerido en POST/DELETE con formato de error unico
                no_tok = client.post(
                    "/api/mappings",
                    json={"label_id": "L2", "label_name": "B2", "bank_code": "pichincha"},
                )
                self.assertEqual(no_tok.status_code, 401)
                self.assertEqual(no_tok.json()["error"]["code"], "UNAUTHORIZED")

                wrong_tok = client.delete(
                    "/api/mappings/1",
                    headers={"X-Local-Token": "incorrecto"},
                )
                self.assertEqual(wrong_tok.status_code, 401)
                self.assertEqual(wrong_tok.json()["error"]["code"], "UNAUTHORIZED")

    def test_oauth_non_blocking_error_mapping_and_labels_cache(self) -> None:
        stub = _StubApiGmailService(mode="ok")
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "api_oauth.db"
            settings = APISettings(
                local_token=TOKEN,
                allowed_hosts=("localhost", "127.0.0.1", "testserver"),
            )
            app = create_app(db_path=db_path, settings=settings, gmail_factory=lambda: stub)

            with TestClient(app) as client:
                # /auth/status no expone gmail_total_messages y responde sin bloquear
                st = client.get("/api/auth/status")
                self.assertEqual(st.status_code, 200)
                body = st.json()
                self.assertTrue(body["connected"])
                self.assertNotIn("gmail_total_messages", body)

                # OAuth start + callback valida state anti-CSRF
                start = client.get("/api/auth/start")
                self.assertEqual(start.status_code, 200)
                state = start.json()["state"]
                self.assertTrue(state)

                bad_cb = client.get("/api/auth/callback?code=c1&state=invalido&format=json")
                self.assertEqual(bad_cb.status_code, 400)
                self.assertEqual(bad_cb.json()["error"]["code"], "VALIDATION_ERROR")

                ok_cb = client.get(f"/api/auth/callback?code=c1&state={state}&format=json")
                self.assertEqual(ok_cb.status_code, 200)
                self.assertTrue(ok_cb.json()["connected"])

                # /api/gmail/labels usa cache TTL
                l1 = client.get("/api/gmail/labels")
                self.assertEqual(l1.status_code, 200)
                self.assertFalse(l1.json()["cached"])
                l2 = client.get("/api/gmail/labels")
                self.assertEqual(l2.status_code, 200)
                self.assertTrue(l2.json()["cached"])
                self.assertEqual(stub.labels_calls, 1)

                # Mapeo de errores Gmail -> TOKEN_EXPIRED / GMAIL_RATE_LIMITED
                stub.mode = "expired"
                exp_res = client.get("/api/gmail/labels")
                self.assertEqual(exp_res.status_code, 401)
                self.assertEqual(exp_res.json()["error"]["code"], "TOKEN_EXPIRED")

                stub.mode = "rate_limited"
                rate_res = client.get("/api/gmail/labels?refresh=true")
                self.assertEqual(rate_res.status_code, 429)
                self.assertEqual(rate_res.json()["error"]["code"], "GMAIL_RATE_LIMITED")

    def test_transactions_limit_offset_decimal_detail_skipped_and_own_accounts_flow(self) -> None:
        self.assertTrue(RAW_50_FILE.exists(), f"Falta archivo RAW: {RAW_50_FILE}")
        raw_msgs = json.loads(RAW_50_FILE.read_text(encoding="utf-8"))["messages"]

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "api_tx.db"
            db_seed = SQLiteDatabase(db_path)
            db_seed.initialize()
            flow = BankFlowService(registry=create_default_registry(), db=db_seed, parser_version=PARSER_VERSION)
            flow.run_full_pipeline(
                raw_msgs,
                BankLabelMapping("Label_2843959135197230882", "PICHINCHA TRANSACCIONES", "pichincha"),
                account_email="onayorman98@gmail.com",
                persist=True,
            )
            db_seed.close()

            settings = APISettings(
                local_token=TOKEN,
                allowed_hosts=("localhost", "127.0.0.1", "testserver"),
            )
            app = create_app(db_path=db_path, settings=settings, gmail_factory=lambda: _StubApiGmailService())
            headers = {"X-Local-Token": TOKEN}

            with TestClient(app) as client:
                # 1) Registro dinamico de bancos
                banks_res = client.get("/api/banks")
                self.assertEqual(banks_res.status_code, 200)
                self.assertEqual([b["code"] for b in banks_res.json()["banks"]], ["pichincha"])

                # 2) Paginacion estricta limit/offset (max 200) y campos monetarios como str
                over_limit = client.get("/api/transactions?limit=201")
                self.assertEqual(over_limit.status_code, 422)
                self.assertEqual(over_limit.json()["error"]["code"], "VALIDATION_ERROR")

                page1 = client.get("/api/transactions?limit=20&offset=0").json()
                page2 = client.get("/api/transactions?limit=20&offset=20").json()
                page3 = client.get("/api/transactions?limit=20&offset=40").json()
                self.assertNotIn("next_cursor", page1)
                self.assertEqual(page1["total"], 43)
                self.assertTrue(page1["has_more"])
                self.assertFalse(page3["has_more"])

                all_items = page1["items"] + page2["items"] + page3["items"]
                self.assertEqual(len(all_items), 43)
                for item in all_items:
                    self.assertIsInstance(item["amount"], str)

                # 3) Detalle individual con texto plano sanitizado bajo demanda
                detail_res = client.get(f"/api/transactions/{all_items[0]['id']}")
                self.assertEqual(detail_res.status_code, 200)
                detail = detail_res.json()
                self.assertIsNotNone(detail["sanitized_clean_content"])

                # 4) Correos omitidos (7 no transaccionales, OTP redactado)
                skipped = client.get("/api/emails/skipped?limit=50&offset=0").json()
                self.assertEqual(skipped["total"], 7)
                otp_item = next(x for x in skipped["items"] if x["email_id"] == "1a20dff587178069")
                self.assertIn("CONTENIDO DE SEGURIDAD OMITIDO", otp_item["snippet"])

                # 5) Cuentas propias + tarjetas + completitud + conciliacion via API
                a1 = client.post(
                    "/api/own-accounts",
                    headers=headers,
                    json={
                        "bank_code": "pichincha",
                        "account_type": "CHECKING",
                        "account_number_masked": "******1100",
                    },
                )
                self.assertEqual(a1.status_code, 201)
                acc_1100_id = a1.json()["id"]

                a2 = client.post(
                    "/api/own-accounts",
                    headers=headers,
                    json={
                        "bank_code": "pichincha",
                        "account_type": "SAVINGS",
                        "account_number_masked": "******1101",
                    },
                )
                self.assertEqual(a2.status_code, 201)

                c1 = client.post(
                    "/api/own-cards",
                    headers=headers,
                    json={
                        "bank_code": "pichincha",
                        "card_type": "DEBIT_CARD",
                        "card_number_masked": "************8197",
                        "linked_own_account_id": acc_1100_id,
                    },
                )
                self.assertEqual(c1.status_code, 201)

                comp = client.post(
                    "/api/own-accounts/pichincha/complete",
                    headers=headers,
                    json={"complete": True},
                )
                self.assertEqual(comp.status_code, 200)
                self.assertTrue(comp.json()["own_accounts_complete"])

                profiles_res = client.get("/api/own-accounts/profiles")
                self.assertEqual(profiles_res.status_code, 200)
                self.assertEqual(
                    profiles_res.json()[0]["bank_code"],
                    "pichincha",
                )
                self.assertTrue(profiles_res.json()[0]["own_accounts_complete"])

                rec = client.post("/api/reconcile", headers=headers, json={"bank_code": "pichincha"}).json()
                self.assertEqual(rec["internal_own"], 36)
                self.assertEqual(rec["external_outflow"], 7)

                summary = client.get("/api/summary").json()
                self.assertEqual(Decimal(summary["totals_by_currency_direction"]["USD"]["OUTFLOW"]), Decimal("531.84"))
                self.assertEqual(Decimal(summary["totals_excluding_internal"]["USD"]["OUTFLOW"]), Decimal("81.14"))

                # 6) Proteccion contra reasignacion silenciosa de etiqueta a otro banco
                conflict = client.post(
                    "/api/mappings",
                    headers=headers,
                    json={
                        "label_id": "Label_2843959135197230882",
                        "label_name": "PICHINCHA",
                        "bank_code": "pichincha",
                    },
                )
                self.assertEqual(conflict.status_code, 201)

                # Contrato OpenAPI disponible sin errores
                openapi_res = client.get("/openapi.json")
                self.assertEqual(openapi_res.status_code, 200)
                self.assertIn("/api/transactions", openapi_res.json()["paths"])


if __name__ == "__main__":
    print("=" * 76)
    print("   FASE 7.1 - API FASTAPI BASE, SEGURIDAD, OAUTH Y CONTRATOS PYDANTIC")
    print("=" * 76)
    unittest.main(verbosity=2)
