"""Formato de error unificado y manejadores globales para FastAPI (Fase 7.1)."""

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from services.gmail_service import (
    GmailAuthExpiredError,
    GmailRateLimitError,
    GmailTransientError,
    _extract_http_status,
)
from storage.repositories.account_repo import BankAssociationConflictError
from storage.sanitizer import TextSanitizer

_SANITIZER = TextSanitizer()


class APIError(Exception):
    """Excepcion de dominio/API serializada bajo `{ "error": { code, message, details } }`."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = int(status_code)
        self.code = str(code)
        self.message = _SANITIZER.sanitize_text(message, is_security_context=True) or "Error de API."
        self.details = details or {}
        self.headers = headers or {}


def error_response(
    status_code: int,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    safe_msg = _SANITIZER.sanitize_text(message, is_security_context=True) or "Error en la solicitud."
    return JSONResponse(
        status_code=status_code,
        headers=headers or {},
        content={
            "error": {
                "code": code,
                "message": safe_msg,
                "details": details or {},
            }
        },
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Registra manejadores globales para garantizar el contrato unico de error."""

    @app.exception_handler(APIError)
    async def _handle_api_error(_: Request, exc: APIError) -> JSONResponse:
        return error_response(
            exc.status_code,
            exc.code,
            exc.message,
            exc.details,
            headers=exc.headers,
        )

    @app.exception_handler(RequestValidationError)
    async def _handle_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        issues = [
            {
                "loc": [str(part) for part in err.get("loc", ())],
                "msg": str(err.get("msg", "")),
                "type": str(err.get("type", "")),
            }
            for err in exc.errors()
        ]
        return error_response(
            422,
            "VALIDATION_ERROR",
            "Los datos enviados no cumplen la validacion del esquema.",
            {"issues": issues},
        )

    @app.exception_handler(GmailAuthExpiredError)
    async def _handle_gmail_auth_expired(_: Request, exc: GmailAuthExpiredError) -> JSONResponse:
        return error_response(401, "TOKEN_EXPIRED", str(exc))

    @app.exception_handler(GmailRateLimitError)
    async def _handle_gmail_rate_limit(_: Request, exc: GmailRateLimitError) -> JSONResponse:
        return error_response(429, "GMAIL_RATE_LIMITED", str(exc))

    @app.exception_handler(GmailTransientError)
    async def _handle_gmail_unavailable(_: Request, exc: GmailTransientError) -> JSONResponse:
        return error_response(503, "GMAIL_UNAVAILABLE", str(exc))

    @app.exception_handler(BankAssociationConflictError)
    async def _handle_bank_conflict(_: Request, exc: BankAssociationConflictError) -> JSONResponse:
        return error_response(409, "BANK_REASSIGNMENT_BLOCKED", str(exc))

    @app.exception_handler(ValueError)
    async def _handle_value_error(_: Request, exc: ValueError) -> JSONResponse:
        return error_response(422, "VALIDATION_ERROR", str(exc))

    @app.exception_handler(KeyError)
    async def _handle_key_error(_: Request, exc: KeyError) -> JSONResponse:
        return error_response(404, "NOT_FOUND", str(exc).strip("'\""))

    @app.exception_handler(StarletteHTTPException)
    async def _handle_http_exception(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        if exc.status_code == 404:
            code = "NOT_FOUND"
        elif exc.status_code == 400:
            code = "VALIDATION_ERROR"
        else:
            code = f"HTTP_{exc.status_code}"
        return error_response(exc.status_code, code, str(exc.detail))

    @app.exception_handler(Exception)
    async def _handle_unexpected(_: Request, exc: Exception) -> JSONResponse:
        status = _extract_http_status(exc)
        if status == 401:
            return error_response(401, "TOKEN_EXPIRED", "La sesion con Google expiro o fue revocada.")
        if status == 429:
            return error_response(429, "GMAIL_RATE_LIMITED", "Gmail limito temporalmente las solicitudes.")
        if status in {500, 502, 503, 504}:
            return error_response(503, "GMAIL_UNAVAILABLE", "Gmail no esta disponible temporalmente.")
        return error_response(
            500,
            "INTERNAL_ERROR",
            "Ocurrio un error interno inesperado al procesar la solicitud.",
        )
