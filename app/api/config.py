"""Configuracion de seguridad y red del servidor FastAPI local (Fase 7.1)."""

from dataclasses import dataclass
import os
from pathlib import Path
import secrets

from config.settings import (
    API_ALLOWED_HOSTS,
    API_HOST,
    API_MAX_PAGE_LIMIT,
    API_PORT,
    FRONTEND_ORIGIN,
    GMAIL_LABELS_CACHE_TTL_SECONDS,
    LOCAL_API_TOKEN_FILE,
)


def resolve_or_create_local_token(token_file: Path = LOCAL_API_TOKEN_FILE) -> str:
    """Obtiene el token local de FINTRACK_LOCAL_TOKEN o lo genera con permisos 0o600."""
    env_token = os.environ.get("FINTRACK_LOCAL_TOKEN", "").strip()
    if env_token:
        return env_token

    token_file.parent.mkdir(parents=True, exist_ok=True)
    if token_file.exists():
        existing = token_file.read_text(encoding="utf-8").strip()
        if len(existing) >= 24:
            os.chmod(token_file, 0o600)
            return existing

    generated = secrets.token_urlsafe(32)
    fd = os.open(token_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        os.fchmod(handle.fileno(), 0o600)
        handle.write(generated)
    return generated


def _parse_origins_from_env(default_origin: str) -> tuple[str, ...]:
    raw = os.environ.get("FINTRACK_CORS_ORIGINS", "").strip()
    if not raw:
        alt = default_origin.replace("localhost", "127.0.0.1") if "localhost" in default_origin else default_origin
        return (default_origin,) if alt == default_origin else (default_origin, alt)
    origins = tuple(item.strip() for item in raw.split(",") if item.strip() and item.strip() != "*")
    if not origins:
        raise ValueError("FINTRACK_CORS_ORIGINS no puede usar '*' ni quedar vacio.")
    return origins


@dataclass(frozen=True)
class APISettings:
    """Parametros seguros para ejecucion estrictamente local (127.0.0.1)."""

    host: str = API_HOST
    port: int = API_PORT
    frontend_origin: str = FRONTEND_ORIGIN
    cors_origins: tuple[str, ...] = (FRONTEND_ORIGIN, "http://127.0.0.1:5173")
    allowed_hosts: tuple[str, ...] = tuple(API_ALLOWED_HOSTS)
    local_token: str = ""
    labels_cache_ttl_seconds: int = GMAIL_LABELS_CACHE_TTL_SECONDS
    max_page_limit: int = API_MAX_PAGE_LIMIT

    @classmethod
    def from_env(
        cls,
        *,
        local_token: str | None = None,
        allowed_hosts: tuple[str, ...] | list[str] | None = None,
    ) -> "APISettings":
        frontend_origin = os.environ.get("FINTRACK_FRONTEND_ORIGIN", FRONTEND_ORIGIN).strip()
        resolved_token = local_token if local_token is not None else resolve_or_create_local_token()
        resolved_hosts = tuple(allowed_hosts) if allowed_hosts is not None else tuple(API_ALLOWED_HOSTS)
        return cls(
            host=API_HOST,
            port=API_PORT,
            frontend_origin=frontend_origin,
            cors_origins=_parse_origins_from_env(frontend_origin),
            allowed_hosts=resolved_hosts,
            local_token=resolved_token,
        )
