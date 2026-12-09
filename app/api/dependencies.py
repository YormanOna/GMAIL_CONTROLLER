"""Contenedor e inyeccion de dependencias para los routers FastAPI (Fase 7)."""

from dataclasses import dataclass
import hashlib
import hmac
import threading
import time
from typing import Any, Callable
from urllib.parse import urlparse

from fastapi import Request

from api.config import APISettings
from api.errors import APIError
from banks import BankRegistry
from services.gmail_service import GmailService
from storage.database import SQLiteDatabase
from storage.repositories.account_repo import AccountRepository, GmailAccountRecord

SPA_SESSION_COOKIE = "fintrack_spa_session"


def compute_spa_cookie_value(local_token: str) -> str:
    """Deriva un token firmado HMAC para la cookie HttpOnly SameSite=Strict del mismo origen."""
    return hmac.new(
        local_token.encode("utf-8"),
        b"fintrack-same-origin-spa",
        hashlib.sha256,
    ).hexdigest()


def _extract_request_origin(request: Request) -> str | None:
    origin = request.headers.get("Origin", "").strip()
    if origin:
        return origin.rstrip("/")
    referer = request.headers.get("Referer", "").strip()
    if referer:
        parsed = urlparse(referer)
        if parsed.scheme and parsed.netloc:
            return f"{parsed.scheme}://{parsed.netloc}"
    return None


def _is_same_origin_browser_request(request: Request, container: "APIContainer") -> bool:
    req_origin = _extract_request_origin(request)
    if req_origin is None:
        return True
    expected_self = f"{request.url.scheme}://{request.url.netloc}".rstrip("/")
    if req_origin == expected_self:
        return True
    return req_origin in {o.rstrip("/") for o in container.settings.cors_origins}


@dataclass
class LabelsCacheEntry:
    account_email: str
    labels: list[dict[str, Any]]
    fetched_at_monotonic: float


class APIContainer:
    """Agrupa recursos compartidos thread-safe de la API."""

    def __init__(
        self,
        *,
        db: SQLiteDatabase,
        registry: BankRegistry,
        settings: APISettings,
        gmail_factory: Callable[[], GmailService] | None = None,
    ) -> None:
        self.db = db
        self.registry = registry
        self.settings = settings
        self.gmail_factory = gmail_factory or GmailService
        self.interrupted_jobs_recovered = 0
        self.job_manager: Any = None

        self._lock = threading.Lock()
        self._labels_cache: dict[str, LabelsCacheEntry] = {}
        self._oauth_states: dict[str, dict[str, Any]] = {}
        self._oauth_bg_status: dict[str, Any] = {"state": "IDLE", "detail": ""}

    def new_gmail_client(self) -> GmailService:
        """Crea una instancia aislada por peticion/hilo (httplib2 no es thread-safe)."""
        return self.gmail_factory()

    def get_cached_labels(self, account_email: str) -> list[dict[str, Any]] | None:
        key = account_email.strip().lower()
        with self._lock:
            entry = self._labels_cache.get(key)
            if entry is None:
                return None
            if (time.monotonic() - entry.fetched_at_monotonic) > self.settings.labels_cache_ttl_seconds:
                self._labels_cache.pop(key, None)
                return None
            return list(entry.labels)

    def set_cached_labels(self, account_email: str, labels: list[dict[str, Any]]) -> None:
        key = account_email.strip().lower()
        with self._lock:
            self._labels_cache[key] = LabelsCacheEntry(
                account_email=key,
                labels=list(labels),
                fetched_at_monotonic=time.monotonic(),
            )

    def invalidate_labels_cache(self, account_email: str | None = None) -> None:
        with self._lock:
            if account_email is None:
                self._labels_cache.clear()
            else:
                self._labels_cache.pop(account_email.strip().lower(), None)

    def save_oauth_state(self, state: str, payload: dict[str, Any]) -> None:
        now = time.monotonic()
        with self._lock:
            expired = [k for k, v in self._oauth_states.items() if now - v["created_at"] > 600]
            for k in expired:
                self._oauth_states.pop(k, None)
            self._oauth_states[state] = {**payload, "created_at": now}

    def consume_oauth_state(self, state: str) -> dict[str, Any] | None:
        now = time.monotonic()
        with self._lock:
            data = self._oauth_states.pop(state, None)
            if data is None or (now - data["created_at"] > 600):
                return None
            return data

    def get_oauth_bg_state(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._oauth_bg_status)

    def set_oauth_bg_state(self, state: str, detail: str = "") -> None:
        with self._lock:
            self._oauth_bg_status = {"state": state, "detail": detail}


def get_container(request: Request) -> APIContainer:
    return request.app.state.container


def verify_local_token(request: Request) -> None:
    """Exige `X-Local-Token` valido o cookie HttpOnly SameSite=Strict de mismo origen en escrituras."""
    container = get_container(request)
    expected = container.settings.local_token
    provided = request.headers.get("X-Local-Token", "").strip()
    if provided and expected and hmac.compare_digest(provided, expected):
        return

    if container.settings.static_dir is not None and expected:
        cookie_val = request.cookies.get(SPA_SESSION_COOKIE, "").strip()
        expected_cookie = compute_spa_cookie_value(expected)
        if (
            cookie_val
            and hmac.compare_digest(cookie_val, expected_cookie)
            and _is_same_origin_browser_request(request, container)
        ):
            return

    raise APIError(
        401,
        "UNAUTHORIZED",
        "Se requiere una cabecera X-Local-Token valida o sesion del mismo origen.",
    )


def resolve_account(
    container: APIContainer,
    account_email: str | None = None,
) -> GmailAccountRecord:
    """Resuelve la cuenta Gmail activa desde SQLite o lanza NOT_FOUND."""
    acc_repo = AccountRepository(container.db)
    if account_email and account_email.strip():
        found = acc_repo.get_gmail_account_by_email(account_email)
        if found is None:
            raise APIError(
                404,
                "NOT_FOUND",
                f"La cuenta '{account_email}' no esta registrada localmente.",
            )
        return found

    accounts = acc_repo.list_gmail_accounts()
    if not accounts:
        raise APIError(
            404,
            "NOT_FOUND",
            "No hay cuentas Gmail registradas en la base SQLite local.",
        )
    return accounts[0]
