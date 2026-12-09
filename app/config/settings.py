import json
import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = APP_DIR.parent


def _path_from_env(var_name: str, default: Path) -> Path:
    raw = os.environ.get(var_name, "").strip()
    return Path(raw).expanduser() if raw else default


# Credenciales y token OAuth exclusivos para el nuevo proyecto en app/ (configurables por env en prod)
CREDENTIALS_DIR = _path_from_env("FINTRACK_CREDENTIALS_DIR", APP_DIR / "credentials")
CREDENTIALS_FILE = _path_from_env("FINTRACK_CREDENTIALS_PATH", CREDENTIALS_DIR / "credentials.json")
FALLBACK_CREDENTIALS_FILE = PROJECT_ROOT / "credentials" / "credentials.json"
TOKEN_FILE = _path_from_env("FINTRACK_TOKEN_PATH", CREDENTIALS_DIR / "token.json")

# Carpeta donde se guardan las exportaciones de exploracion (ignorada por Git)
EXPORTS_DIR = _path_from_env("FINTRACK_EXPORTS_DIR", APP_DIR / "exports")

# Persistencia local SQLite (Fase 5, carpeta ignorada por Git o Volume en Railway)
DATA_DIR = _path_from_env("FINTRACK_DATA_DIR", APP_DIR / "data")
DB_FILE = _path_from_env("FINTRACK_DB_PATH", DATA_DIR / "fintrack.db")
PARSER_VERSION = "4.7.5"

# Build estatico del frontend servido en produccion por FastAPI
STATIC_DIR = _path_from_env("FINTRACK_STATIC_DIR", PROJECT_ROOT / "front" / "dist")

# Acceso de solo lectura a Gmail
SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
]

# Parametros de red, exploracion y sincronizacion automatica (Fases 1-6)
GMAIL_REQUEST_TIMEOUT_SECONDS = 30
GMAIL_RETRY_MAX_ATTEMPTS = 3
GMAIL_RETRY_BASE_SECONDS = 1.0
DEFAULT_SAMPLE_MESSAGES = 10
DEFAULT_CONSOLE_BATCH_LIMIT = 50
SYNC_DEFAULT_INCREMENTAL_BATCH_SIZE = 50
SYNC_DEFAULT_BACKFILL_BATCH_SIZE = 50
SYNC_DEFAULT_POLL_SECONDS = 30
TIMEZONE = "America/Guayaquil"

# Parametros de API FastAPI (Fase 7)
API_HOST = os.environ.get("FINTRACK_HOST", "127.0.0.1").strip() or "127.0.0.1"
API_PORT = int(os.environ.get("PORT") or os.environ.get("FINTRACK_PORT") or 8000)
FRONTEND_ORIGIN = "http://localhost:5173"
API_ALLOWED_HOSTS = ["localhost", "127.0.0.1"]
LOCAL_API_TOKEN_FILE = _path_from_env("FINTRACK_LOCAL_TOKEN_FILE", DATA_DIR / ".local_api_token")
GMAIL_LABELS_CACHE_TTL_SECONDS = 120
API_MAX_PAGE_LIMIT = 200


def _write_secret_json_file(target: Path, raw_json: str) -> Path | None:
    """Materializa un JSON secreto de env var en disco con permisos 0o600 si es valido."""
    try:
        parsed = json.loads(raw_json)
    except Exception:
        return None
    if not isinstance(parsed, dict):
        return None
    target.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        os.fchmod(handle.fileno(), 0o600)
        handle.write(raw_json)
    return target


def resolve_credentials_file() -> Path | None:
    """Devuelve credentials.json (soporta FINTRACK_CREDENTIALS_JSON en env o archivo en disco)."""
    env_json = os.environ.get("FINTRACK_CREDENTIALS_JSON", "").strip()
    if env_json and not CREDENTIALS_FILE.exists():
        written = _write_secret_json_file(CREDENTIALS_FILE, env_json)
        if written is not None:
            return written
    if CREDENTIALS_FILE.exists():
        return CREDENTIALS_FILE
    if FALLBACK_CREDENTIALS_FILE.exists():
        return FALLBACK_CREDENTIALS_FILE
    if env_json:
        return _write_secret_json_file(CREDENTIALS_FILE, env_json)
    return None


def resolve_token_file() -> Path:
    """Devuelve la ruta de token.json, materializando FINTRACK_TOKEN_JSON si no existe aun."""
    env_json = os.environ.get("FINTRACK_TOKEN_JSON", "").strip()
    if env_json and not TOKEN_FILE.exists():
        _write_secret_json_file(TOKEN_FILE, env_json)
    return TOKEN_FILE
