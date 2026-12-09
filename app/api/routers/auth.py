"""Endpoints de autenticacion OAuth con Google (no bloqueantes)."""

import threading

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse

from api.dependencies import APIContainer, get_container, verify_local_token
from api.errors import APIError
from api.schemas import AuthConnectResponse, AuthStartResponse, AuthStatusResponse
from storage.repositories.account_repo import AccountRepository

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _start_local_oauth_thread(container: APIContainer, *, force_reauth: bool = True) -> None:
    current = container.get_oauth_bg_state()
    if current.get("state") == "PENDING":
        return

    container.set_oauth_bg_state("PENDING", "Esperando autorizacion en navegador local.")

    def _worker() -> None:
        gmail = container.new_gmail_client()
        try:
            gmail.connect(force_reauth=force_reauth)
            profile = gmail.get_profile()
            email = str(profile.get("emailAddress") or "").strip().lower()
            if email:
                AccountRepository(container.db).get_or_create_gmail_account(email)
            container.invalidate_labels_cache()
            container.set_oauth_bg_state("COMPLETED", "Autorizacion OAuth completada.")
        except Exception as exc:
            container.set_oauth_bg_state("FAILED", f"Error OAuth: {type(exc).__name__}")

    thread = threading.Thread(target=_worker, name="fintrack-oauth-local", daemon=True)
    thread.start()


@router.get("/status", response_model=AuthStatusResponse)
def auth_status(container: APIContainer = Depends(get_container)) -> AuthStatusResponse:
    """Verifica token guardado y refresh silencioso; nunca llama a run_local_server."""
    gmail = container.new_gmail_client()
    status = gmail.inspect_auth_status(initialize_client=False)
    accounts = AccountRepository(container.db).list_gmail_accounts()
    account_email = accounts[0].email_address if accounts else None

    if status["connected"] and account_email is None:
        # Solo consulta get_profile una unica vez si la BD aun no registra la cuenta
        gmail.connect_from_saved_token()
        profile = gmail.get_profile()
        resolved = str(profile.get("emailAddress") or "").strip().lower()
        if resolved:
            acc = AccountRepository(container.db).get_or_create_gmail_account(resolved)
            account_email = acc.email_address

    bg = container.get_oauth_bg_state()
    return AuthStatusResponse(
        has_credentials_file=bool(status["has_credentials_file"]),
        has_saved_token=bool(status["has_saved_token"]),
        connected=bool(status["connected"]),
        needs_reauth=bool(status["needs_reauth"]),
        account_email=account_email,
        auth_source=str(status["auth_source"]),
        oauth_flow_state=str(bg.get("state", "IDLE")),
        detail=str(status["detail"]),
    )


def _resolve_frontend_root(container: APIContainer) -> str:
    if container.settings.static_dir is not None and not container.settings.explicit_frontend_origin:
        return ""
    return container.settings.frontend_origin.rstrip("/")


@router.get("/start", response_model=AuthStartResponse)
def auth_start(
    request: Request,
    redirect: bool = Query(default=False),
    mode: str = Query(default="web", pattern="^(web|local_server)$"),
    container: APIContainer = Depends(get_container),
):
    """Inicia flujo OAuth web (state + PKCE) o flujo local en hilo si no hay redirect."""
    gmail = container.new_gmail_client()
    redirect_uri = str(request.url_for("auth_callback"))

    if mode == "web" and gmail.supports_web_redirect(redirect_uri):
        session = gmail.create_web_auth_session(redirect_uri)
        container.save_oauth_state(
            session["state"],
            {
                "redirect_uri": session["redirect_uri"],
                "code_verifier": session["code_verifier"],
            },
        )
        if redirect:
            return RedirectResponse(url=session["authorization_url"], status_code=302)
        return AuthStartResponse(
            mode="web_redirect",
            authorization_url=session["authorization_url"],
            state=session["state"],
            detail="Redirige al usuario a authorization_url para autorizar acceso de solo lectura.",
        )

    _start_local_oauth_thread(container, force_reauth=True)
    if redirect:
        front_root = _resolve_frontend_root(container)
        return RedirectResponse(
            url=f"{front_root}/?auth=polling",
            status_code=302,
        )
    return AuthStartResponse(
        mode="local_server_polling",
        authorization_url=None,
        state=None,
        detail="Flujo OAuth iniciado en segundo plano; consulta GET /api/auth/status hasta completar.",
    )


@router.get("/callback", name="auth_callback")
def auth_callback(
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
    response_format: str = Query(default="redirect", alias="format", pattern="^(redirect|json)$"),
    container: APIContainer = Depends(get_container),
):
    """Intercambia el codigo OAuth validando `state` anti-CSRF y redirige al frontend (?auth=ok|error)."""
    front_root = _resolve_frontend_root(container)

    if error or not code or not state:
        if response_format == "json":
            raise APIError(
                400,
                "VALIDATION_ERROR",
                "Autorizacion OAuth cancelada o parametros incompletos.",
            )
        return RedirectResponse(url=f"{front_root}/?auth=error", status_code=302)

    oauth_ctx = container.consume_oauth_state(state)
    if oauth_ctx is None:
        if response_format == "json":
            raise APIError(
                400,
                "VALIDATION_ERROR",
                "Parametro state invalido o expirado en el callback OAuth.",
            )
        return RedirectResponse(url=f"{front_root}/?auth=error", status_code=302)

    try:
        gmail = container.new_gmail_client()
        res = gmail.exchange_web_auth_code(
            code=code,
            redirect_uri=oauth_ctx["redirect_uri"],
            code_verifier=oauth_ctx["code_verifier"],
        )
        email = res.get("account_email")
        if email:
            AccountRepository(container.db).get_or_create_gmail_account(email)
        container.invalidate_labels_cache()
    except Exception:
        if response_format == "json":
            raise
        return RedirectResponse(url=f"{front_root}/?auth=error", status_code=302)

    if response_format == "json":
        return JSONResponse(status_code=200, content=res)

    return RedirectResponse(url=f"{front_root}/?auth=ok", status_code=302)


@router.post("/connect", response_model=AuthConnectResponse, dependencies=[Depends(verify_local_token)])
def auth_connect(
    force_reauth: bool = Query(default=False),
    container: APIContainer = Depends(get_container),
) -> AuthConnectResponse:
    """Conecta usando token guardado o inicia reautorizacion en hilo sin bloquear peticiones."""
    gmail = container.new_gmail_client()
    if not force_reauth:
        status = gmail.inspect_auth_status(initialize_client=True)
        if status["connected"]:
            profile = gmail.get_profile()
            email = str(profile.get("emailAddress") or "").strip().lower()
            if email:
                AccountRepository(container.db).get_or_create_gmail_account(email)
            container.invalidate_labels_cache()
            return AuthConnectResponse(
                connected=True,
                account_email=email or None,
                auth_source=str(status["auth_source"]),
                detail=str(status["detail"]),
            )

    _start_local_oauth_thread(container, force_reauth=True)
    return AuthConnectResponse(
        connected=False,
        account_email=None,
        auth_source="oauth_thread_started",
        detail="Autorizacion OAuth iniciada en segundo plano; consulta /api/auth/status.",
    )
