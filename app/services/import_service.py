"""Servicio de importacion idempotente hacia SQLite (Fase 5.4).

Permite poblar la base local desde:
1. Un archivo RAW local (por ejemplo `exports/raw_50_pichincha_transacciones.json`),
   ejecutando el pipeline completo Fase 2 -> 3 -> 4.2 -> 4.4 -> 4.5 -> SQLite.
2. Una exportacion JSON canonica de Fase 4.6, reconstruyendo `BankTransaction`
   con `Decimal` estricto y persistiendo en SQLite sin reescribir cuerpos HTML.

Totalmente agnostico del banco: utiliza `BankRegistry` y el flujo comun.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from decimal import Decimal
import json
from pathlib import Path
from typing import Any

from banks import create_default_registry
from models.bank import BankLabelMapping
from models.email_message import EmailMessage
from models.transaction import (
    BankTransaction,
    BatchRunResult,
    BatchStatus,
    CurrencySource,
    ParseResult,
    ParseStatus,
    ProcessingSummary,
    TransactionDirection,
    TransactionType,
)
from services.bank_service import BankFlowService
from storage.database import SQLiteDatabase
from storage.repositories.email_repo import EmailStorageEntry


def _parse_decimal(value: Any) -> Decimal:
    if isinstance(value, bool) or isinstance(value, float):
        raise TypeError("Los importes JSON deben venir como texto o entero, nunca float ni bool.")
    return Decimal(str(value))


def _parse_optional_decimal(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    return _parse_decimal(value)


def _parse_optional_date(value: Any) -> date | None:
    if not value:
        return None
    return date.fromisoformat(str(value))


def _parse_optional_time(value: Any) -> time | None:
    if not value:
        return None
    return time.fromisoformat(str(value))


def _parse_optional_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(str(value))


def _tx_from_dict(data: dict[str, Any]) -> BankTransaction:
    return BankTransaction(
        email_id=str(data["email_id"]),
        bank_code=str(data["bank_code"]),
        bank_name=str(data["bank_name"]),
        notification_type=str(data["notification_type"]),
        transaction_type=TransactionType(str(data["transaction_type"])),
        direction=TransactionDirection(str(data["direction"])),
        amount=_parse_decimal(data["amount"]),
        currency=str(data["currency"]),
        currency_source=CurrencySource(str(data["currency_source"])),
        source_account=data.get("source_account"),
        destination_account=data.get("destination_account"),
        destination_bank=data.get("destination_bank"),
        card_number_masked=data.get("card_number_masked"),
        merchant=data.get("merchant"),
        atm_location=data.get("atm_location"),
        service_provider=data.get("service_provider"),
        service_reference=data.get("service_reference"),
        base_amount=_parse_optional_decimal(data.get("base_amount")),
        fee_amount=_parse_optional_decimal(data.get("fee_amount")),
        beneficiary=data.get("beneficiary"),
        description=data.get("description"),
        reference=data.get("reference"),
        transaction_date=_parse_optional_date(data.get("transaction_date")),
        transaction_time=_parse_optional_time(data.get("transaction_time")),
        email_date=_parse_optional_datetime(data.get("email_date")),
    )


@dataclass(frozen=True)
class ImportReport:
    """Resumen consolidado de una importacion a SQLite."""

    source: str
    file_path: str
    account_id: int
    account_email: str
    label_mapping_id: int
    run_id: str
    batch_result: BatchRunResult
    emails_inserted: int
    emails_existing: int
    transactions_inserted: int
    transactions_updated: int
    transactions_skipped_existing: int
    reconciled_total: int
    internal_own_count: int
    external_outflow_count: int
    external_inflow_count: int
    unknown_count: int


class ImportService:
    """Coordina importaciones idempotentes desde archivos RAW o JSON hacia SQLite."""

    def __init__(self, db: SQLiteDatabase, flow: BankFlowService | None = None) -> None:
        self.db = db
        if flow is None:
            self.flow = BankFlowService(registry=create_default_registry(), db=db)
        elif flow.db is db:
            self.flow = flow
        else:
            self.flow = BankFlowService(
                registry=flow.registry,
                gmail_service=flow.gmail,
                processor=flow.processor,
                db=db,
                parser_version=flow.parser_version,
            )

    def _build_report(
        self,
        source: str,
        path: Path,
        batch_result: BatchRunResult,
        persistence: dict[str, Any] | None,
    ) -> ImportReport:
        if not persistence:
            raise RuntimeError("La persistencia SQLite no devolvio un resumen valido.")

        email_report = persistence["email_report"]
        tx_report = persistence["tx_report"]
        rec_report = persistence["reconcile_report"]
        return ImportReport(
            source=source,
            file_path=str(path),
            account_id=int(persistence["account_id"]),
            account_email=str(persistence["account_email"]),
            label_mapping_id=int(persistence["label_mapping_id"]),
            run_id=str(persistence["run_id"]),
            batch_result=batch_result,
            emails_inserted=email_report.emails_inserted,
            emails_existing=email_report.emails_existing,
            transactions_inserted=tx_report.inserted,
            transactions_updated=tx_report.updated,
            transactions_skipped_existing=tx_report.skipped_existing,
            reconciled_total=rec_report.total_evaluated,
            internal_own_count=rec_report.internal_own,
            external_outflow_count=rec_report.external_outflow,
            external_inflow_count=rec_report.external_inflow,
            unknown_count=rec_report.unknown,
        )

    def import_from_raw_file(
        self,
        file_path: Path | str,
        *,
        bank_code: str,
        account_email: str | None = None,
        label_id: str | None = None,
        label_name: str | None = None,
        max_messages: int | None = None,
        reprocess: bool = False,
    ) -> ImportReport:
        """Importa mensajes desde un archivo RAW local ejecutando el pipeline y persistiendo."""
        path = Path(file_path)
        bank_module = self.flow.registry.get(bank_code)

        meta, raw_messages = self.flow.load_local_raw_file(
            path,
            expected_label_id=label_id,
            expected_account_email=account_email,
        )

        resolved_label_id = (label_id or str(meta.get("label_id") or "")).strip()
        if not resolved_label_id:
            raise ValueError(f"El archivo RAW '{path.name}' no especifica label_id.")

        resolved_label_name = (label_name or str(meta.get("label_name") or resolved_label_id)).strip()
        resolved_account = (account_email or meta.get("account_email") or "local@fintrack.invalid").strip().lower()

        mapping = BankLabelMapping(
            label_id=resolved_label_id,
            label_name=resolved_label_name,
            bank_code=bank_module.config.code,
        )
        batch_result = self.flow.run_full_pipeline(
            raw_messages,
            mapping,
            source="local_raw",
            account_email=resolved_account,
            max_messages=max_messages,
            persist=True,
            reprocess=reprocess,
        )
        return self._build_report("local_raw", path, batch_result, self.flow.last_persistence_summary)

    def import_from_transactions_json(
        self,
        file_path: Path | str,
        *,
        account_email: str | None = None,
        reprocess: bool = False,
    ) -> ImportReport:
        """Importa una exportacion JSON canonica de Fase 4.6 preservando Decimal e idempotencia."""
        path = Path(file_path)
        payload = json.loads(path.read_text(encoding="utf-8"))

        mapping_data = payload.get("mapping") or {}
        if not isinstance(mapping_data, dict) or not mapping_data.get("label_id") or not mapping_data.get("bank_code"):
            raise ValueError(f"El JSON '{path.name}' no contiene un bloque 'mapping' valido.")

        bank_module = self.flow.registry.get(str(mapping_data["bank_code"]))
        mapping = BankLabelMapping(
            label_id=str(mapping_data["label_id"]),
            label_name=str(mapping_data.get("label_name") or mapping_data["label_id"]),
            bank_code=bank_module.config.code,
        )

        resolved_account = (
            account_email or payload.get("account_email") or "local@fintrack.invalid"
        ).strip().lower()

        raw_parse_results = payload.get("parse_results")
        if raw_parse_results is None:
            raw_transactions = payload.get("transactions") or []
            raw_parse_results = [
                {
                    "status": ParseStatus.OK.value,
                    "email_id": tx["email_id"],
                    "bank_code": tx["bank_code"],
                    "bank_name": tx["bank_name"],
                    "notification_type": tx["notification_type"],
                    "parser_name": None,
                    "transaction": tx,
                    "errors": [],
                    "warnings": [],
                }
                for tx in raw_transactions
            ]

        parse_results: list[ParseResult] = []
        transactions: list[BankTransaction] = []
        storage_entries: list[EmailStorageEntry] = []
        totals: dict[str, dict[str, Decimal]] = {}
        counts = {status: 0 for status in ParseStatus}
        warnings: list[str] = []

        for item in raw_parse_results:
            status = ParseStatus(str(item["status"]))
            tx_dict = item.get("transaction")
            tx = _tx_from_dict(tx_dict) if isinstance(tx_dict, dict) else None
            pr = ParseResult(
                status=status,
                email_id=str(item["email_id"]),
                bank_code=str(item["bank_code"]),
                bank_name=str(item.get("bank_name") or bank_module.config.name),
                notification_type=str(item["notification_type"]),
                parser_name=item.get("parser_name"),
                transaction=tx,
                errors=tuple(str(e) for e in (item.get("errors") or ())),
                warnings=tuple(str(w) for w in (item.get("warnings") or ())),
            )
            parse_results.append(pr)
            counts[status] += 1

            for warn in pr.warnings:
                warnings.append(f"[{pr.email_id}] {warn}")

            if status == ParseStatus.OK and tx is not None:
                transactions.append(tx)
                bucket = totals.setdefault(tx.currency, {})
                dkey = tx.direction.value
                bucket[dkey] = bucket.get(dkey, Decimal("0")) + tx.amount

            is_sec = pr.notification_type in bank_module.security_notification_types
            is_tx = (status == ParseStatus.OK) or (
                pr.notification_type not in bank_module.non_transactional_types
                and status == ParseStatus.UNSUPPORTED_TYPE
            )
            cleaning_status = (
                "OK"
                if status == ParseStatus.OK
                else (
                    "SKIPPED_NON_TRANSACTIONAL"
                    if status == ParseStatus.SKIPPED_NON_TRANSACTIONAL
                    else "IMPORTED_JSON"
                )
            )
            validation_status = (
                "VALID"
                if pr.bank_code.strip().lower() == bank_module.config.code
                else "INCOMPATIBLE"
            )
            sender_hint = bank_module.config.sender_emails[0] if bank_module.config.sender_emails else ""
            em = EmailMessage(
                id=pr.email_id,
                source_label=mapping.label_name,
                label_ids=(mapping.label_id,),
                sender=sender_hint,
                email_date=tx.email_date if tx is not None else None,
                root_mime_type="application/json",
                selected_mime_type="application/json",
                processing_status="IMPORTED_JSON",
            )
            storage_entries.append(
                EmailStorageEntry(
                    email=em,
                    validation_status=validation_status,
                    notification_type=pr.notification_type,
                    is_transactional=is_tx,
                    cleaning_status=cleaning_status,
                    parse_status=status.value,
                    parse_errors=pr.errors,
                    is_security=is_sec,
                )
            )

        summary_data = payload.get("summary") or {}
        processing_errors = tuple(payload.get("processing_errors") or ())
        if summary_data:
            loaded_totals: dict[str, dict[str, Decimal]] = {}
            for curr, dirs in (summary_data.get("totals_by_currency_direction") or {}).items():
                loaded_totals[str(curr)] = {
                    str(d): _parse_decimal(val) for d, val in dict(dirs).items()
                }
            summary = ProcessingSummary(
                status=BatchStatus(str(summary_data["status"])),
                total_received=int(summary_data["total_received"]),
                within_limit=int(summary_data["within_limit"]),
                unique_processed=int(summary_data["unique_processed"]),
                duplicate_occurrences=int(summary_data["duplicate_occurrences"]),
                duplicate_email_ids=tuple(str(x) for x in (summary_data.get("duplicate_email_ids") or ())),
                valid_transactions=int(summary_data["valid_transactions"]),
                skipped_non_transactional=int(summary_data["skipped_non_transactional"]),
                skipped_not_ready=int(summary_data["skipped_not_ready"]),
                skipped_incompatible=int(summary_data["skipped_incompatible"]),
                unsupported_type=int(summary_data["unsupported_type"]),
                parse_errors=int(summary_data["parse_errors"]),
                processing_errors=int(summary_data["processing_errors"]),
                totals_by_currency_direction=loaded_totals,
                warnings=tuple(str(w) for w in (summary_data.get("warnings") or warnings)),
            )
        else:
            unique_processed = len(parse_results) + len(processing_errors)
            handled_cleanly = counts[ParseStatus.OK] + counts[ParseStatus.SKIPPED_NON_TRANSACTIONAL]
            if unique_processed == 0:
                bstatus = BatchStatus.EMPTY
            elif handled_cleanly == unique_processed:
                bstatus = BatchStatus.SUCCESS
            elif handled_cleanly == 0:
                bstatus = BatchStatus.FAILED
            else:
                bstatus = BatchStatus.PARTIAL
            summary = ProcessingSummary(
                status=bstatus,
                total_received=len(parse_results),
                within_limit=len(parse_results),
                unique_processed=unique_processed,
                duplicate_occurrences=0,
                valid_transactions=counts[ParseStatus.OK],
                skipped_non_transactional=counts[ParseStatus.SKIPPED_NON_TRANSACTIONAL],
                skipped_not_ready=counts[ParseStatus.SKIPPED_NOT_READY],
                skipped_incompatible=counts[ParseStatus.SKIPPED_INCOMPATIBLE],
                unsupported_type=counts[ParseStatus.UNSUPPORTED_TYPE],
                parse_errors=counts[ParseStatus.PARSE_ERROR],
                processing_errors=len(processing_errors),
                totals_by_currency_direction=totals,
                warnings=tuple(warnings),
            )

        run_id = str(payload.get("run_id") or datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")[:19])
        batch_result = BatchRunResult(
            run_id=run_id,
            mapping=mapping,
            source="json_import",
            account_email=resolved_account,
            summary=summary,
            transactions=tuple(transactions),
            parse_results=tuple(parse_results),
            processing_errors=processing_errors,
        )

        now_utc = datetime.now(timezone.utc).isoformat()
        persistence = self.flow.persist_batch_result(
            batch_result,
            email_entries=storage_entries,
            started_at_utc=now_utc,
            finished_at_utc=now_utc,
            reprocess=reprocess,
        )
        return self._build_report("json_import", path, batch_result, persistence)
