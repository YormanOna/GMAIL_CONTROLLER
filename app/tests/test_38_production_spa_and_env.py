"""Prueba 38: Servido estatico SPA, cookie HttpOnly SameSite=Strict, Basic Auth y env vars."""

import base64
import json
import os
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
from services.gmail_service import GmailService


class _StubGmail(GmailService):
    def inspect_auth_status(self, *, initialize_client: bool = False) -> dict:
        return {
            "has_credentials_file": False,
            "has_saved_token": False,
            "connected": False,
            "needs_reauth": True,
            "auth_source": "none",
            "detail": "Sin token en prueba.",
        }


class Subphase75DockerDeploymentTests(unittest.TestCase):
    def test_spa_fallback_cookie_same_origin_and_api_404(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            dist = root / "dist"
            (dist / "assets").mkdir(parents=True)
            (dist / "index.html").write_text("<html><body>FinTrack SPA</body></html>", encoding="utf-8")
            (dist / "assets" / "app.js").write_text("console.log('ok')", encoding="utf-8")

            settings = APISettings(
                local_token="tok-docker-prod-1234567890123456",
                allowed_hosts=("localhost", "127.0.0.1", "testserver"),
                static_dir=dist,
            )
            app = create_app(
                db_path=root / "prod.db",
                settings=settings,
                gmail_factory=lambda: _StubGmail(),
            )

            with TestClient(app) as client:
                # "/" y cualquier ruta SPA (ej. /dashboard) devuelven index.html + cookie HttpOnly
                r_root = client.get("/")
                self.assertEqual(r_root.status_code, 200)
                self.assertIn("FinTrack SPA", r_root.text)
                self.assertIn("fintrack_spa_session", r_root.cookies)

                r_spa = client.get("/dashboard")
                self.assertEqual(r_spa.status_code, 200)
                self.assertIn("FinTrack SPA", r_spa.text)

                # Assets estaticos se sirven correctamente
                r_asset = client.get("/assets/app.js")
                self.assertEqual(r_asset.status_code, 200)
                self.assertIn("console.log", r_asset.text)

                # Rutas /api/* inexistentes devuelven 404 JSON, nunca index.html
                r_api_404 = client.get("/api/no-existe")
                self.assertEqual(r_api_404.status_code, 404)
                self.assertEqual(r_api_404.json()["error"]["code"], "NOT_FOUND")

                # Escritura desde la misma SPA usa la cookie HttpOnly sin X-Local-Token
                r_post_ok = client.post(
                    "/api/own-accounts",
                    headers={"Origin": "http://testserver"},
                    json={
                        "bank_code": "pichincha",
                        "account_type": "SAVINGS",
                        "account_number_masked": "******5241",
                    },
                )
                self.assertEqual(r_post_ok.status_code, 201)

                # Origin cruzado malicioso bloqueado aunque viaje la cookie
                r_post_csrf = client.post(
                    "/api/own-accounts",
                    headers={"Origin": "http://evil.example.com"},
                    json={
                        "bank_code": "pichincha",
                        "account_type": "SAVINGS",
                        "account_number_masked": "******9999",
                    },
                )
                self.assertEqual(r_post_csrf.status_code, 401)

    def test_optional_basic_auth_exempts_health_and_protects_app(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            dist = root / "dist"
            dist.mkdir(parents=True)
            (dist / "index.html").write_text("<html><body>Protected SPA</body></html>", encoding="utf-8")

            settings = APISettings(
                local_token="tok-docker-basic-1234567890123456",
                allowed_hosts=("localhost", "127.0.0.1", "testserver", "healthcheck.railway.app"),
                static_dir=dist,
                basic_auth_user="admin",
                basic_auth_password="secret-password",
            )
            app = create_app(
                db_path=root / "basic.db",
                settings=settings,
                gmail_factory=lambda: _StubGmail(),
            )

            with TestClient(app) as client:
                # Healthcheck funciona sin credenciales (incluso con Host de Railway)
                h = client.get("/api/health", headers={"Host": "healthcheck.railway.app"})
                self.assertEqual(h.status_code, 200)

                # Sin credenciales, "/" y "/api/banks" piden Basic Auth
                self.assertEqual(client.get("/").status_code, 401)
                self.assertEqual(client.get("/api/banks").status_code, 401)

                # Con credenciales validas, ambos responden 200
                creds = base64.b64encode(b"admin:secret-password").decode("ascii")
                headers = {"Authorization": f"Basic {creds}"}
                self.assertEqual(client.get("/", headers=headers).status_code, 200)
                self.assertEqual(client.get("/api/banks", headers=headers).status_code, 200)


if __name__ == "__main__":
    print("=" * 76)
    print("   FASE 7.5 - CONTENEDOR, SPA ESTATICA, COOKIE SAME-ORIGIN Y BASIC AUTH")
    print("=" * 76)
    unittest.main(verbosity=2)
