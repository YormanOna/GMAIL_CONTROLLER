"""Punto de entrada para ejecutar la API FinTrack (local y contenedor Docker/Railway)."""

from pathlib import Path
import sys

APP_DIR = Path(__file__).resolve().parent.parent
API_DIR = Path(__file__).resolve().parent
# Evita que app/api/config.py tape al paquete app/config/ si se ejecuta por ruta directa
sys.path = [p for p in sys.path if p == "" or Path(p).resolve() != API_DIR]
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import uvicorn

from api.app import create_app
from api.config import APISettings
from config.settings import DB_FILE, LOCAL_API_TOKEN_FILE


def run() -> None:
    settings = APISettings.from_env()
    app = create_app(settings=settings)
    print(f"[FinTrack API] Escuchando en http://{settings.host}:{settings.port}")
    print(f"[FinTrack API] SQLite DB: {DB_FILE}")
    print(f"[FinTrack API] Frontend estatico: {settings.static_dir or 'deshabilitado (modo dev)'}")
    print(f"[FinTrack API] Origenes CORS permitidos: {', '.join(settings.cors_origins)}")
    print(f"[FinTrack API] Token interno almacenado en: {LOCAL_API_TOKEN_FILE}")
    uvicorn.run(
        app,
        host=settings.host,
        port=settings.port,
        proxy_headers=True,
        forwarded_allow_ips="*",
        log_level="info",
    )


if __name__ == "__main__":
    run()
