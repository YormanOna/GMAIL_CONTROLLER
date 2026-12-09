"""Aplicacion FastAPI de FinTrack (local y contenedor unico en Railway)."""

import base64
from contextlib import asynccontextmanager
import hmac
import json
from pathlib import Path
from typing import Callable

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from api.config import APISettings
from api.dependencies import APIContainer, SPA_SESSION_COOKIE, compute_spa_cookie_value
from api.errors import APIError, register_exception_handlers
from api.routers import auth, banks, gmail, health, own_accounts, sync, transactions
from api.sync_jobs import SyncJobManager
from banks import BankRegistry, create_default_registry
from config.settings import APP_DIR, DB_FILE, PARSER_VERSION
from services.gmail_service import GmailService
from storage.database import SQLiteDatabase
from storage.repositories.sync_job_repo import SyncJobRepository


def _check_basic_auth(auth_header: str, expected_user: str, expected_password: str) -> bool:
    if not auth_header.startswith("Basic "):
        return False
    encoded = auth_header[6:].strip()
    try:
        decoded = base64.b64decode(encoded, validate=True).decode("utf-8")
    except Exception:
        return False
    if ":" not in decoded:
        return False
    username, password = decoded.split(":", 1)
    user_ok = hmac.compare_digest(username.encode("utf-8"), expected_user.encode("utf-8"))
    pass_ok = hmac.compare_digest(password.encode("utf-8"), expected_password.encode("utf-8"))
    return user_ok and pass_ok


def create_app(
    *,
    db: SQLiteDatabase | None = None,
    db_path: Path | str = DB_FILE,
    registry: BankRegistry | None = None,
    settings: APISettings | None = None,
    gmail_factory: Callable[[], GmailService] | None = None,
    allowed_hosts: tuple[str, ...] | list[str] | None = None,
    local_token: str | None = None,
) -> FastAPI:
    """Construye la instancia FastAPI segura (API + build estatico de la SPA si existe)."""
    resolved_settings = settings or APISettings.from_env(
        local_token=local_token,
        allowed_hosts=allowed_hosts,
    )
    resolved_registry = registry or create_default_registry()
    owns_db = db is None
    resolved_db = db or SQLiteDatabase(db_path)

    container = APIContainer(
        db=resolved_db,
        registry=resolved_registry,
        settings=resolved_settings,
        gmail_factory=gmail_factory,
    )
    job_manager = SyncJobManager(
        db=resolved_db,
        registry=resolved_registry,
        container=container,
        gmail_factory=container.new_gmail_client,
        max_workers=2,
    )
    container.job_manager = job_manager

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        resolved_db.initialize()
        job_repo = SyncJobRepository(resolved_db)
        recovered = job_repo.mark_interrupted_on_startup()
        job_repo.prune_old_jobs(keep_last=100, max_age_days=30)
        container.interrupted_jobs_recovered = recovered
        try:
            yield
        finally:
            job_manager.shutdown()
            if owns_db:
                resolved_db.close()

    app = FastAPI(
        title="FinTrack API",
        version=PARSER_VERSION,
        description=(
            "API de FinTrack para autenticacion Gmail, asociacion etiqueta-banco, "
            "consulta paginada de movimientos financieros y gestion de cuentas propias."
        ),
        lifespan=lifespan,
    )
    app.state.container = container

    # Orden: ultima middleware registrada se ejecuta primero (TrustedHost -> BasicAuth -> CORS)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(resolved_settings.cors_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-Local-Token"],
    )

    if resolved_settings.basic_auth_user and resolved_settings.basic_auth_password:
        expected_user = resolved_settings.basic_auth_user
        expected_pass = resolved_settings.basic_auth_password

        @app.middleware("http")
        async def optional_basic_auth_middleware(request: Request, call_next):
            # Healthcheck siempre accesible sin credenciales para Railway / Docker
            if request.method == "OPTIONS" or request.url.path == "/api/health":
                return await call_next(request)
            auth_header = request.headers.get("Authorization", "")
            if not _check_basic_auth(auth_header, expected_user, expected_pass):
                return Response(
                    content="Authentication required",
                    status_code=401,
                    headers={"WWW-Authenticate": 'Basic realm="FinTrack"'},
                )
            return await call_next(request)

    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=list(resolved_settings.allowed_hosts),
    )

    register_exception_handlers(app)

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(gmail.router)
    app.include_router(banks.router)
    app.include_router(transactions.router)
    app.include_router(own_accounts.router)
    app.include_router(sync.router)

    # Servir archivos estaticos del frontend (build Vite) en produccion con fallback SPA
    static_dir = resolved_settings.static_dir
    if static_dir is not None and (static_dir / "index.html").is_file():
        assets_dir = static_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="frontend-assets")

        index_file = static_dir / "index.html"
        static_root = static_dir.resolve()

        @app.get("/{full_path:path}", include_in_schema=False)
        def serve_spa(full_path: str, request: Request):
            if full_path == "api" or full_path.startswith("api/"):
                raise APIError(404, "NOT_FOUND", "Endpoint no encontrado.")

            clean_rel = full_path.lstrip("/")
            if clean_rel:
                candidate = (static_root / clean_rel).resolve()
                if candidate.is_relative_to(static_root) and candidate.is_file():
                    return FileResponse(candidate)

            response = FileResponse(index_file, headers={"Cache-Control": "no-cache"})
            if resolved_settings.local_token:
                is_https = (
                    request.url.scheme == "https"
                    or request.headers.get("x-forwarded-proto", "").lower() == "https"
                )
                response.set_cookie(
                    key=SPA_SESSION_COOKIE,
                    value=compute_spa_cookie_value(resolved_settings.local_token),
                    httponly=True,
                    samesite="strict",
                    secure=is_https,
                    path="/",
                )
            return response

    return app


def export_openapi_schema(output_path: Path | None = None) -> Path:
    """Genera el contrato OpenAPI JSON sin necesitar levantar Uvicorn."""
    target = output_path or (APP_DIR / "api" / "openapi.json")
    app = create_app(db=SQLiteDatabase(":memory:"), local_token="openapi-schema-placeholder")
    schema = app.openapi()
    target.write_text(json.dumps(schema, ensure_ascii=False, indent=2), encoding="utf-8")
    return target
