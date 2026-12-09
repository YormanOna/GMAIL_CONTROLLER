"""Configuracion de seguridad y red del servidor FastAPI (local y contenedor Railway)."""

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
    STATIC_DIR,
)


def resolve_or_create_local_token(token_file: Path = LOCAL_API_TOKEN_FILE) -> str:
    """Obtiene el token interno de FINTRACK_LOCAL_TOKEN o lo genera con permisos 0o600."""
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


def _parse_origins_from_env(default_origin: str, railway_domain: str = "") -> tuple[str, ...]:
    raw = os.environ.get("FINTRACK_CORS_ORIGINS", "").strip()
    origins: list[str] = []
    if not raw:
        origins.append(default_origin)
        if "localhost" in default_origin:
            alt = default_origin.replace("localhost", "127.0.0.1")
            if alt not in origins:
                origins.append(alt)
    else:
        for item in raw.split(","):
            cleaned = item.strip()
            if cleaned and cleaned != "*" and cleaned not in origins:
                origins.append(cleaned)
        if not origins:
            raise ValueError("FINTRACK_CORS_ORIGINS no puede usar '*' ni quedar vacio.")

    if railway_domain:
        railway_origin = f"https://{railway_domain}"
        if railway_origin not in origins:
            origins.append(railway_origin)
    return tuple(origins)


def _resolve_allowed_hosts(railway_domain: str = "") -> tuple[str, ...]:
    raw = os.environ.get("FINTRACK_ALLOWED_HOSTS", "").strip()
    if raw:
        hosts = [item.strip() for item in raw.split(",") if item.strip()]
    elif os.environ.get("PORT") or railway_domain:
        # En Docker / Railway: loopback + healthcheck interno + subdominios railway.app
        hosts = [
            "localhost",
            "127.0.0.1",
            "0.0.0.0",
            "healthcheck.railway.app",
            "*.up.railway.app",
            "*.railway.app",
        ]
    else:
        hosts = list(API_ALLOWED_HOSTS)

    if railway_domain and railway_domain not in hosts:
        hosts.append(railway_domain)
    return tuple(hosts)


def _resolve_static_dir() -> Path | None:
    if os.environ.get("FINTRACK_SERVE_STATIC", "1").strip() == "0":
        return None
    raw = os.environ.get("FINTRACK_STATIC_DIR", "").strip()
    candidate = Path(raw).expanduser() if raw else STATIC_DIR
    if (candidate / "index.html").is_file():
        return candidate.resolve()
    return None


@dataclass(frozen=True)
class APISettings:
    """Parametros de red y seguridad para ejecucion local y despliegue en contenedor."""

    host: str = API_HOST
    port: int = API_PORT
    frontend_origin: str = FRONTEND_ORIGIN
    cors_origins: tuple[str, ...] = (FRONTEND_ORIGIN, "http://127.0.0.1:5173")
    allowed_hosts: tuple[str, ...] = tuple(API_ALLOWED_HOSTS)
    local_token: str = ""
    labels_cache_ttl_seconds: int = GMAIL_LABELS_CACHE_TTL_SECONDS
    max_page_limit: int = API_MAX_PAGE_LIMIT
    static_dir: Path | None = None
    basic_auth_user: str = ""
    basic_auth_password: str = ""
    explicit_frontend_origin: bool = False

    @classmethod
    def from_env(
        cls,
        *,
        local_token: str | None = None,
        allowed_hosts: tuple[str, ...] | list[str] | None = None,
    ) -> "APISettings":
        railway_domain = os.environ.get("RAILWAY_PUBLIC_DOMAIN", "").strip()
        env_frontend_origin = os.environ.get("FINTRACK_FRONTEND_ORIGIN", "").strip()
        if env_frontend_origin:
            frontend_origin = env_frontend_origin
            explicit_front = True
        elif railway_domain:
            frontend_origin = f"https://{railway_domain}"
            explicit_front = False
        else:
            frontend_origin = FRONTEND_ORIGIN
            explicit_front = False

        env_port = os.environ.get("PORT") or os.environ.get("FINTRACK_PORT")
        resolved_port = int(env_port) if env_port else API_PORT
        env_host = os.environ.get("FINTRACK_HOST", "").strip()
        if env_host:
            resolved_host = env_host
        elif env_port or railway_domain:
            resolved_host = "0.0.0.0"
        else:
            resolved_host = API_HOST

        resolved_token = local_token if local_token is not None else resolve_or_create_local_token()
        resolved_hosts = (
            tuple(allowed_hosts)
            if allowed_hosts is not None
            else _resolve_allowed_hosts(railway_domain)
        )
        return cls(
            host=resolved_host,
            port=resolved_port,
            frontend_origin=frontend_origin,
            cors_origins=_parse_origins_from_env(frontend_origin, railway_domain=railway_domain),
            allowed_hosts=resolved_hosts,
            local_token=resolved_token,
            static_dir=_resolve_static_dir(),
            basic_auth_user=os.environ.get("FINTRACK_AUTH_USER", "").strip(),
            basic_auth_password=os.environ.get("FINTRACK_AUTH_PASSWORD", ""),
            explicit_frontend_origin=explicit_front,
        )
