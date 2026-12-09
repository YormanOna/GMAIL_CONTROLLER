
import base64
from dataclasses import dataclass
import hashlib
import json
import os
import random
import re
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import httplib2
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_httplib2 import AuthorizedHttp
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from config.settings import (
    CREDENTIALS_FILE,
    DEFAULT_SAMPLE_MESSAGES,
    EXPORTS_DIR,
    GMAIL_REQUEST_TIMEOUT_SECONDS,
    GMAIL_RETRY_BASE_SECONDS,
    GMAIL_RETRY_MAX_ATTEMPTS,
    SCOPES,
    TOKEN_FILE,
    resolve_credentials_file,
    resolve_token_file,
)

_TRANSIENT_HTTP_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
_GMAIL_QUOTA_ERROR_MARKERS = (
    "ratelimitexceeded",
    "userratelimitexceeded",
    "quota exceeded",
    "total query cost",
    "units per minute",
)
_BATCH_HTTP_CHUNK_SIZE = 10
_BATCH_CHUNK_PAUSE_SECONDS = 0.35


class GmailTransientError(Exception):
    """Error transitorio de red o servidor Gmail (5xx) tras agotar reintentos."""


class GmailRateLimitError(GmailTransientError):
    """Limite de tasa de Gmail (HTTP 429) tras agotar reintentos."""


class GmailAuthExpiredError(Exception):
    """Token OAuth faltante, revocado o expirado (HTTP 401 / RefreshError)."""


@dataclass(frozen=True)
class GmailMessagePage:
    """Pagina individual de referencias de mensajes devuelta por Gmail API."""

    messages: tuple[dict[str, Any], ...]
    next_page_token: str | None
    result_size_estimate: int = 0


@dataclass(frozen=True)
class GmailHistoryDelta:
    """Resultado de consultar cambios incrementales (`users.history.list`) en Gmail."""

    added_message_ids: tuple[str, ...]
    latest_history_id: str | None
    history_expired: bool = False
    pages_fetched: int = 0


def _extract_http_status(exc: Exception) -> int | None:
    resp = getattr(exc, "resp", None)
    status = getattr(resp, "status", None) if resp is not None else None
    if status is None:
        status = getattr(exc, "status_code", None)
    try:
        return int(status) if status is not None else None
    except (TypeError, ValueError):
        return None


def _is_rate_limit_exception(exc: Exception) -> bool:
    status = _extract_http_status(exc)
    if status == 429:
        return True
    if status == 403:
        details = getattr(exc, "error_details", "") or ""
        content = getattr(exc, "content", b"")
        if isinstance(content, bytes):
            content_text = content.decode("utf-8", errors="ignore")
        else:
            content_text = str(content or "")
        haystack = f"{exc} {details} {content_text}".casefold()
        return any(marker in haystack for marker in _GMAIL_QUOTA_ERROR_MARKERS)
    return False


def _is_transient_exception(exc: Exception) -> bool:
    if isinstance(exc, (TimeoutError, httplib2.HttpLib2Error, ConnectionError)):
        return True
    if _is_rate_limit_exception(exc):
        return True
    status = _extract_http_status(exc)
    if status is not None and status in _TRANSIENT_HTTP_STATUS_CODES:
        return True
    return False


def _decode_base64url(data: str | None) -> str:
    """Decodifica texto base64url proveniente de Gmail API de forma segura."""
    if not data:
        return ""
    padding = "=" * (-len(data) % 4)
    raw = base64.urlsafe_b64decode(data + padding)
    return raw.decode("utf-8", errors="replace")


def _slugify(value: str) -> str:
    """Convierte un nombre de etiqueta en un nombre de archivo seguro."""
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", value.strip())
    cleaned = cleaned.strip("_").lower()
    return cleaned or "etiqueta"


