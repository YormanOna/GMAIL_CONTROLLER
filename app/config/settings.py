from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = APP_DIR.parent

# Credenciales y token OAuth exclusivos para el nuevo proyecto en app/
CREDENTIALS_DIR = APP_DIR / "credentials"
CREDENTIALS_FILE = CREDENTIALS_DIR / "credentials.json"
FALLBACK_CREDENTIALS_FILE = PROJECT_ROOT / "credentials" / "credentials.json"
TOKEN_FILE = CREDENTIALS_DIR / "token.json"

# Carpeta donde se guardan las exportaciones de exploracion (ignorada por Git)
EXPORTS_DIR = APP_DIR / "exports"

# Persistencia local SQLite (Fase 5, carpeta ignorada por Git)
DATA_DIR = APP_DIR / "data"
DB_FILE = DATA_DIR / "fintrack.db"
PARSER_VERSION = "4.7.5"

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

# Parametros de API local FastAPI (Fase 7)
API_HOST = "127.0.0.1"
API_PORT = 8000
FRONTEND_ORIGIN = "http://localhost:5173"
API_ALLOWED_HOSTS = ["localhost", "127.0.0.1"]
LOCAL_API_TOKEN_FILE = DATA_DIR / ".local_api_token"
GMAIL_LABELS_CACHE_TTL_SECONDS = 120
API_MAX_PAGE_LIMIT = 200


def resolve_credentials_file() -> Path | None:
    """Devuelve la ruta de credentials.json disponible (prioriza app/credentials/)."""
    if CREDENTIALS_FILE.exists():
        return CREDENTIALS_FILE
    if FALLBACK_CREDENTIALS_FILE.exists():
        return FALLBACK_CREDENTIALS_FILE
    return None
