"""Modelo comun de movimientos bancarios y contrato de resultado de parsing (Fase 4.3)."""

from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal
from enum import StrEnum
from typing import Any

from models.bank import BankLabelMapping


class TransactionType(StrEnum):
    """Naturaleza bancaria neutral de un movimiento (no clasifica gastos)."""

    TRANSFER = "TRANSFERENCIA"
    CARD_PAYMENT = "PAGO_TARJETA"
    WITHDRAWAL = "RETIRO"
    DEPOSIT = "DEPOSITO"
    PAYMENT = "PAGO"
    OTHER = "OTRO"


class TransactionDirection(StrEnum):
    """Sentido del flujo de fondos (OUTFLOW no equivale necesariamente a gasto)."""

    OUTFLOW = "OUTFLOW"
    INFLOW = "INFLOW"
    UNKNOWN = "UNKNOWN"


class CurrencySource(StrEnum):
    """Procedencia de la moneda registrada en el movimiento."""

    EXTRACTED = "EXTRACTED"
    BANK_CONFIG = "BANK_CONFIG"


class ParseStatus(StrEnum):
    """Estados controlados del resultado de parsing."""

    OK = "OK"
    SKIPPED_NON_TRANSACTIONAL = "SKIPPED_NON_TRANSACTIONAL"
    SKIPPED_NOT_READY = "SKIPPED_NOT_READY"
    SKIPPED_INCOMPATIBLE = "SKIPPED_INCOMPATIBLE"
    UNSUPPORTED_TYPE = "UNSUPPORTED_TYPE"
    PARSE_ERROR = "PARSE_ERROR"


@dataclass(frozen=True)
class BankTransaction:
    """Modelo comun e inmutable de un movimiento bancario extraido.

    - Identifica el origen por `email_id` (nunca `thread_id`).
    - Usa `Decimal` estricto para `amount` (nunca `float`) y lo serializa como texto exacto.
    - Diferencia `transaction_date`/`transaction_time` de `email_date`.
    - Mantiene `notification_type` flexible (`str`) para soportar multiples bancos.
    """

    email_id: str
    bank_code: str
    bank_name: str
    notification_type: str
    transaction_type: TransactionType
    direction: TransactionDirection
    amount: Decimal
    currency: str
    currency_source: CurrencySource
    source_account: str | None = None
    destination_account: str | None = None
    destination_bank: str | None = None
    card_number_masked: str | None = None
    merchant: str | None = None
    atm_location: str | None = None
    service_provider: str | None = None
    service_reference: str | None = None
    base_amount: Decimal | None = None
    fee_amount: Decimal | None = None
    beneficiary: str | None = None
    description: str | None = None
    reference: str | None = None
    transaction_date: date | None = None
    transaction_time: time | None = None
    email_date: datetime | None = None

    def __post_init__(self) -> None:
        if not self.email_id or not self.email_id.strip():
            raise ValueError("email_id es obligatorio en BankTransaction.")
        if not self.bank_code or not self.bank_code.strip():
            raise ValueError("bank_code es obligatorio en BankTransaction.")
        if not self.bank_name or not self.bank_name.strip():
            raise ValueError("bank_name es obligatorio en BankTransaction.")
        if not self.notification_type or not self.notification_type.strip():
            raise ValueError("notification_type es obligatorio en BankTransaction.")
        if not isinstance(self.transaction_type, TransactionType):
            raise TypeError("transaction_type debe ser una instancia de TransactionType.")
        if not isinstance(self.direction, TransactionDirection):
            raise TypeError("direction debe ser una instancia de TransactionDirection.")
        if not isinstance(self.currency_source, CurrencySource):
            raise TypeError("currency_source debe ser una instancia de CurrencySource.")
        if not isinstance(self.amount, Decimal) or isinstance(self.amount, bool):
            raise TypeError("amount debe ser Decimal (nunca float ni bool).")
        if not self.amount.is_finite() or self.amount <= Decimal("0"):
            raise ValueError("amount debe ser un Decimal finito y mayor que cero.")
        if self.base_amount is not None:
            if not isinstance(self.base_amount, Decimal) or isinstance(self.base_amount, bool):
                raise TypeError("base_amount debe ser Decimal (nunca float ni bool).")
            if not self.base_amount.is_finite() or self.base_amount <= Decimal("0"):
                raise ValueError("base_amount debe ser un Decimal finito y mayor que cero.")
        if self.fee_amount is not None:
            if not isinstance(self.fee_amount, Decimal) or isinstance(self.fee_amount, bool):
                raise TypeError("fee_amount debe ser Decimal (nunca float ni bool).")
            if not self.fee_amount.is_finite() or self.fee_amount < Decimal("0"):
                raise ValueError("fee_amount debe ser un Decimal finito mayor o igual a cero.")
        if not self.currency or not self.currency.strip():
            raise ValueError("currency es obligatorio en BankTransaction.")

    def to_dict(self) -> dict[str, Any]:
        return {
            "email_id": self.email_id,
            "bank_code": self.bank_code,
            "bank_name": self.bank_name,
            "notification_type": self.notification_type,
            "transaction_type": self.transaction_type.value,
            "direction": self.direction.value,
            "amount": str(self.amount),
            "currency": self.currency,
            "currency_source": self.currency_source.value,
            "source_account": self.source_account,
            "destination_account": self.destination_account,
            "destination_bank": self.destination_bank,
            "card_number_masked": self.card_number_masked,
            "merchant": self.merchant,
            "atm_location": self.atm_location,
            "service_provider": self.service_provider,
            "service_reference": self.service_reference,
            "base_amount": str(self.base_amount) if self.base_amount is not None else None,
            "fee_amount": str(self.fee_amount) if self.fee_amount is not None else None,
            "beneficiary": self.beneficiary,
            "description": self.description,
            "reference": self.reference,
            "transaction_date": self.transaction_date.isoformat() if self.transaction_date else None,
            "transaction_time": self.transaction_time.isoformat() if self.transaction_time else None,
            "email_date": self.email_date.isoformat() if self.email_date else None,
        }


