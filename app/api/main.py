"""Punto de entrada para ejecutar la API local de FinTrack en 127.0.0.1."""

from pathlib import Path
import sys

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import uvicorn

from api.app import create_app
from api.config import APISettings
from config.settings import LOCAL_API_TOKEN_FILE


def run() -> None:
    settings = APISettings.from_env()
    app = create_app(settings=settings)
    print(f"[FinTrack API] Escuchando solo en http://{settings.host}:{settings.port}")
    print(f"[FinTrack API] Origenes CORS permitidos: {', '.join(settings.cors_origins)}")
    print(f"[FinTrack API] Token local (X-Local-Token) almacenado en: {LOCAL_API_TOKEN_FILE}")
    uvicorn.run(
        app,
        host=settings.host,  # Siempre 127.0.0.1, nunca 0.0.0.0
        port=settings.port,
        log_level="info",
    )


if __name__ == "__main__":
    run()
