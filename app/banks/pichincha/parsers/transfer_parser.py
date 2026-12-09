"""Parser de transferencias enviadas de Banco Pichincha (Fase 4.4)."""

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import re

from models.bank import (
    BankConfig,
    CLEANING_OK,
    NOTIFICATION_TRANSFER_SENT,
    SpecificCleaningResult,
)
from models.transaction import (
    BankTransaction,
    CurrencySource,
    ParseResult,
    ParseStatus,
    TransactionDirection,
    TransactionType,
)

_EXPLICIT_ISO_CURRENCY_RE = re.compile(r"^\s*([A-Z]{3})\s+(.+?)\s*$")
_STRICT_NUMBER_RE = re.compile(r"^\d{1,3}(?:,\d{3})*(?:\.\d+)?$|^\d+(?:\.\d+)?$")
_STRICT_DATE_RE = re.compile(r"^\d{2}/\d{2}/\d{4}$")


def _parse_amount_and_currency(
    raw_value: str | None,
    default_currency: str,
) -> tuple[Decimal | None, str, CurrencySource, str | None]:
    """Convierte el monto a Decimal estricto (sin float) y determina la procedencia de moneda."""
    if raw_value is None or not str(raw_value).strip():
        return None, default_currency, CurrencySource.BANK_CONFIG, "El monto esta ausente o vacio."

    text = str(raw_value).strip()
    currency = default_currency
    currency_source = CurrencySource.BANK_CONFIG

    iso_match = _EXPLICIT_ISO_CURRENCY_RE.match(text)
    if iso_match:
        currency = iso_match.group(1)
        currency_source = CurrencySource.EXTRACTED
        text = iso_match.group(2).strip()
    elif text.startswith("$"):
        text = text[1:].strip()

    # Rechazar valores especiales o signos explicitos antes de validar formato numerico.
    if text.startswith("-") or text.lower() in {"nan", "+nan", "-nan", "snan", "inf", "+inf", "-inf", "infinity", "+infinity", "-infinity"}:
        return None, currency, currency_source, f"Monto no permitido o invalido: '{raw_value}'."

    if not _STRICT_NUMBER_RE.match(text):
        return None, currency, currency_source, f"Formato de monto invalido: '{raw_value}'."

    normalized = text.replace(",", "")
    try:
        amount = Decimal(normalized)
    except InvalidOperation:
        return None, currency, currency_source, f"No se pudo convertir el monto a Decimal: '{raw_value}'."

    if not amount.is_finite():
        return None, currency, currency_source, f"Monto no finito no permitido: '{raw_value}'."
    if amount <= Decimal("0"):
        return None, currency, currency_source, f"El monto debe ser mayor que cero: '{raw_value}'."

    return amount, currency, currency_source, None


def _parse_transaction_date(raw_value: str | None) -> tuple[date | None, str | None]:
    """Convierte una fecha DD/MM/YYYY a datetime.date de forma estricta."""
    if raw_value is None or not str(raw_value).strip():
        return None, "La fecha de transaccion esta ausente o vacia."

    text = str(raw_value).strip()
    if not _STRICT_DATE_RE.match(text):
        return None, f"Formato de fecha invalido (esperado DD/MM/YYYY): '{raw_value}'."

    try:
        parsed = datetime.strptime(text, "%d/%m/%Y").date()
    except ValueError:
        return None, f"Fecha de transaccion inexistente o invalida: '{raw_value}'."

    return parsed, None


