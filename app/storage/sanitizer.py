"""Sanitizacion de datos sensibles antes de persistir en SQLite (Fase 5.1)."""

import hashlib
import re
from typing import Any

from models.email_message import EmailMessage

SECURITY_SNIPPET_PLACEHOLDER = "[CONTENIDO DE SEGURIDAD OMITIDO]"
ID_REDACTED_PLACEHOLDER = "[ID_REDACTADA]"
OTP_REDACTED_PLACEHOLDER = "[OTP_REDACTADO]"

_OTP_CONTEXT_RE = re.compile(
    r"(?i)((?:c[oó]digo\s+(?:de\s+seguridad|temporal|otp|verificaci[oó]n)|clave\s+temporal|\botp\b)"
    r"(?:[^0-9\n<]|<[^>]+>){0,45}?)(\d{4,8})\b"
)
_OTP_STANDALONE_DIGITS_RE = re.compile(r"\b\d{4,8}\b")

_CARD_PAN_RE = re.compile(r"(?<![\d*X])([2-6]\d(?:[\s-]?\d){11,17})(?![\d*X])")

_PERSONAL_ID_RE = re.compile(
    r"(?i)((?:c[eé]dula|identificaci[oó]n(?:\s+(?:del\s+)?beneficiario)?|ruc|\bc\.?i\.?)"
    r"\b(?:[^0-9\n<]|<[^>]+>){0,60}?)"
    r"((?:\*+(?:\s|<[^>]+>)*\d{2,4}|\d{8,13}))"
)


def _mask_pan_match(match: re.Match[str]) -> str:
    candidate = match.group(1)
    digits = re.sub(r"[\s-]", "", candidate)
    if not 13 <= len(digits) <= 19:
        return candidate
    return ("*" * (len(digits) - 4)) + digits[-4:]


def compute_content_sha256(content: str) -> str:
    """Calcula el hash SHA-256 del contenido original para trazabilidad sin guardar secretos."""
    return hashlib.sha256((content or "").encode("utf-8")).hexdigest()


class TextSanitizer:
    """Sanitiza textos antes de almacenarlos en SQLite (sin alterar EmailMessage en memoria).

    Mitiga la persistencia de codigos OTP, numeros completos de tarjeta (PAN) y
    cedulas/identificaciones personales en todos los campos textuales persistidos.
    """

    def sanitize_text(
        self,
        text: str | None,
        *,
        is_security_context: bool = False,
    ) -> str | None:
        if text is None:
            return None
        if not text:
            return ""

        working = str(text)

        # 1. Redactar codigos OTP en contexto de seguridad
        working = _OTP_CONTEXT_RE.sub(rf"\1{OTP_REDACTED_PLACEHOLDER}", working)
        if is_security_context:
            working = _OTP_STANDALONE_DIGITS_RE.sub(OTP_REDACTED_PLACEHOLDER, working)

        # 2. Enmascarar posibles numeros completos de tarjeta (PAN 13-19 digitos)
        working = _CARD_PAN_RE.sub(_mask_pan_match, working)

        # 3. Redactar cedulas / identificaciones personales etiquetadas
        working = _PERSONAL_ID_RE.sub(rf"\1{ID_REDACTED_PLACEHOLDER}", working)

        return working

    def sanitize_email_for_storage(
        self,
        email: EmailMessage,
        *,
        is_security: bool = False,
    ) -> dict[str, Any]:
        """Prepara metadatos sanitizados y cuerpos opcionales para `emails` y `email_bodies`.

        - No modifica el objeto `email` original en memoria.
        - Para correos de seguridad (OTP), omite completamente los cuerpos (`bodies=None`).
        """
        original_ref = email.original_content or email.raw_html or email.raw_plain or ""
        content_hash = compute_content_sha256(original_ref)

        safe_subject = self.sanitize_text(email.subject, is_security_context=is_security) or ""
        safe_snippet = (
            SECURITY_SNIPPET_PLACEHOLDER
            if is_security
            else (self.sanitize_text(email.snippet, is_security_context=False) or "")
        )

        if is_security:
            bodies = None
        else:
            bodies = {
                "sanitized_plain": self.sanitize_text(email.raw_plain) if email.raw_plain else None,
                "sanitized_html": self.sanitize_text(email.raw_html) if email.raw_html else None,
                "sanitized_clean_content": (
                    self.sanitize_text(email.clean_content) if email.clean_content else None
                ),
            }

        return {
            "subject": safe_subject,
            "snippet": safe_snippet,
            "content_sha256": content_hash,
            "bodies": bodies,
        }

    def sanitize_transaction_fields(self, tx_dict: dict[str, Any]) -> dict[str, Any]:
        """Sanitiza los campos textuales de un movimiento antes de escribir `bank_transactions`."""
        sanitized = dict(tx_dict)
        text_keys = (
            "source_account",
            "destination_account",
            "destination_bank",
            "card_number_masked",
            "merchant",
            "atm_location",
            "service_provider",
            "service_reference",
            "beneficiary",
            "description",
            "reference",
        )
        for key in text_keys:
            if key in sanitized and sanitized[key] is not None:
                sanitized[key] = self.sanitize_text(str(sanitized[key]))
        return sanitized
