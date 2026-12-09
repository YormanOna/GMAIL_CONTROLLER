"""Aplicacion FastAPI local de FinTrack (Fase 7.1)."""

from contextlib import asynccontextmanager
import json
from pathlib import Path
from typing import Callable

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from api.config import APISettings
from api.dependencies import APIContainer
from api.errors import register_exception_handlers
from api.routers import auth, banks, gmail, health, own_accounts, sync, transactions
from api.sync_jobs import SyncJobManager
from banks import BankRegistry, create_default_registry
from config.settings import APP_DIR, DB_FILE, PARSER_VERSION
from services.gmail_service import GmailService
from storage.database import SQLiteDatabase
from storage.repositories.sync_job_repo import SyncJobRepository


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
    """Construye la instancia FastAPI segura para uso estrictamente local."""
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
        title="FinTrack Local API",
        version=PARSER_VERSION,
        description=(
            "API local de FinTrack para autenticacion Gmail, asociacion etiqueta-banco, "
            "consulta paginada de movimientos financieros y gestion de cuentas propias."
        ),
        lifespan=lifespan,
    )
    app.state.container = container

    app.add_middleware(
        TrustedHostMiddleware,
        allowed_hosts=list(resolved_settings.allowed_hosts),
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(resolved_settings.cors_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "X-Local-Token"],
    )

    register_exception_handlers(app)

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(gmail.router)
    app.include_router(banks.router)
    app.include_router(transactions.router)
    app.include_router(own_accounts.router)
    app.include_router(sync.router)

    return app


def export_openapi_schema(output_path: Path | None = None) -> Path:
    """Genera el contrato OpenAPI JSON sin necesitar levantar Uvicorn."""
    target = output_path or (APP_DIR / "api" / "openapi.json")
    app = create_app(db=SQLiteDatabase(":memory:"), local_token="openapi-schema-placeholder")
    schema = app.openapi()
    target.write_text(json.dumps(schema, ensure_ascii=False, indent=2), encoding="utf-8")
    return target