class PichinchaTransferParser:
    """Parser especializado para notificaciones TRANSFERENCIA_ENVIADA de Banco Pichincha.

    Consume exclusivamente `SpecificCleaningResult.sections` (sin releer HTML ni duplicar
    la logica de `PichinchaTransferCleaner`) y no muta los objetos de entrada.
    """

    name = "PichinchaTransferParser"

    def parse(
        self,
        cleaning_result: SpecificCleaningResult,
        *,
        bank_config: BankConfig,
        email_date: datetime | None = None,
    ) -> ParseResult:
        # 1. Verificar compatibilidad de banco y tipo de notificacion
        if (
            cleaning_result.bank_code != bank_config.code
            or cleaning_result.bank_code != "pichincha"
            or cleaning_result.notification_type != NOTIFICATION_TRANSFER_SENT
        ):
            return ParseResult(
                status=ParseStatus.SKIPPED_INCOMPATIBLE,
                email_id=cleaning_result.email_id,
                bank_code=cleaning_result.bank_code,
                bank_name=cleaning_result.bank_name,
                notification_type=cleaning_result.notification_type,
                parser_name=self.name,
                transaction=None,
                errors=(
                    f"Parser '{self.name}' incompatible con banco='{cleaning_result.bank_code}' "
                    f"y tipo='{cleaning_result.notification_type}'.",
                ),
            )

        # 2. Verificar que la limpieza especifica este lista para parsing
        if cleaning_result.status != CLEANING_OK or not cleaning_result.ready_for_parsing:
            return ParseResult(
                status=ParseStatus.SKIPPED_NOT_READY,
                email_id=cleaning_result.email_id,
                bank_code=cleaning_result.bank_code,
                bank_name=cleaning_result.bank_name,
                notification_type=cleaning_result.notification_type,
                parser_name=self.name,
                transaction=None,
                errors=(
                    f"El resultado de limpieza no esta listo para parsing "
                    f"(status={cleaning_result.status}, ready_for_parsing={cleaning_result.ready_for_parsing}).",
                ),
                warnings=cleaning_result.warnings,
            )

        sections = cleaning_result.sections
        detail_sec = sections.get("Detalle de la transacción") or {}
        origin_sec = sections.get("Cuenta de origen") or {}
        dest_sec = sections.get("Cuenta destino") or {}
        backup_sec = sections.get("Datos de respaldo") or {}

        errors: list[str] = []

        # 3. Validar y convertir campos obligatorios de la plantilla
        amount, currency, currency_source, amount_err = _parse_amount_and_currency(
            detail_sec.get("Monto"),
            default_currency=bank_config.default_currency,
        )
        if amount_err:
            errors.append(amount_err)

        tx_date, date_err = _parse_transaction_date(backup_sec.get("Fecha"))
        if date_err:
            errors.append(date_err)

        source_account = (origin_sec.get("Número de cuenta") or "").strip()
        if not source_account:
            errors.append("Campo obligatorio ausente o vacio: Cuenta de origen -> 'Número de cuenta'.")

        destination_account = (dest_sec.get("Número de cuenta") or "").strip()
        if not destination_account:
            errors.append("Campo obligatorio ausente o vacio: Cuenta destino -> 'Número de cuenta'.")

        beneficiary = (dest_sec.get("Nombre") or "").strip()
        if not beneficiary:
            errors.append("Campo obligatorio ausente o vacio: Cuenta destino -> 'Nombre' (beneficiario).")

        reference = (backup_sec.get("Documento") or "").strip()
        if not reference:
            errors.append("Campo obligatorio ausente o vacio: Datos de respaldo -> 'Documento' (referencia).")

        if errors:
            return ParseResult(
                status=ParseStatus.PARSE_ERROR,
                email_id=cleaning_result.email_id,
                bank_code=cleaning_result.bank_code,
                bank_name=cleaning_result.bank_name,
                notification_type=cleaning_result.notification_type,
                parser_name=self.name,
                transaction=None,
                errors=tuple(errors),
                warnings=cleaning_result.warnings,
            )

        # 4. Campos opcionales: concepto vacio -> None; hora de transaccion -> None (nunca de email_date)
        raw_concept = detail_sec.get("Concepto")
        description = raw_concept.strip() if isinstance(raw_concept, str) and raw_concept.strip() else None

        tx = BankTransaction(
            email_id=cleaning_result.email_id,
            bank_code=cleaning_result.bank_code,
            bank_name=cleaning_result.bank_name,
            notification_type=cleaning_result.notification_type,
            transaction_type=TransactionType.TRANSFER,
            direction=TransactionDirection.OUTFLOW,
            amount=amount,  # type: ignore[arg-type]
            currency=currency,
            currency_source=currency_source,
            source_account=source_account,
            destination_account=destination_account,
            beneficiary=beneficiary,
            description=description,
            reference=reference,
            transaction_date=tx_date,
            transaction_time=None,
            email_date=email_date,
        )

        return ParseResult(
            status=ParseStatus.OK,
            email_id=cleaning_result.email_id,
            bank_code=cleaning_result.bank_code,
            bank_name=cleaning_result.bank_name,
            notification_type=cleaning_result.notification_type,
            parser_name=self.name,
            transaction=tx,
            errors=(),
            warnings=cleaning_result.warnings,
        )
