"""Parser de pagos de servicios de Banco Pichincha (Fase 4.7.5)."""

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import re

from banks.base import normalize_for_match
from banks.pichincha.parsers.debit_card_parser import _parse_optional_time
from banks.pichincha.parsers.interbank_transfer_parser import (
    _EXPLICIT_PREFIX_RE,
    _KNOWN_ISO_CURRENCIES,
    _STRICT_NUMBER_RE,
)
from banks.pichincha.parsers.transfer_parser import _parse_transaction_date
from models.bank import (
    BankConfig,
    CLEANING_OK,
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

_SERVICE_PAYMENT_TYPE = "PAGO_SERVICIOS"

_SPANISH_MONTHS = {
    "enero": 1,
    "febrero": 2,
    "marzo": 3,
    "abril": 4,
    "mayo": 5,
    "junio": 6,
    "julio": 7,
    "agosto": 8,
    "septiembre": 9,
    "setiembre": 9,
    "octubre": 10,
    "noviembre": 11,
    "diciembre": 12,
}

_SPANISH_DATE_RE = re.compile(
    r"^(?:[a-z]+,\s*)?(\d{1,2})\s+de\s+([a-z]+)\s+de\s+(\d{4})$"
)


def _parse_service_money(
    raw_value: str | None,
    *,
    default_currency: str,
    allow_zero: bool,
    field_label: str,
) -> tuple[Decimal | None, str, CurrencySource, str | None]:
    """Convierte un monto de pago de servicios a Decimal estricto sin asumir valores por defecto."""
    if raw_value is None or not str(raw_value).strip():
        return None, default_currency, CurrencySource.BANK_CONFIG, f"Campo obligatorio '{field_label}' ausente o vacio."

    text = str(raw_value).strip()
    currency = default_currency
    currency_source = CurrencySource.BANK_CONFIG

    prefix_match = _EXPLICIT_PREFIX_RE.match(text)
    if prefix_match:
        token = prefix_match.group(1).upper()
        if token not in _KNOWN_ISO_CURRENCIES:
            return (
                None,
                default_currency,
                CurrencySource.EXTRACTED,
                f"Moneda explicita invalida en '{field_label}': '{token}'.",
            )
        currency = token
        currency_source = CurrencySource.EXTRACTED
        text = prefix_match.group(2).strip()
    elif text.startswith("$"):
        text = text[1:].strip()

    if text.startswith("-") or text.lower() in {
        "nan", "+nan", "-nan", "snan", "inf", "+inf", "-inf", "infinity", "+infinity", "-infinity",
    }:
        return None, currency, currency_source, f"Valor no permitido en '{field_label}': '{raw_value}'."

    if not _STRICT_NUMBER_RE.match(text):
        return None, currency, currency_source, f"Formato monetario invalido en '{field_label}': '{raw_value}'."

    try:
        amount = Decimal(text.replace(",", ""))
    except InvalidOperation:
        return None, currency, currency_source, f"No se pudo convertir '{field_label}' a Decimal: '{raw_value}'."

    if not amount.is_finite():
        return None, currency, currency_source, f"Monto no finito en '{field_label}': '{raw_value}'."
    if allow_zero:
        if amount < Decimal("0"):
            return None, currency, currency_source, f"'{field_label}' no puede ser negativo: '{raw_value}'."
    else:
        if amount <= Decimal("0"):
            return None, currency, currency_source, f"'{field_label}' debe ser mayor que cero: '{raw_value}'."

    return amount, currency, currency_source, None


def _parse_service_date(raw_value: str | None) -> tuple[date | None, str | None]:
    """Parsea fechas en español ('06 de diciembre de 2026') o DD/MM/YYYY."""
    if raw_value is None or not str(raw_value).strip():
        return None, "La fecha de transaccion esta ausente o vacia."

    text = str(raw_value).strip()
    if "/" in text:
        return _parse_transaction_date(text)

    norm = normalize_for_match(text)
    match = _SPANISH_DATE_RE.match(norm)
    if not match:
        return None, f"Formato de fecha invalido en pago de servicios: '{raw_value}'."

    day = int(match.group(1))
    month_name = match.group(2)
    year = int(match.group(3))

    month = _SPANISH_MONTHS.get(month_name)
    if month is None:
        return None, f"Mes no reconocido en fecha de pago de servicios: '{raw_value}'."

    try:
        return date(year, month, day), None
    except ValueError:
        return None, f"Fecha inexistente en calendario: '{raw_value}'."


class PichinchaServicePaymentParser:
    """Parser especializado para PAGO_SERVICIOS de Banco Pichincha.

    Consume exclusivamente `SpecificCleaningResult.sections` sin releer HTML
    ni sustituir fecha/hora por `email_date`.
    """

    name = "PichinchaServicePaymentParser"

    def parse(
        self,
        cleaning_result: SpecificCleaningResult,
        *,
        bank_config: BankConfig,
        email_date: datetime | None = None,
    ) -> ParseResult:
        if (
            cleaning_result.bank_code != bank_config.code
            or cleaning_result.bank_code != "pichincha"
            or cleaning_result.notification_type != _SERVICE_PAYMENT_TYPE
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

        sec = cleaning_result.sections.get("Detalle") or {}
        errors: list[str] = []

        service_provider = (sec.get("Empresa") or "").strip()
        if not service_provider:
            errors.append("Campo obligatorio ausente o vacio: 'Empresa'.")

        source_account = (sec.get("Cuenta") or "").strip()
        if not source_account:
            errors.append("Campo obligatorio ausente o vacio: 'Cuenta'.")

        tx_date, date_err = _parse_service_date(sec.get("Fecha"))
        if date_err:
            errors.append(date_err)

        tx_time, time_err = _parse_optional_time(sec.get("Hora"))
        if time_err:
            errors.append(time_err)

        base_amount, base_curr, base_src, base_err = _parse_service_money(
            sec.get("Valor"),
            default_currency=bank_config.default_currency,
            allow_zero=False,
            field_label="Valor",
        )
        if base_err:
            errors.append(base_err)

        fee_amount, fee_curr, fee_src, fee_err = _parse_service_money(
            sec.get("Comisión"),
            default_currency=bank_config.default_currency,
            allow_zero=True,
            field_label="Comisión",
        )
        if fee_err:
            errors.append(fee_err)

        total_amount, total_curr, total_src, total_err = _parse_service_money(
            sec.get("Valor total"),
            default_currency=bank_config.default_currency,
            allow_zero=False,
            field_label="Valor total",
        )
        if total_err:
            errors.append(total_err)

        # Verificar consistencia de monedas explicitas
        extracted_currencies = {
            curr
            for curr, src in (
                (base_curr, base_src),
                (fee_curr, fee_src),
                (total_curr, total_src),
            )
            if src == CurrencySource.EXTRACTED
        }
        if len(extracted_currencies) > 1:
            errors.append(
                f"Monedas contradictorias entre Valor, Comision y Valor total: {sorted(extracted_currencies)}."
            )

        # Verificar consistencia aritmetica exacta: base_amount + fee_amount == amount
        if (
            base_amount is not None
            and fee_amount is not None
            and total_amount is not None
            and base_amount + fee_amount != total_amount
        ):
            errors.append(
                f"Inconsistencia aritmetica: Valor ({base_amount}) + Comision ({fee_amount}) "
                f"!= Valor total ({total_amount})."
            )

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

        if extracted_currencies:
            currency = next(iter(extracted_currencies))
            currency_source = CurrencySource.EXTRACTED
        else:
            currency = bank_config.default_currency
            currency_source = CurrencySource.BANK_CONFIG

        raw_counterpart = sec.get("Contrapartida")
        service_reference = (
            raw_counterpart.strip()
            if isinstance(raw_counterpart, str) and raw_counterpart.strip()
            else None
        )

        tx = BankTransaction(
            email_id=cleaning_result.email_id,
            bank_code=cleaning_result.bank_code,
            bank_name=cleaning_result.bank_name,
            notification_type=cleaning_result.notification_type,
            transaction_type=TransactionType.PAYMENT,
            direction=TransactionDirection.OUTFLOW,
            amount=total_amount,  # type: ignore[arg-type]
            currency=currency,
            currency_source=currency_source,
            source_account=source_account,
            destination_account=None,
            destination_bank=None,
            card_number_masked=None,
            merchant=None,
            atm_location=None,
            service_provider=service_provider,
            service_reference=service_reference,
            base_amount=base_amount,
            fee_amount=fee_amount,
            beneficiary=None,
            description=None,
            reference=None,  # Nunca utilizar Contrapartida como referencia bancaria unica.
            transaction_date=tx_date,
            transaction_time=tx_time,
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
