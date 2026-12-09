"""Contrato base comun para modulos bancarios independientes (Fase 3)."""

from abc import ABC, abstractmethod
from datetime import datetime
from email.utils import parseaddr
from typing import Any
import unicodedata

from models.bank import (
    BankConfig,
    BankLabelMapping,
    BankValidationResult,
    CLEANING_OK,
    CLEANING_SKIPPED_INCOMPATIBLE,
    CLEANING_SKIPPED_NON_TRANSACTIONAL,
    CLEANING_UNSUPPORTED_TEMPLATE,
    NOTIFICATION_INCOMPATIBLE,
    NOTIFICATION_UNKNOWN,
    NotificationClassification,
    SpecificCleaningResult,
    VALIDATION_INVALID,
    VALIDATION_UNKNOWN,
    VALIDATION_VALID,
)
from models.email_message import EmailMessage
from models.transaction import ParseResult, ParseStatus


def normalize_for_match(text: str) -> str:
    """Normaliza texto en minusculas y sin tildes para comparaciones simples."""
    if not text:
        return ""
    nfd = unicodedata.normalize("NFD", text)
    stripped = "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")
    return stripped.casefold().strip()


def extract_email_address(sender_header: str) -> tuple[str, str]:
    """Extrae (correo, dominio) en minusculas desde el encabezado From."""
    _, addr = parseaddr(sender_header or "")
    addr = addr.strip().lower()
    if "@" not in addr:
        return addr, ""
    _, domain = addr.rsplit("@", 1)
    return addr, domain


