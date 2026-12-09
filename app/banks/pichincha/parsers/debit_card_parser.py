"""Parser parametrizado para pagos con tarjeta de debito y retiros en cajero de Banco Pichincha (Fase 4.7.4)."""

from datetime import datetime, time
import re

from banks.pichincha.kv_cleaner import ensure_card_masked
from banks.pichincha.parsers.interbank_transfer_parser import _parse_interbank_amount
from banks.pichincha.parsers.transfer_parser import _parse_transaction_date
from models.bank import (
    BankConfig,
    CLEANING_OK,
    SpecificCleaningResult,
)
from models.transaction import (
    BankTransaction,
    ParseResult,
    ParseStatus,
    TransactionDirection,
    TransactionType,
)

_DEBIT_PAYMENT_TYPE = "PAGO_TARJETA_DEBITO"
_DEBIT_ATM_TYPE = "RETIRO_CAJERO_DEBITO"
_STRICT_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})$")


def _parse_optional_time(raw_value: str | None) -> tuple[time | None, str | None]:
    """Parsea hora explicita HH:MM a datetime.time; devuelve None si no esta presente."""
    if raw_value is None or not str(raw_value).strip():
        return None, None
    text = str(raw_value).strip()
    match = _STRICT_TIME_RE.match(text)
    if not match:
        return None, f"Formato de hora de transaccion invalido (esperado HH:MM): '{raw_value}'."
    hour, minute = int(match.group(1)), int(match.group(2))
    try:
        return time(hour=hour, minute=minute), None
    except ValueError:
        return None, f"Hora de transaccion fuera de rango: '{raw_value}'."


class PichinchaDebitCardParser:
    """Parser especializado para PAGO_TARJETA_DEBITO y RETIRO_CAJERO_DEBITO de Banco Pichincha.

    Consume exclusivamente `SpecificCleaningResult.sections` sin releer HTML.
    """

    name = "PichinchaDebitCardParser"

    _TYPE_SPEC = {
        _DEBIT_PAYMENT_TYPE: (TransactionType.CARD_PAYMENT, "Comercio"),
        _DEBIT_ATM_TYPE: (TransactionType.WITHDRAWAL, "Cajero"),
    }

    def parse(
        self,
        cleaning_result: SpecificCleaningResult,
        *,
        bank_config: BankConfig,
        email_date: datetime | None = None,
    ) -> ParseResult:
        spec = self._TYPE_SPEC.get(cleaning_result.notification_type)
        if (
            cleaning_result.bank_code != bank_config.code
            or cleaning_result.bank_code != "pichincha"
            or spec is None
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

        tx_type, counterpart_field = spec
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

        tx_time, time_err = _parse_optional_time(sec.get("Hora"))
        if time_err:
            errors.append(time_err)

        raw_card = (sec.get("Número de tarjeta") or "").strip()
        if not raw_card:
            errors.append("Campo obligatorio ausente o vacio: 'Número de tarjeta'.")
        card_masked = ensure_card_masked(raw_card) if raw_card else None

        counterpart_val = (sec.get(counterpart_field) or "").strip()
        if not counterpart_val:
            errors.append(f"Campo obligatorio ausente o vacio: '{counterpart_field}'.")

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

        merchant = counterpart_val if tx_type == TransactionType.CARD_PAYMENT else None
        atm_location = counterpart_val if tx_type == TransactionType.WITHDRAWAL else None

        tx = BankTransaction(
            email_id=cleaning_result.email_id,
            bank_code=cleaning_result.bank_code,
            bank_name=cleaning_result.bank_name,
            notification_type=cleaning_result.notification_type,
            transaction_type=tx_type,
            direction=TransactionDirection.OUTFLOW,
            amount=amount,  # type: ignore[arg-type]
            currency=currency,
            currency_source=currency_source,
            source_account=None,
            destination_account=None,
            destination_bank=None,
            card_number_masked=card_masked,
            merchant=merchant,
            atm_location=atm_location,
            beneficiary=None,
            description=None,
            reference=None,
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