def _extract_payload_info(payload: dict[str, Any]) -> dict[str, Any]:
    """Recorre recursivamente el payload MIME para documentar estructura y cuerpos."""
    plain_parts: list[str] = []
    html_parts: list[str] = []

    def walk(part: dict[str, Any]) -> dict[str, Any]:
        mime_type = part.get("mimeType", "")
        filename = part.get("filename", "")
        body = part.get("body", {}) or {}
        size = body.get("size", 0)
        data = body.get("data")

        if data:
            if mime_type == "text/plain":
                plain_parts.append(_decode_base64url(data))
            elif mime_type == "text/html":
                html_parts.append(_decode_base64url(data))

        subparts = [walk(child) for child in part.get("parts", []) or []]
        node: dict[str, Any] = {
            "mime_type": mime_type,
            "size": size,
        }
        if filename:
            node["filename"] = filename
        if subparts:
            node["parts"] = subparts
        return node

    structure = walk(payload or {})
    return {
        "structure": structure,
        "body_plain": "\n".join(plain_parts).strip(),
        "body_html": "\n".join(html_parts).strip(),
    }


class GmailService:
    """Cliente limpio de solo lectura para autenticacion, exploracion y sincronizacion Gmail."""

    def __init__(
        self,
        *,
        max_retries: int = GMAIL_RETRY_MAX_ATTEMPTS,
        retry_base_seconds: float = GMAIL_RETRY_BASE_SECONDS,
        sleep_fn: Callable[[float], None] | None = None,
    ) -> None:
        self.service = None
        self.credentials_path: Path | None = None
        self.max_retries = max(0, int(max_retries))
        self.retry_base_seconds = max(0.0, float(retry_base_seconds))
        self._sleep = sleep_fn or time.sleep

    def _execute_callable_with_retry(self, fn: Callable[[], Any]) -> Any:
        """Ejecuta una operacion contra Gmail API con backoff acotado ante 429/403-quota/5xx."""
        attempt = 0
        while True:
            try:
                return fn()
            except RefreshError as exc:
                raise GmailAuthExpiredError(
                    "La sesion de Google expiro o fue revocada; se requiere volver a autorizar."
                ) from exc
            except Exception as exc:
                if _extract_http_status(exc) == 401:
                    raise GmailAuthExpiredError(
                        "Token OAuth invalido o expirado (HTTP 401); se requiere volver a autorizar."
                    ) from exc
                if not _is_transient_exception(exc):
                    raise
                is_rate_limit = _is_rate_limit_exception(exc)
                if attempt >= self.max_retries:
                    if is_rate_limit:
                        raise GmailRateLimitError(
                            f"Limite de tasa o cuota de Gmail tras {attempt + 1} intento(s)."
                        ) from exc
                    raise GmailTransientError(
                        f"Gmail API no respondio tras {attempt + 1} intento(s): {type(exc).__name__}"
                    ) from exc
                base = max(self.retry_base_seconds, 2.0) if (is_rate_limit and self.retry_base_seconds > 0) else self.retry_base_seconds
                delay = base * (2 ** attempt)
                jitter = random.uniform(0.0, delay * 0.25) if delay > 0 else 0.0
                self._sleep(delay + jitter)
                attempt += 1

    def _execute_with_retry(self, request_factory: Callable[[], Any]) -> Any:
        """Ejecuta una solicitud de googleapiclient con backoff acotado ante errores transitorios."""
        return self._execute_callable_with_retry(lambda: request_factory().execute())

    def check_credentials_file(self) -> tuple[bool, Path | None, str]:
        """Verifica si existe un archivo credentials.json valido."""
        path = resolve_credentials_file()
        if path is None:
            return False, None, (
                f"No se encontro credentials.json en {CREDENTIALS_FILE} "
                "ni en la carpeta credentials/ de la raiz."
            )
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as error:
            return False, path, f"El archivo {path} no contiene JSON valido: {error}"

        if not isinstance(data, dict) or ("installed" not in data and "web" not in data):
            return False, path, f"El archivo {path} no tiene la estructura OAuth esperada ('installed' o 'web')."

        self.credentials_path = path
        return True, path, "Credenciales OAuth validas."

    def has_saved_token(self) -> bool:
        """Indica si ya existe un token guardado en disco o via FINTRACK_TOKEN_JSON."""
        return resolve_token_file().exists()

    def _build_credentials_client(self, credentials: Credentials) -> None:
        http = AuthorizedHttp(
            credentials,
            http=httplib2.Http(timeout=GMAIL_REQUEST_TIMEOUT_SECONDS),
        )
        self.service = build("gmail", "v1", http=http)

    def inspect_auth_status(self, *, initialize_client: bool = False) -> dict[str, Any]:
        """Verifica token guardado y refresh silencioso; NUNCA abre navegador ni llama a run_local_server."""
        ok, cred_path, message = self.check_credentials_file()
        has_token = self.has_saved_token()
        if not ok or cred_path is None:
            return {
                "has_credentials_file": False,
                "has_saved_token": has_token,
                "connected": False,
                "needs_reauth": True,
                "auth_source": "none",
                "detail": message,
            }
        if not has_token:
            return {
                "has_credentials_file": True,
                "has_saved_token": False,
                "connected": False,
                "needs_reauth": True,
                "auth_source": "none",
                "detail": "No hay token OAuth guardado.",
            }

        token_path = resolve_token_file()
        try:
            credentials = Credentials.from_authorized_user_file(str(token_path), SCOPES)
        except Exception:
            return {
                "has_credentials_file": True,
                "has_saved_token": True,
                "connected": False,
                "needs_reauth": True,
                "auth_source": "invalid_token",
                "detail": "El token guardado no pudo leerse correctamente.",
            }

        auth_source = "token_guardado"
        if not credentials.valid:
            if credentials.expired and credentials.refresh_token:
                try:
                    credentials.refresh(Request())
                    self._save_token(credentials)
                    auth_source = "token_renovado"
                except RefreshError:
                    return {
                        "has_credentials_file": True,
                        "has_saved_token": True,
                        "connected": False,
                        "needs_reauth": True,
                        "auth_source": "token_revocado",
                        "detail": "El token OAuth expiro o fue revocado.",
                    }
            else:
                return {
                    "has_credentials_file": True,
                    "has_saved_token": True,
                    "connected": False,
                    "needs_reauth": True,
                    "auth_source": "token_invalido",
                    "detail": "El token guardado requiere nueva autorizacion.",
                }

        if initialize_client:
            self._build_credentials_client(credentials)

        return {
            "has_credentials_file": True,
            "has_saved_token": True,
            "connected": True,
            "needs_reauth": False,
            "auth_source": auth_source,
            "detail": "Sesion Gmail valida.",
        }

    def connect_from_saved_token(self) -> dict[str, Any]:
        """Inicializa el cliente Gmail unicamente desde token guardado/renovado (nunca interactivo)."""
        status = self.inspect_auth_status(initialize_client=True)
        if not status["connected"]:
            raise GmailAuthExpiredError(status["detail"])
        return status

    def supports_web_redirect(self, redirect_uri: str) -> bool:
        """Indica si credentials.json admite redirect_uri web/loopback sin bloquear en run_local_server."""
        ok, cred_path, _ = self.check_credentials_file()
        if not ok or cred_path is None:
            return False
        data = json.loads(cred_path.read_text(encoding="utf-8"))
        if "web" in data:
            redirects = data["web"].get("redirect_uris") or []
            return redirect_uri in redirects
        # Clientes tipo "installed" (Desktop) admiten callbacks loopback locales en Google OAuth
        return redirect_uri.startswith(("http://127.0.0.1:", "http://localhost:"))

    def create_web_auth_session(self, redirect_uri: str, *, state: str | None = None) -> dict[str, str]:
        """Genera URL OAuth con PKCE y parametro `state` anti-CSRF sin bloquear el servidor."""
        ok, cred_path, message = self.check_credentials_file()
        if not ok or cred_path is None:
            raise FileNotFoundError(message)

        resolved_state = state or secrets.token_urlsafe(24)
        code_verifier = secrets.token_urlsafe(64)
        digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
        code_challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")

        flow = InstalledAppFlow.from_client_secrets_file(
            str(cred_path),
            SCOPES,
            redirect_uri=redirect_uri,
        )
        flow.code_verifier = code_verifier
        authorization_url, returned_state = flow.authorization_url(
            access_type="offline",
            include_granted_scopes="true",
            prompt="consent",
            state=resolved_state,
            code_challenge=code_challenge,
            code_challenge_method="S256",
        )
        return {
            "authorization_url": str(authorization_url),
            "state": str(returned_state),
            "redirect_uri": redirect_uri,
            "code_verifier": code_verifier,
        }

    def exchange_web_auth_code(
        self,
        *,
        code: str,
        redirect_uri: str,
        code_verifier: str,
    ) -> dict[str, Any]:
        """Intercambia el codigo OAuth en callback, guarda token 0o600 y devuelve perfil basico."""
        ok, cred_path, message = self.check_credentials_file()
        if not ok or cred_path is None:
            raise FileNotFoundError(message)

        flow = InstalledAppFlow.from_client_secrets_file(
            str(cred_path),
            SCOPES,
            redirect_uri=redirect_uri,
        )
        flow.code_verifier = code_verifier
        flow.fetch_token(code=code)
        credentials = flow.credentials
        self._save_token(credentials)
        self._build_credentials_client(credentials)
        profile = self.get_profile()
        return {
            "connected": True,
            "account_email": str(profile.get("emailAddress") or "").strip().lower(),
            "auth_source": "oauth_callback",
        }

    def connect(self, force_reauth: bool = False) -> dict[str, Any]:
        """Autentica con Gmail (solo lectura) e inicializa el cliente de la API."""
        ok, cred_path, message = self.check_credentials_file()
        if not ok or cred_path is None:
            raise FileNotFoundError(message)

        credentials: Credentials | None = None
        auth_source = "oauth_nuevo"

        token_path = resolve_token_file()
        if not force_reauth and token_path.exists():
            credentials = Credentials.from_authorized_user_file(str(token_path), SCOPES)
            auth_source = "token_guardado"

        if not credentials or not credentials.valid:
            if credentials and credentials.expired and credentials.refresh_token:
                try:
                    credentials.refresh(Request())
                    auth_source = "token_renovado"
                except RefreshError:
                    credentials = None

            if not credentials or not credentials.valid:
                flow = InstalledAppFlow.from_client_secrets_file(str(cred_path), SCOPES)
                credentials = flow.run_local_server(port=0)
                auth_source = "oauth_navegador"

            self._save_token(credentials)

        http = AuthorizedHttp(
            credentials,
            http=httplib2.Http(timeout=GMAIL_REQUEST_TIMEOUT_SECONDS),
        )
        self.service = build("gmail", "v1", http=http)

        return {
            "credentials_path": str(cred_path),
            "token_path": str(resolve_token_file()),
            "auth_source": auth_source,
        }

    def _save_token(self, credentials: Credentials) -> None:
        token_path = resolve_token_file()
        token_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(token_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as token_file:
            os.fchmod(token_file.fileno(), 0o600)
            token_file.write(credentials.to_json())

    def _require_service(self) -> None:
        if self.service is None:
            raise RuntimeError("El servicio Gmail no esta inicializado. Ejecuta connect() primero.")

    def get_profile(self) -> dict[str, Any]:
        """Obtiene el perfil basico de la cuenta autenticada."""
        self._require_service()
        return self._execute_with_retry(lambda: self.service.users().getProfile(userId="me"))

    def get_labels(self, include_system: bool = False, include_details: bool = True) -> list[dict[str, Any]]:
        """Recupera las etiquetas de la cuenta (por defecto solo personalizadas)."""
        self._require_service()
        response = self._execute_with_retry(lambda: self.service.users().labels().list(userId="me"))
        raw_labels = response.get("labels", [])

        filtered = [
            label for label in raw_labels
            if include_system or label.get("type") == "user"
        ]
        filtered.sort(key=lambda item: item.get("name", "").casefold())

        if not include_details:
            return filtered

        detailed: list[dict[str, Any]] = []
        for label in filtered:
            detail = self.get_label_detail(label["id"])
            detailed.append(detail)
        return detailed

    def get_label_detail(self, label_id: str) -> dict[str, Any]:
        """Obtiene la informacion detallada de una etiqueta especifica."""
        self._require_service()
        raw = self._execute_with_retry(lambda: self.service.users().labels().get(userId="me", id=label_id))
        return {
            "id": raw.get("id"),
            "name": raw.get("name"),
            "type": raw.get("type"),
            "messages_total": raw.get("messagesTotal", 0),
            "messages_unread": raw.get("messagesUnread", 0),
            "threads_total": raw.get("threadsTotal", 0),
            "threads_unread": raw.get("threadsUnread", 0),
        }

    def get_label_detail_or_none(self, label_id: str) -> dict[str, Any] | None:
        """Devuelve detalle de etiqueta o None si fue eliminada en Gmail (HTTP 404)."""
        try:
            return self.get_label_detail(label_id)
        except Exception as exc:
            if _extract_http_status(exc) == 404:
                return None
            raise

    def list_messages_page(
        self,
        label_id: str,
        *,
        max_results: int = DEFAULT_SAMPLE_MESSAGES,
        page_token: str | None = None,
        query: str | None = None,
    ) -> GmailMessagePage:
        """Consulta una pagina individual de referencias `{id, threadId}` en Gmail."""
        self._require_service()
        if max_results <= 0:
            raise ValueError("max_results debe ser un entero positivo.")

        page_size = min(int(max_results), 500)
        params: dict[str, Any] = {
            "userId": "me",
            "labelIds": [label_id],
            "maxResults": page_size,
        }
        if page_token:
            params["pageToken"] = page_token
        if query:
            params["q"] = query

        response = self._execute_with_retry(lambda: self.service.users().messages().list(**params))
        batch = tuple(response.get("messages", []) or [])
        next_token = response.get("nextPageToken") or None
        estimate = int(response.get("resultSizeEstimate", 0) or 0)
        return GmailMessagePage(
            messages=batch,
            next_page_token=next_token,
            result_size_estimate=estimate,
        )

    def list_messages_by_label(
        self,
        label_id: str,
        max_results: int = DEFAULT_SAMPLE_MESSAGES,
        *,
        page_token: str | None = None,
        query: str | None = None,
    ) -> list[dict[str, Any]]:
        """Lista hasta max_results identificadores de mensajes usando paginacion de Gmail."""
        self._require_service()
        if max_results <= 0:
            raise ValueError("max_results debe ser un entero positivo.")

        collected: list[dict[str, Any]] = []
        current_token = page_token
        seen_tokens: set[str] = set()

        while len(collected) < max_results:
            remaining = max_results - len(collected)
            page = self.list_messages_page(
                label_id,
                max_results=remaining,
                page_token=current_token,
                query=query,
            )
            if not page.messages:
                break
            collected.extend(page.messages)

            if not page.next_page_token or page.next_page_token in seen_tokens:
                break
            seen_tokens.add(page.next_page_token)
            current_token = page.next_page_token

        return collected[:max_results]

    def list_history(
        self,
        start_history_id: str,
        *,
        label_id: str | None = None,
        history_types: tuple[str, ...] = ("messageAdded", "labelAdded"),
        page_token: str | None = None,
        max_results: int = 500,
    ) -> GmailHistoryDelta:
        """Consulta cambios incrementales desde `start_history_id` manejando expiracion (404)."""
        self._require_service()
        start_id = str(start_history_id or "").strip()
        if not start_id:
            raise ValueError("start_history_id no puede estar vacio.")

        added_ids: list[str] = []
        seen_ids: set[str] = set()
        seen_tokens: set[str] = set()
        current_token = page_token
        latest_history_id: str | None = start_id
        pages_fetched = 0

        while True:
            params: dict[str, Any] = {
                "userId": "me",
                "startHistoryId": start_id,
                "maxResults": min(max(1, int(max_results)), 500),
            }
            if label_id:
                params["labelId"] = label_id
            if history_types:
                params["historyTypes"] = list(history_types)
            if current_token:
                params["pageToken"] = current_token

            try:
                response = self._execute_with_retry(
                    lambda p=params: self.service.users().history().list(**p)
                )
            except Exception as exc:
                if _extract_http_status(exc) == 404:
                    return GmailHistoryDelta(
                        added_message_ids=(),
                        latest_history_id=None,
                        history_expired=True,
                        pages_fetched=pages_fetched,
                    )
                raise

            pages_fetched += 1
            if response.get("historyId"):
                latest_history_id = str(response["historyId"])

            for record in response.get("history", []) or []:
                for item in record.get("messagesAdded", []) or []:
                    msg = item.get("message") or {}
                    mid = str(msg.get("id") or "").strip()
                    msg_labels = msg.get("labelIds")
                    if label_id and isinstance(msg_labels, list) and label_id not in msg_labels:
                        continue
                    if mid and mid not in seen_ids:
                        seen_ids.add(mid)
                        added_ids.append(mid)

                for item in record.get("labelsAdded", []) or []:
                    msg = item.get("message") or {}
                    mid = str(msg.get("id") or "").strip()
                    added_lbls = item.get("labelIds")
                    if label_id and isinstance(added_lbls, list) and label_id not in added_lbls:
                        continue
                    if mid and mid not in seen_ids:
                        seen_ids.add(mid)
                        added_ids.append(mid)

            next_token = response.get("nextPageToken") or None
            if not next_token or next_token in seen_tokens:
                break
            seen_tokens.add(next_token)
            current_token = next_token

        return GmailHistoryDelta(
            added_message_ids=tuple(added_ids),
            latest_history_id=latest_history_id,
            history_expired=False,
            pages_fetched=pages_fetched,
        )

    def get_message_structure(self, message_id: str) -> dict[str, Any]:
        """Recupera un mensaje completo y extrae su estructura normalizada para inspeccion."""
        self._require_service()
        raw = self._execute_with_retry(
            lambda: self.service.users().messages().get(userId="me", id=message_id, format="full")
        )
        payload = raw.get("payload", {}) or {}
        headers_list = payload.get("headers", []) or []
        headers_map = {
            h.get("name", "").lower(): h.get("value", "")
            for h in headers_list
            if h.get("name")
        }

        payload_info = _extract_payload_info(payload)

        return {
            "id": raw.get("id"),
            "thread_id": raw.get("threadId"),
            "internal_date": raw.get("internalDate"),
            "size_estimate": raw.get("sizeEstimate"),
            "label_ids": raw.get("labelIds", []),
            "snippet": raw.get("snippet", ""),
            "headers": {
                "from": headers_map.get("from", ""),
                "to": headers_map.get("to", ""),
                "subject": headers_map.get("subject", ""),
                "date": headers_map.get("date", ""),
                "content_type": headers_map.get("content-type", ""),
            },
            "payload_structure": payload_info["structure"],
            "body_plain": payload_info["body_plain"],
            "body_html": payload_info["body_html"],
        }

    def get_message_raw(self, message_id: str) -> dict[str, Any]:
        """Recupera el mensaje completo en formato RAW (RFC822 en Base64 URL-safe)."""
        self._require_service()
        raw = self._execute_with_retry(
            lambda: self.service.users().messages().get(userId="me", id=message_id, format="raw")
        )
        return {
            "id": raw.get("id"),
            "threadId": raw.get("threadId"),
            "labelIds": raw.get("labelIds", []),
            "snippet": raw.get("snippet", ""),
            "historyId": raw.get("historyId"),
            "internalDate": raw.get("internalDate"),
            "sizeEstimate": raw.get("sizeEstimate"),
            "raw": raw.get("raw", ""),
        }

    def get_messages_raw_batch(self, message_ids: list[str] | tuple[str, ...]) -> list[dict[str, Any]]:
        """Descarga lotes de mensajes RAW mediante HTTP batch con respaldo de reintento individual."""
        ids = [str(mid).strip() for mid in message_ids if str(mid or "").strip()]
        if not ids:
            return []

        batch_factory = (
            getattr(self.service, "new_batch_http_request", None)
            if self.service is not None
            else None
        )
        if not callable(batch_factory):
            return [self.get_message_raw(mid) for mid in ids]

        self._require_service()

        results_by_id: dict[str, dict[str, Any]] = {}
        retry_ids: list[str] = []

        for offset in range(0, len(ids), _BATCH_HTTP_CHUNK_SIZE):
            if offset > 0 and self.retry_base_seconds > 0:
                self._sleep(_BATCH_CHUNK_PAUSE_SECONDS)

            chunk = ids[offset:offset + _BATCH_HTTP_CHUNK_SIZE]
            batch = batch_factory()

            def _make_callback(target_id: str):
                def _cb(request_id, response, exception):
                    if exception is not None:
                        if _extract_http_status(exception) == 401:
                            raise GmailAuthExpiredError(
                                "Token OAuth invalido o expirado durante descarga por lote."
                            ) from exception
                        retry_ids.append(target_id)
                        return
                    if isinstance(response, dict):
                        results_by_id[target_id] = {
                            "id": response.get("id"),
                            "threadId": response.get("threadId"),
                            "labelIds": response.get("labelIds", []),
                            "snippet": response.get("snippet", ""),
                            "historyId": response.get("historyId"),
                            "internalDate": response.get("internalDate"),
                            "sizeEstimate": response.get("sizeEstimate"),
                            "raw": response.get("raw", ""),
                        }

                return _cb

            for mid in chunk:
                req = self.service.users().messages().get(userId="me", id=mid, format="raw")
                batch.add(req, callback=_make_callback(mid), request_id=mid)
            self._execute_callable_with_retry(batch.execute)

        for idx, mid in enumerate(retry_ids):
            if mid not in results_by_id:
                if idx > 0 and self.retry_base_seconds > 0:
                    self._sleep(0.25)
                results_by_id[mid] = self.get_message_raw(mid)

        return [results_by_id[mid] for mid in ids if mid in results_by_id]

    def export_raw_messages(
        self,
        *,
        account_email: str,
        label_info: dict[str, Any],
        raw_messages: list[dict[str, Any]],
        output_dir: Path | None = None,
        custom_filename: str | None = None,
    ) -> Path:
        """Guarda mensajes RAW completos en JSON para pruebas locales sin reconsultar Gmail."""
        target_dir = output_dir or EXPORTS_DIR
        target_dir.mkdir(parents=True, exist_ok=True)

        if custom_filename:
            file_path = target_dir / custom_filename
        else:
            slug = _slugify(label_info.get("name") or label_info.get("id") or "etiqueta")
            file_path = target_dir / f"raw_{slug}.json"

        document = {
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "format": "raw",
            "account_email": account_email,
            "label": label_info,
            "total_exported": len(raw_messages),
            "messages": raw_messages,
        }
        file_path.write_text(
            json.dumps(document, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return file_path

    def export_label_messages(
        self,
        *,
        account_email: str,
        label_info: dict[str, Any],
        messages: list[dict[str, Any]],
        output_dir: Path | None = None,
    ) -> Path:
        """Guarda en JSON la informacion de la etiqueta y la estructura de sus mensajes."""
        target_dir = output_dir or EXPORTS_DIR
        target_dir.mkdir(parents=True, exist_ok=True)

        slug = _slugify(label_info.get("name") or label_info.get("id") or "etiqueta")
        file_path = target_dir / f"mensajes_{slug}.json"

        document = {
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "account_email": account_email,
            "label": label_info,
            "total_exported": len(messages),
            "messages": messages,
        }
        file_path.write_text(
            json.dumps(document, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return file_path