class BankModule(ABC):
    """Contrato comun para cada banco registrado en FinTrack.

    Cada banco encapsula su configuracion, validacion y clasificacion de notificaciones,
    y deja preparados los puntos de extension para limpiadores y parsers especificos
    en fases posteriores.
    """

    # Mapas por tipo de notificacion: el tipo clasificado determina limpiador y parser.
    specific_cleaners: dict[str, Any] = {}
    transaction_parsers: dict[str, Any] = {}

    # Fuente unica de verdad por banco para tipos no transaccionales y de seguridad (ej. OTP).
    non_transactional_types: frozenset[str] = frozenset()
    security_notification_types: frozenset[str] = frozenset()

    def get_specific_cleaner(self, notification_type: str) -> Any | None:
        """Devuelve el limpiador especifico registrado para un tipo de notificacion."""
        return self.specific_cleaners.get(notification_type)

    def get_transaction_parser(self, notification_type: str) -> Any | None:
        """Devuelve el parser registrado para un tipo de notificacion."""
        return self.transaction_parsers.get(notification_type)

    def parse_notification(
        self,
        cleaning_result: SpecificCleaningResult,
        *,
        email_date: datetime | None = None,
    ) -> ParseResult:
        """Selecciona dinamicamente el parser segun el tipo de notificacion y ejecuta el parsing."""
        if cleaning_result.bank_code != self.config.code:
            return ParseResult(
                status=ParseStatus.SKIPPED_INCOMPATIBLE,
                email_id=cleaning_result.email_id,
                bank_code=cleaning_result.bank_code,
                bank_name=cleaning_result.bank_name,
                notification_type=cleaning_result.notification_type,
                parser_name=None,
                transaction=None,
                errors=(
                    f"El modulo '{self.config.code}' no puede parsear resultados del banco "
                    f"'{cleaning_result.bank_code}'.",
                ),
            )

        if cleaning_result.status == CLEANING_SKIPPED_NON_TRANSACTIONAL or (
            cleaning_result.notification_type in self.non_transactional_types
        ):
            return ParseResult(
                status=ParseStatus.SKIPPED_NON_TRANSACTIONAL,
                email_id=cleaning_result.email_id,
                bank_code=cleaning_result.bank_code,
                bank_name=cleaning_result.bank_name,
                notification_type=cleaning_result.notification_type,
                parser_name=None,
                transaction=None,
                errors=(),
                warnings=(),
            )

        parser = self.get_transaction_parser(cleaning_result.notification_type)
        if parser is None:
            return ParseResult(
                status=ParseStatus.UNSUPPORTED_TYPE,
                email_id=cleaning_result.email_id,
                bank_code=cleaning_result.bank_code,
                bank_name=cleaning_result.bank_name,
                notification_type=cleaning_result.notification_type,
                parser_name=None,
                transaction=None,
                errors=(
                    f"No existe parser registrado para el tipo '{cleaning_result.notification_type}' "
                    f"en {self.config.name}.",
                ),
            )

        if cleaning_result.status != CLEANING_OK or not cleaning_result.ready_for_parsing:
            return ParseResult(
                status=ParseStatus.SKIPPED_NOT_READY,
                email_id=cleaning_result.email_id,
                bank_code=cleaning_result.bank_code,
                bank_name=cleaning_result.bank_name,
                notification_type=cleaning_result.notification_type,
                parser_name=getattr(parser, "name", parser.__class__.__name__),
                transaction=None,
                errors=(
                    f"La limpieza especifica no esta en estado OK "
                    f"(status={cleaning_result.status}).",
                ),
                warnings=cleaning_result.warnings,
            )

        return parser.parse(
            cleaning_result,
            bank_config=self.config,
            email_date=email_date,
        )

    def clean_notification(
        self,
        email: EmailMessage,
        classification: NotificationClassification,
    ) -> SpecificCleaningResult:
        """Aplica el limpiador especifico correspondiente al tipo de notificacion clasificado."""
        if classification.validation.status != VALIDATION_VALID:
            return SpecificCleaningResult(
                email_id=email.id,
                label_id=classification.label_id,
                label_name=classification.label_name,
                bank_code=self.config.code,
                bank_name=self.config.name,
                notification_type=classification.notification_type,
                status=CLEANING_SKIPPED_INCOMPATIBLE,
                source_used="none",
                warnings=(classification.reason,),
                has_raw_html=bool(email.raw_html),
                raw_html_length=len(email.raw_html),
                generic_clean_length=len(email.clean_content),
                specific_clean_length=0,
            )

        if classification.notification_type in self.non_transactional_types:
            return SpecificCleaningResult(
                email_id=email.id,
                label_id=classification.label_id,
                label_name=classification.label_name,
                bank_code=self.config.code,
                bank_name=self.config.name,
                notification_type=classification.notification_type,
                status=CLEANING_SKIPPED_NON_TRANSACTIONAL,
                source_used="none",
                warnings=(),
                has_raw_html=bool(email.raw_html),
                raw_html_length=len(email.raw_html),
                generic_clean_length=len(email.clean_content),
                specific_clean_length=0,
            )

        cleaner = self.get_specific_cleaner(classification.notification_type)
        if cleaner is None or not classification.is_supported:
            return SpecificCleaningResult(
                email_id=email.id,
                label_id=classification.label_id,
                label_name=classification.label_name,
                bank_code=self.config.code,
                bank_name=self.config.name,
                notification_type=classification.notification_type,
                status=CLEANING_UNSUPPORTED_TEMPLATE,
                source_used="none",
                warnings=(
                    f"No existe limpiador especifico para el tipo '{classification.notification_type}' "
                    f"en {self.config.name}.",
                ),
                has_raw_html=bool(email.raw_html),
                raw_html_length=len(email.raw_html),
                generic_clean_length=len(email.clean_content),
                specific_clean_length=0,
            )

        return cleaner.clean(email, classification)

    @property
    @abstractmethod
    def config(self) -> BankConfig:
        """Configuracion intrinseca del banco."""

    def validate_email(self, email: EmailMessage) -> BankValidationResult:
        """Valida si el correo pertenece al banco seleccionado (VALID / INVALID / UNKNOWN)."""
        cfg = self.config
        addr, domain = extract_email_address(email.sender)
        subject_norm = normalize_for_match(email.subject)

        signals: list[str] = []

        exact_emails = {item.lower() for item in cfg.sender_emails}
        allowed_domains = {item.lower() for item in cfg.sender_domains}

        sender_matched = bool(addr and addr in exact_emails)
        domain_matched = bool(
            domain
            and any(domain == d or domain.endswith(f".{d}") for d in allowed_domains)
        )
        subject_matched = any(
            normalize_for_match(kw) in subject_norm
            for kw in cfg.subject_keywords
            if kw
        )

        if sender_matched:
            signals.append("sender")
        if domain_matched:
            signals.append("domain")
        if subject_matched:
            signals.append("subject")

        if sender_matched or domain_matched:
            return BankValidationResult(
                status=VALIDATION_VALID,
                bank_code=cfg.code,
                bank_name=cfg.name,
                matched_signals=tuple(signals),
                reason="Remitente o dominio compatible con el banco seleccionado.",
            )

        if not addr:
            return BankValidationResult(
                status=VALIDATION_UNKNOWN,
                bank_code=cfg.code,
                bank_name=cfg.name,
                matched_signals=tuple(signals),
                reason="El correo no contiene un remitente verificable.",
            )

        if subject_matched:
            return BankValidationResult(
                status=VALIDATION_UNKNOWN,
                bank_code=cfg.code,
                bank_name=cfg.name,
                matched_signals=tuple(signals),
                reason="El asunto coincide con el banco, pero el remitente no es oficial.",
            )

        return BankValidationResult(
            status=VALIDATION_INVALID,
            bank_code=cfg.code,
            bank_name=cfg.name,
            matched_signals=(),
            reason=f"Remitente '{addr}' y asunto incompatibles con {cfg.name}.",
        )

    @abstractmethod
    def _classify_valid_email(self, email: EmailMessage) -> tuple[str, bool, str]:
        """Clasifica un correo ya validado del banco.

        Devuelve `(notification_type, is_supported, reason)`.
        """

    def process_email(
        self,
        email: EmailMessage,
        mapping: BankLabelMapping,
    ) -> NotificationClassification:
        """Valida y clasifica un EmailMessage bajo la asociacion etiqueta-banco dada."""
        validation = self.validate_email(email)

        if validation.status == VALIDATION_INVALID:
            notification_type = NOTIFICATION_INCOMPATIBLE
            is_supported = False
            is_transactional = False
            reason = validation.reason
        elif validation.status == VALIDATION_UNKNOWN:
            notification_type = NOTIFICATION_UNKNOWN
            is_supported = False
            is_transactional = False
            reason = validation.reason
        else:
            notification_type, is_supported, reason = self._classify_valid_email(email)
            is_non_tx = notification_type in self.non_transactional_types
            is_transactional = (not is_non_tx) and (notification_type != NOTIFICATION_UNKNOWN)
            if is_non_tx:
                is_supported = False

        # Proteger notificaciones de seguridad (ej. OTP) redactando snippet en reportes.
        safe_snippet = (
            "[CONTENIDO DE SEGURIDAD OMITIDO]"
            if notification_type in self.security_notification_types
            else email.snippet
        )

        return NotificationClassification(
            email_id=email.id,
            label_id=mapping.label_id,
            label_name=mapping.label_name,
            bank_code=self.config.code,
            bank_name=self.config.name,
            validation=validation,
            notification_type=notification_type,
            is_transactional=is_transactional,
            is_supported=is_supported,
            reason=reason,
            sender=email.sender,
            subject=email.subject,
            email_date=email.email_date,
            snippet=safe_snippet,
            has_original_content=bool(email.original_content),
            clean_content_length=len(email.clean_content),
        )
