"""Parser de transferencias interbancarias / DeUna de Banco Pichincha (Fase 4.7.3)."""

from datetime import datetime
from decimal import Decimal, InvalidOperation
import re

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

_INTERBANK_TYPE = "TRANSFERENCIA_INTERBANCARIA"
_KNOWN_ISO_CURRENCIES = frozenset({
    "USD", "EUR", "GBP", "COP", "PEN", "MXN", "BRL", "CLP", "ARS", "CAD",
})
_EXPLICIT_PREFIX_RE = re.compile(r"^\s*([A-Za-z]{2,5})\s+(.+?)\s*$")
_STRICT_NUMBER_RE = re.compile(r"^\d{1,3}(?:,\d{3})*(?:\.\d+)?$|^\d+(?:\.\d+)?$")


def _parse_interbank_amount(
    raw_value: str | None,
    default_currency: str,
) -> tuple[Decimal | None, str, CurrencySource, str | None]:
    """Parsea monto con Decimal estricto validando moneda explicita sin sustituciones silenciosas."""
    if raw_value is None or not str(raw_value).strip():
        return None, default_currency, CurrencySource.BANK_CONFIG, "El monto esta ausente o vacio."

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
                f"Moneda explicita invalida o no reconocida: '{token}' en '{raw_value}'.",
            )
        currency = token
        currency_source = CurrencySource.EXTRACTED
        text = prefix_match.group(2).strip()
    elif text.startswith("$"):
        text = text[1:].strip()

    if text.startswith("-") or text.lower() in {
        "nan", "+nan", "-nan", "snan", "inf", "+inf", "-inf", "infinity", "+infinity", "-infinity",
    }:
        return None, currency, currency_source, f"Monto no permitido o invalido: '{raw_value}'."

    if not _STRICT_NUMBER_RE.match(text):
        return None, currency, currency_source, f"Formato de monto invalido: '{raw_value}'."

    try:
        amount = Decimal(text.replace(",", ""))
    except InvalidOperation:
        return None, currency, currency_source, f"No se pudo convertir el monto a Decimal: '{raw_value}'."

    if not amount.is_finite() or amount <= Decimal("0"):
        return None, currency, currency_source, f"El monto debe ser finito y mayor que cero: '{raw_value}'."

    return amount, currency, currency_source, None


class PichinchaInterbankTransferParser:
    """Parser especializado para TRANSFERENCIA_INTERBANCARIA de Banco Pichincha.

    Consume exclusivamente `SpecificCleaningResult.sections` sin releer HTML.
    """

    name = "PichinchaInterbankTransferParser"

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
            or cleaning_result.notification_type != _INTERBANK_TYPE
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

        amount, currency, currency_source, amount_err = _parse_interbank_amount(
            sec.get("Monto"),
            default_currency=bank_config.default_currency,
        )
        if amount_err:
            errors.append(amount_err)

        tx_date, date_err = _parse_transaction_date(sec.get("Fecha"))
        if date_err:
            errors.append(date_err)

        source_account = (sec.get("Cuenta de origen") or "").strip()
        if not source_account:
            errors.append("Campo obligatorio ausente o vacio: 'Cuenta de origen'.")

        destination_account = (sec.get("Cuenta acreditada") or "").strip()
        if not destination_account:
            errors.append("Campo obligatorio ausente o vacio: 'Cuenta acreditada'.")

        destination_bank = (sec.get("Banco destino") or "").strip()
        if not destination_bank:
            errors.append("Campo obligatorio ausente o vacio: 'Banco destino'.")

        beneficiary = (sec.get("Nombre del beneficiario") or "").strip()
        if not beneficiary:
            errors.append("Campo obligatorio ausente o vacio: 'Nombre del beneficiario'.")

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

        raw_desc = sec.get("Descripción")
        description = raw_desc.strip() if isinstance(raw_desc, str) and raw_desc.strip() else None

        raw_ref = sec.get("Número de documento")
        reference = raw_ref.strip() if isinstance(raw_ref, str) and raw_ref.strip() else None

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
            destination_bank=destination_bank,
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
