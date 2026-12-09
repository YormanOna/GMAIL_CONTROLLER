"""Modelos y contratos para bancos, asociacion etiqueta-banco, validacion y clasificacion (Fase 3)."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

VALIDATION_VALID = "VALID"
VALIDATION_INVALID = "INVALID"
VALIDATION_UNKNOWN = "UNKNOWN"

NOTIFICATION_TRANSFER_SENT = "TRANSFERENCIA_ENVIADA"
NOTIFICATION_UNKNOWN = "DESCONOCIDA"
NOTIFICATION_INCOMPATIBLE = "INCOMPATIBLE"

CLEANING_OK = "OK"
CLEANING_SKIPPED_INCOMPATIBLE = "SKIPPED_INCOMPATIBLE"
CLEANING_SKIPPED_NON_TRANSACTIONAL = "SKIPPED_NON_TRANSACTIONAL"
CLEANING_UNSUPPORTED_TEMPLATE = "UNSUPPORTED_TEMPLATE"
CLEANING_PARTIAL_WARNING = "PARTIAL_WARNING"


@dataclass(frozen=True)
class BankConfig:
    """Configuracion intrinseca de un banco (sin etiquetas de usuario acopladas)."""

    code: str
    name: str
    country: str = "EC"
    default_currency: str = "USD"
    sender_emails: tuple[str, ...] = ()
    sender_domains: tuple[str, ...] = ()
    subject_keywords: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "name": self.name,
            "country": self.country,
            "default_currency": self.default_currency,
            "sender_emails": list(self.sender_emails),
            "sender_domains": list(self.sender_domains),
            "subject_keywords": list(self.subject_keywords),
        }


@dataclass(frozen=True)
class BankLabelMapping:
    """Asociacion entre una etiqueta de Gmail (identificada por label_id) y un banco."""

    label_id: str
    label_name: str
    bank_code: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "label_id": self.label_id,
            "label_name": self.label_name,
            "bank_code": self.bank_code,
        }


@dataclass(frozen=True)
class BankValidationResult:
    """Resultado de validar si un correo es compatible con el banco seleccionado."""

    status: str  # VALID | INVALID | UNKNOWN
    bank_code: str
    bank_name: str
    matched_signals: tuple[str, ...] = ()
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "bank_code": self.bank_code,
            "bank_name": self.bank_name,
            "matched_signals": list(self.matched_signals),
            "reason": self.reason,
        }


@dataclass(frozen=True)
class NotificationClassification:
    """Resultado estandar de validacion y clasificacion de un correo bancario.

    - Identifica cada mensaje mediante `email_id` (nunca `thread_id`).
    - `email_date` representa la fecha del correo, no necesariamente la fecha de la transaccion.
    - `snippet` se conserva unicamente como vista previa.
    """

    email_id: str
    label_id: str
    label_name: str
    bank_code: str
    bank_name: str
    validation: BankValidationResult
    notification_type: str
    is_supported: bool
    reason: str
    is_transactional: bool = True
    sender: str = ""
    subject: str = ""
    email_date: datetime | None = None
    snippet: str = ""
    has_original_content: bool = False
    clean_content_length: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "email_id": self.email_id,
            "label_id": self.label_id,
            "label_name": self.label_name,
            "bank_code": self.bank_code,
            "bank_name": self.bank_name,
            "validation": self.validation.to_dict(),
            "notification_type": self.notification_type,
            "is_transactional": self.is_transactional,
            "is_supported": self.is_supported,
            "reason": self.reason,
            "sender": self.sender,
            "subject": self.subject,
            "email_date": self.email_date.isoformat() if self.email_date else None,
            "snippet": self.snippet,
            "has_original_content": self.has_original_content,
            "clean_content_length": self.clean_content_length,
        }


@dataclass(frozen=True)
class SpecificCleaningResult:
    """Representacion intermedia generada por un limpiador especifico de banco (Fase 4.2).

    - `specific_clean_content`: texto legible para consola, revision humana y TXT.
    - `sections`: estructura {seccion: {campo: valor_str}} que diferencia campos
      explicitamente vacios (`campo in seccion` con valor `""`) de campos inexistentes
      (`campo not in seccion`), sin realizar conversiones financieras todavia.
    - Solo los resultados con `status == CLEANING_OK` (`ready_for_parsing == True`)
      se consideran listos para parsing automatico posterior.
    """

    email_id: str
    label_id: str
    label_name: str
    bank_code: str
    bank_name: str
    notification_type: str
    status: str  # OK | SKIPPED_INCOMPATIBLE | UNSUPPORTED_TEMPLATE | PARTIAL_WARNING
    template_name: str | None = None
    source_used: str = "raw_html"
    event_title: str = ""
    event_action: str = ""
    specific_clean_content: str = ""
    sections: dict[str, dict[str, str]] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    has_raw_html: bool = False
    raw_html_length: int = 0
    generic_clean_length: int = 0
    specific_clean_length: int = 0

    @property
    def ready_for_parsing(self) -> bool:
        return self.status == CLEANING_OK

    def to_dict(self) -> dict[str, Any]:
        return {
            "email_id": self.email_id,
            "label_id": self.label_id,
            "label_name": self.label_name,
            "bank_code": self.bank_code,
            "bank_name": self.bank_name,
            "notification_type": self.notification_type,
            "status": self.status,
            "ready_for_parsing": self.ready_for_parsing,
            "template_name": self.template_name,
            "source_used": self.source_used,
            "event_title": self.event_title,
            "event_action": self.event_action,
            "specific_clean_content": self.specific_clean_content,
            "sections": {sec: dict(fields) for sec, fields in self.sections.items()},
            "warnings": list(self.warnings),
            "has_raw_html": self.has_raw_html,
            "raw_html_length": self.raw_html_length,
            "generic_clean_length": self.generic_clean_length,
            "specific_clean_length": self.specific_clean_length,
        }