@dataclass(frozen=True)
class ParseResult:
    """Contrato generico del resultado del parsing con invariantes estrictos."""

    status: ParseStatus
    email_id: str
    bank_code: str
    bank_name: str
    notification_type: str
    parser_name: str | None = None
    transaction: BankTransaction | None = None
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.status, ParseStatus):
            raise TypeError("status debe ser una instancia de ParseStatus.")

        if self.status == ParseStatus.OK:
            if not isinstance(self.transaction, BankTransaction):
                raise ValueError("Un ParseResult con status=OK debe incluir un BankTransaction valido.")
            if self.transaction.email_id != self.email_id:
                raise ValueError("email_id de BankTransaction no coincide con ParseResult.")
            if self.transaction.bank_code != self.bank_code:
                raise ValueError("bank_code de BankTransaction no coincide con ParseResult.")
            if self.transaction.notification_type != self.notification_type:
                raise ValueError("notification_type de BankTransaction no coincide con ParseResult.")
        else:
            if self.transaction is not None:
                raise ValueError(
                    f"Un ParseResult con status={self.status.value} no puede contener un BankTransaction."
                )

    @property
    def is_ok(self) -> bool:
        return self.status == ParseStatus.OK

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status.value,
            "is_ok": self.is_ok,
            "email_id": self.email_id,
            "bank_code": self.bank_code,
            "bank_name": self.bank_name,
            "notification_type": self.notification_type,
            "parser_name": self.parser_name,
            "transaction": self.transaction.to_dict() if self.transaction else None,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
        }


class BatchStatus(StrEnum):
    """Estado agregado de una ejecucion por lotes."""

    EMPTY = "EMPTY"
    SUCCESS = "SUCCESS"
    PARTIAL = "PARTIAL"
    FAILED = "FAILED"


@dataclass(frozen=True)
class ProcessingSummary:
    """Resumen contable y de estados de un lote procesado (Fase 4.5).

    Garantiza coherencia exacta entre todos los contadores y conserva
    totales monetarios en Decimal agrupados por moneda y direccion.
    """

    status: BatchStatus
    total_received: int
    within_limit: int
    unique_processed: int
    duplicate_occurrences: int
    duplicate_email_ids: tuple[str, ...] = ()
    valid_transactions: int = 0
    skipped_non_transactional: int = 0
    skipped_not_ready: int = 0
    skipped_incompatible: int = 0
    unsupported_type: int = 0
    parse_errors: int = 0
    processing_errors: int = 0
    totals_by_currency_direction: dict[str, dict[str, Decimal]] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.status, BatchStatus):
            raise TypeError("status debe ser una instancia de BatchStatus.")
        if self.unique_processed + self.duplicate_occurrences != self.within_limit:
            raise ValueError(
                "Inconsistencia de contadores: unique_processed + duplicate_occurrences != within_limit."
            )
        accounted = (
            self.valid_transactions
            + self.skipped_non_transactional
            + self.skipped_not_ready
            + self.skipped_incompatible
            + self.unsupported_type
            + self.parse_errors
            + self.processing_errors
        )
        if accounted != self.unique_processed:
            raise ValueError(
                f"Inconsistencia de contadores: suma de resultados ({accounted}) != unique_processed ({self.unique_processed})."
            )

    def to_dict(self) -> dict[str, Any]:
        serialized_totals: dict[str, dict[str, str]] = {}
        for currency, directions in sorted(self.totals_by_currency_direction.items()):
            serialized_totals[currency] = {
                direction: str(amount)
                for direction, amount in sorted(directions.items())
            }
        return {
            "status": self.status.value,
            "total_received": self.total_received,
            "within_limit": self.within_limit,
            "unique_processed": self.unique_processed,
            "duplicate_occurrences": self.duplicate_occurrences,
            "duplicate_email_ids": list(self.duplicate_email_ids),
            "valid_transactions": self.valid_transactions,
            "skipped_non_transactional": self.skipped_non_transactional,
            "skipped_not_ready": self.skipped_not_ready,
            "skipped_incompatible": self.skipped_incompatible,
            "unsupported_type": self.unsupported_type,
            "parse_errors": self.parse_errors,
            "processing_errors": self.processing_errors,
            "totals_by_currency_direction": serialized_totals,
            "warnings": list(self.warnings),
        }


@dataclass(frozen=True)
class BatchRunResult:
    """Resultado completo e inmutable de una ejecucion del flujo financiero."""

    run_id: str
    mapping: BankLabelMapping
    source: str  # "gmail" | "local_raw"
    account_email: str | None
    summary: ProcessingSummary
    transactions: tuple[BankTransaction, ...] = ()
    parse_results: tuple[ParseResult, ...] = ()
    processing_errors: tuple[dict[str, str], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "mapping": self.mapping.to_dict(),
            "source": self.source,
            "account_email": self.account_email,
            "summary": self.summary.to_dict(),
            "transactions": [tx.to_dict() for tx in self.transactions],
            "parse_results": [res.to_dict() for res in self.parse_results],
            "processing_errors": [dict(err) for err in self.processing_errors],
        }
