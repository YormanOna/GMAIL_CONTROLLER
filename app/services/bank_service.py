"""Servicio coordinador generico para asociacion etiqueta-banco y clasificacion (Fase 3)."""

from collections import Counter
import csv
from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
import re
from typing import Any, Callable

from banks.base import BankModule
from banks.registry import BankRegistry
from config.settings import (
    DEFAULT_CONSOLE_BATCH_LIMIT,
    DEFAULT_SAMPLE_MESSAGES,
    EXPORTS_DIR,
    PARSER_VERSION,
)
from models.bank import (
    BankLabelMapping,
    CLEANING_OK,
    NotificationClassification,
    SpecificCleaningResult,
)
from models.email_message import EmailMessage
from models.transaction import (
    BankTransaction,
    BatchRunResult,
    BatchStatus,
    ParseResult,
    ParseStatus,
    ProcessingSummary,
)
from processors.email_pipeline import EmailProcessor
from services.gmail_service import GmailService
from services.own_account_service import OwnAccountService
from storage.database import SQLiteDatabase
from storage.repositories import (
    AccountRepository,
    EmailRepository,
    EmailStorageEntry,
    SyncRunRepository,
    TransactionRepository,
)

_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _safe_slug(text: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", (text or "").strip())
    return cleaned.strip("_").lower() or "etiqueta"


def _sanitize_csv_cell(value: str | None) -> str:
    """Protege campos textuales en CSV contra interpretacion de formulas en hojas de calculo."""
    if value is None:
        return ""
    text = str(value)
    if text and text[0] in _CSV_FORMULA_PREFIXES:
        return f"'{text}"
    return text


def _build_run_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")[:19]


class BankFlowService:
    """Orquesta etiqueta + banco seleccionado delegando toda logica bancaria al BankModule.

    No contiene ninguna condicion especifica de un banco concreto.
    """

    def __init__(
        self,
        registry: BankRegistry,
        gmail_service: GmailService | None = None,
        email_processor: EmailProcessor | None = None,
        db: SQLiteDatabase | None = None,
        parser_version: str = PARSER_VERSION,
    ) -> None:
        self.registry = registry
        self.gmail = gmail_service or GmailService()
        self.processor = email_processor or EmailProcessor()
        self.db = db
        self.parser_version = parser_version
        # Asociaciones en memoria indexadas por label_id de Gmail (nunca por nombre).
        self._mappings: dict[str, BankLabelMapping] = {}
        self.last_persistence_summary: dict[str, Any] | None = None

    def list_available_banks(self) -> list[BankModule]:
        """Devuelve los bancos disponibles dinamicamente desde BankRegistry."""
        return self.registry.list_banks()

    def get_bank_config(self, bank_code: str):
        """Consulta la configuracion intrinseca de un banco registrado."""
        return self.registry.get(bank_code).config

    def associate_label(
        self,
        *,
        label_id: str,
        label_name: str,
        bank_code: str,
    ) -> BankLabelMapping:
        """Asocia una etiqueta de Gmail (por label_id) a un banco registrado."""
        if not label_id or not label_id.strip():
            raise ValueError("El label_id de Gmail es obligatorio para la asociacion.")
        module = self.registry.get(bank_code)
        mapping = BankLabelMapping(
            label_id=label_id.strip(),
            label_name=label_name.strip(),
            bank_code=module.config.code,
        )
        self._mappings[mapping.label_id] = mapping
        return mapping

    def get_mapping(self, label_id: str) -> BankLabelMapping | None:
        return self._mappings.get(label_id)

    def list_mappings(self, bank_code: str | None = None) -> list[BankLabelMapping]:
        items = list(self._mappings.values())
        if bank_code is not None:
            target = bank_code.strip().lower()
            items = [m for m in items if m.bank_code == target]
        return items

    def process_raw_messages(
        self,
        raw_messages: list[dict[str, Any]],
        mapping: BankLabelMapping,
    ) -> tuple[list[EmailMessage], list[NotificationClassification]]:
        """Procesa mensajes RAW/exportados con el pipeline generico y el modulo del banco."""
        bank_module = self.registry.get(mapping.bank_code)
        emails: list[EmailMessage] = []
        classifications: list[NotificationClassification] = []

        for raw_msg in raw_messages:
            email_msg = self.processor.process(raw_msg, source_label=mapping.label_name)
            emails.append(email_msg)
            result = bank_module.process_email(email_msg, mapping)
            classifications.append(result)

        return emails, classifications

    def process_label_from_gmail(
        self,
        mapping: BankLabelMapping,
        *,
        max_results: int = DEFAULT_SAMPLE_MESSAGES,
    ) -> tuple[list[EmailMessage], list[NotificationClassification]]:
        """Obtiene los primeros N mensajes RAW de la etiqueta en Gmail y los clasifica."""
        refs = self.gmail.list_messages_by_label(mapping.label_id, max_results=max_results)
        raw_messages = [self.gmail.get_message_raw(ref["id"]) for ref in refs]
        return self.process_raw_messages(raw_messages, mapping)

    def summarize(self, classifications: list[NotificationClassification]) -> dict[str, Any]:
        """Genera contadores seguros por estado de validacion y tipo de notificacion."""
        by_validation = Counter(item.validation.status for item in classifications)
        by_type = Counter(item.notification_type for item in classifications)
        return {
            "total": len(classifications),
            "supported": sum(1 for item in classifications if item.is_supported),
            "by_validation": dict(by_validation),
            "by_notification_type": dict(by_type),
        }

    def export_results(
        self,
        *,
        mapping: BankLabelMapping,
        classifications: list[NotificationClassification],
        output_dir: Path | None = None,
    ) -> tuple[Path, Path]:
        """Exporta resultados en TXT y JSON sin sobrescribir otras etiquetas (usa label_id)."""
        target_dir = output_dir or EXPORTS_DIR
        target_dir.mkdir(parents=True, exist_ok=True)

        bank_slug = _safe_slug(mapping.bank_code)
        label_slug = _safe_slug(mapping.label_name)
        id_suffix = _safe_slug(mapping.label_id)[-8:]
        base_name = f"classification_{bank_slug}_{label_slug}_{id_suffix}"

        json_path = target_dir / f"{base_name}.json"
        txt_path = target_dir / f"{base_name}.txt"

        summary = self.summarize(classifications)
        bank_cfg = self.get_bank_config(mapping.bank_code)

        document = {
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "mapping": mapping.to_dict(),
            "bank_config": bank_cfg.to_dict(),
            "summary": summary,
            "note": (
                "email_id es el identificador unico del mensaje (nunca thread_id). "
                "email_date corresponde a la fecha del correo, no necesariamente a la transaccion."
            ),
            "results": [item.to_dict() for item in classifications],
        }
        json_path.write_text(
            json.dumps(document, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        lines: list[str] = [
            "=" * 70,
            f"CLASIFICACION BANCARIA | BANCO: {bank_cfg.name} ({bank_cfg.code})",
            f"ETIQUETA: {mapping.label_name} (ID: {mapping.label_id})",
            "=" * 70,
            f"Total evaluados: {summary['total']} | Soportados: {summary['supported']}",
            f"Por validacion:  {summary['by_validation']}",
            f"Por tipo:        {summary['by_notification_type']}",
            "-" * 70,
        ]
        for idx, item in enumerate(classifications, start=1):
            fecha = (
                item.email_date.strftime("%Y-%m-%d %H:%M:%S %Z")
                if item.email_date
                else "No disponible"
            )
            lines.extend([
                f"#{idx:02d} | email_id={item.email_id}",
                f"    Validacion:   {item.validation.status} (senales: {', '.join(item.validation.matched_signals) or 'ninguna'})",
                f"    Tipo:         {item.notification_type} (soportado={'Si' if item.is_supported else 'No'})",
                f"    Motivo:       {item.reason}",
                f"    Remitente:    {item.sender}",
                f"    Asunto:       {item.subject}",
                f"    Fecha correo: {fecha}",
                f"    Contenido:    original_conservado={item.has_original_content} | limpio={item.clean_content_length} chars",
                f"    Vista previa: {item.snippet[:100]}",
                "-" * 70,
            ])

        txt_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return txt_path, json_path

    def clean_classified_emails(
        self,
        emails: list[EmailMessage],
        classifications: list[NotificationClassification],
    ) -> list[SpecificCleaningResult]:
        """Aplica limpieza especifica delegando al modulo bancario segun el tipo de notificacion."""
        results: list[SpecificCleaningResult] = []
        for email_msg, classification in zip(emails, classifications):
            bank_module = self.registry.get(classification.bank_code)
            cleaned = bank_module.clean_notification(email_msg, classification)
            results.append(cleaned)
        return results

    def summarize_cleaning(self, cleaning_results: list[SpecificCleaningResult]) -> dict[str, Any]:
        """Genera contadores seguros del resultado de limpieza especifica."""
        by_status = Counter(item.status for item in cleaning_results)
        by_type = Counter(item.notification_type for item in cleaning_results)
        with_warnings = sum(1 for item in cleaning_results if item.warnings)
        return {
            "total": len(cleaning_results),
            "ready_for_parsing": sum(1 for item in cleaning_results if item.status == CLEANING_OK),
            "with_warnings": with_warnings,
            "by_status": dict(by_status),
            "by_notification_type": dict(by_type),
        }

    def export_specific_cleaning(
        self,
        *,
        mapping: BankLabelMapping,
        emails: list[EmailMessage],
        classifications: list[NotificationClassification],
        cleaning_results: list[SpecificCleaningResult],
        output_dir: Path | None = None,
    ) -> tuple[Path, Path]:
        """Exporta comparativa TXT y JSON independiente para limpieza especifica (Fase 4.2)."""
        target_dir = output_dir or EXPORTS_DIR
        target_dir.mkdir(parents=True, exist_ok=True)

        bank_slug = _safe_slug(mapping.bank_code)
        label_slug = _safe_slug(mapping.label_name)
        id_suffix = _safe_slug(mapping.label_id)[-8:]
        base_name = f"specific_clean_{bank_slug}_{label_slug}_{id_suffix}"

        json_path = target_dir / f"{base_name}.json"
        txt_path = target_dir / f"{base_name}.txt"

        summary = self.summarize_cleaning(cleaning_results)
        bank_cfg = self.get_bank_config(mapping.bank_code)
        emails_by_id = {em.id: em for em in emails}
        class_by_id = {cl.email_id: cl for cl in classifications}

        records: list[dict[str, Any]] = []
        for item in cleaning_results:
            em = emails_by_id.get(item.email_id)
            cl = class_by_id.get(item.email_id)
            rec = item.to_dict()
            rec["original_reference"] = {
                "has_raw_html": bool(em and em.raw_html),
                "raw_html_length": len(em.raw_html) if em else item.raw_html_length,
                "has_original_content": bool(em and em.original_content),
                "email_date": em.email_date.isoformat() if (em and em.email_date) else None,
            }
            rec["generic_clean_content"] = em.clean_content if em else ""
            rec["validation_status"] = cl.validation.status if cl else None
            records.append(rec)

        document = {
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "phase": "4.2",
            "mapping": mapping.to_dict(),
            "bank_config": bank_cfg.to_dict(),
            "summary": summary,
            "note": (
                "Representacion intermedia previa al parsing financiero. "
                "Solo los registros con status=OK (ready_for_parsing=true) estan listos para Fase 4.4."
            ),
            "results": records,
        }
        json_path.write_text(
            json.dumps(document, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        txt_lines: list[str] = [
            "=" * 74,
            f"LIMPIEZA ESPECIFICA (FASE 4.2) | BANCO: {bank_cfg.name} ({bank_cfg.code})",
            f"ETIQUETA: {mapping.label_name} (ID: {mapping.label_id})",
            "=" * 74,
            f"Total procesados: {summary['total']} | Listos para parsing (OK): {summary['ready_for_parsing']}",
            f"Por estado:       {summary['by_status']}",
            f"Con advertencias: {summary['with_warnings']}",
            "=" * 74,
        ]

        for idx, item in enumerate(cleaning_results, start=1):
            em = emails_by_id.get(item.email_id)
            generic_preview = (em.clean_content if em else "").strip()
            txt_lines.extend([
                "",
                f"{'=' * 74}",
                f"MENSAJE #{idx:02d} | email_id={item.email_id}",
                f"Banco: {item.bank_name} ({item.bank_code}) | Tipo: {item.notification_type}",
                f"Estado: {item.status} | Listo para parsing: {'Si' if item.ready_for_parsing else 'No'} | Plantilla: {item.template_name or 'N/A'}",
                f"Original HTML: {'Si' if item.has_raw_html else 'No'} ({item.raw_html_length} chars) | "
                f"Limpio generico: {item.generic_clean_length} chars | Limpio especifico: {item.specific_clean_length} chars",
                f"Advertencias: {'; '.join(item.warnings) if item.warnings else 'Ninguna'}",
                "-" * 74,
                ">>> CONTENIDO LIMPIO ESPECIFICO:",
                item.specific_clean_content or "(vacio)",
                "-" * 74,
                ">>> SECCIONES ESTRUCTURADAS (intermedio sin conversion financiera):",
                json.dumps(item.sections, ensure_ascii=False, indent=2),
                "-" * 74,
                ">>> CONTENIDO LIMPIO GENERICO (referencia):",
                generic_preview or "(vacio)",
            ])

        txt_path.write_text("\n".join(txt_lines) + "\n", encoding="utf-8")
        return txt_path, json_path

    def parse_cleaned_emails(
        self,
        cleaning_results: list[SpecificCleaningResult],
        emails: list[EmailMessage] | None = None,
    ) -> list[ParseResult]:
        """Delega el parsing al modulo bancario segun bank_code y notification_type."""
        emails_by_id = {em.id: em for em in (emails or [])}
        parsed: list[ParseResult] = []
        for cleaning in cleaning_results:
            bank_module = self.registry.get(cleaning.bank_code)
            email_msg = emails_by_id.get(cleaning.email_id)
            email_date = email_msg.email_date if email_msg else None
            parsed.append(bank_module.parse_notification(cleaning, email_date=email_date))
        return parsed

    def inspect_local_raw_file(self, file_path: Path) -> dict[str, Any]:
        """Lee metadatos de un archivo RAW local sin requerir conexion a Gmail."""
        data = json.loads(file_path.read_text(encoding="utf-8"))
        label = data.get("label") or {}
        messages = data.get("messages") or []
        return {
            "file_path": str(file_path),
            "file_name": file_path.name,
            "format": data.get("format", "unknown"),
            "account_email": data.get("account_email"),
            "label_id": label.get("id"),
            "label_name": label.get("name"),
            "exported_at": data.get("exported_at"),
            "message_count": len(messages),
        }

    def load_local_raw_file(
        self,
        file_path: Path,
        *,
        expected_label_id: str | None = None,
        expected_account_email: str | None = None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        """Carga mensajes RAW locales validando coincidencia de etiqueta y cuenta."""
        data = json.loads(file_path.read_text(encoding="utf-8"))
        meta = self.inspect_local_raw_file(file_path)

        file_label_id = meta.get("label_id")
        if expected_label_id and file_label_id and file_label_id != expected_label_id:
            raise ValueError(
                f"El archivo '{file_path.name}' pertenece a la etiqueta ID '{file_label_id}' "
                f"('{meta.get('label_name')}'), pero se esperaba '{expected_label_id}'."
            )

        file_account = meta.get("account_email")
        if (
            expected_account_email
            and file_account
            and file_account.strip().lower() != expected_account_email.strip().lower()
        ):
            raise ValueError(
                f"El archivo '{file_path.name}' pertenece a la cuenta '{file_account}', "
                f"pero la cuenta activa es '{expected_account_email}'."
            )

        messages = data.get("messages") or []
        if not isinstance(messages, list):
            raise ValueError(f"El archivo '{file_path.name}' no contiene una lista valida de mensajes.")
        return meta, messages

    def run_full_pipeline(
        self,
        raw_messages: list[dict[str, Any]],
        mapping: BankLabelMapping,
        *,
        source: str = "local_raw",
        account_email: str | None = None,
        max_messages: int | None = None,
        run_id: str | None = None,
        persist: bool = False,
        reprocess: bool = False,
        sync_mode: str = "manual",
        on_item_processed: Callable[[int, int], None] | None = None,
        progress_interval: int = 10,
    ) -> BatchRunResult:
        """Ejecuta el flujo completo de Fase 2 -> 3 -> 4.2 -> 4.4 -> 4.5 sobre un lote.

        - Totalmente agnostico del banco seleccionado.
        - Aisla errores por correo para no detener el procesamiento del resto.
        - Contabiliza ocurrencias duplicadas por email_id dentro de la misma ejecucion.
        - Agrupa totales exactos en Decimal por moneda y direccion (nunca mezcla monedas).
        - Si `persist=True` y `self.db` esta configurado, persiste por lotes en SQLite.
        """
        if max_messages is not None and max_messages < 0:
            raise ValueError("max_messages no puede ser negativo.")

        started_at_utc = datetime.now(timezone.utc).isoformat()
        bank_module = self.registry.get(mapping.bank_code)
        resolved_run_id = run_id or _build_run_id()

        total_received = len(raw_messages)
        selected_messages = (
            raw_messages[:max_messages] if max_messages is not None else list(raw_messages)
        )
        within_limit = len(selected_messages)

        seen_ids: set[str] = set()
        duplicate_ids_ordered: list[str] = []
        duplicate_ids_set: set[str] = set()
        duplicate_occurrences = 0

        transactions: list[BankTransaction] = []
        parse_results: list[ParseResult] = []
        processing_errors: list[dict[str, str]] = []
        warnings: list[str] = []
        should_persist = bool(persist and self.db is not None)
        storage_entries: list[EmailStorageEntry] = []

        totals: dict[str, dict[str, Decimal]] = {}
        counts = {
            ParseStatus.OK: 0,
            ParseStatus.SKIPPED_NON_TRANSACTIONAL: 0,
            ParseStatus.SKIPPED_NOT_READY: 0,
            ParseStatus.SKIPPED_INCOMPATIBLE: 0,
            ParseStatus.UNSUPPORTED_TYPE: 0,
            ParseStatus.PARSE_ERROR: 0,
        }

        for idx, raw_msg in enumerate(selected_messages, start=1):
            raw_id = str(raw_msg.get("id") or "").strip() if isinstance(raw_msg, dict) else ""

            if raw_id:
                if raw_id in seen_ids:
                    duplicate_occurrences += 1
                    if raw_id not in duplicate_ids_set:
                        duplicate_ids_set.add(raw_id)
                        duplicate_ids_ordered.append(raw_id)
                    continue
                seen_ids.add(raw_id)

            try:
                if not isinstance(raw_msg, dict):
                    raise TypeError("El elemento del lote no es un diccionario de mensaje valido.")

                email_msg = self.processor.process(raw_msg, source_label=mapping.label_name)
                classification = bank_module.process_email(email_msg, mapping)
                cleaning = bank_module.clean_notification(email_msg, classification)
                parse_res = bank_module.parse_notification(cleaning, email_date=email_msg.email_date)

                parse_results.append(parse_res)
                counts[parse_res.status] += 1

                if should_persist:
                    is_sec = classification.notification_type in bank_module.security_notification_types
                    storage_entries.append(
                        EmailStorageEntry(
                            email=email_msg,
                            validation_status=classification.validation.status,
                            notification_type=classification.notification_type,
                            is_transactional=classification.is_transactional,
                            cleaning_status=cleaning.status,
                            parse_status=parse_res.status.value,
                            parse_errors=parse_res.errors,
                            is_security=is_sec,
                        )
                    )

                for warn in parse_res.warnings:
                    warnings.append(f"[{parse_res.email_id}] {warn}")

                if parse_res.status == ParseStatus.OK and parse_res.transaction is not None:
                    tx = parse_res.transaction
                    transactions.append(tx)
                    currency_bucket = totals.setdefault(tx.currency, {})
                    dir_key = tx.direction.value
                    currency_bucket[dir_key] = currency_bucket.get(dir_key, Decimal("0")) + tx.amount
            except Exception as exc:
                trace_id = raw_id or f"desconocido_#{idx}"
                processing_errors.append({
                    "email_id": trace_id,
                    "stage": "PIPELINE",
                    "error": f"{type(exc).__name__}: {exc}",
                })

            if on_item_processed is not None and (idx % max(1, progress_interval) == 0 or idx == within_limit):
                on_item_processed(idx, within_limit)

        unique_processed = len(parse_results) + len(processing_errors)

        if duplicate_occurrences > 0:
            warnings.append(
                f"Se omitieron {duplicate_occurrences} ocurrencia(s) duplicada(s) "
                f"en esta ejecucion para {len(duplicate_ids_ordered)} email_id(s)."
            )

        handled_cleanly = counts[ParseStatus.OK] + counts[ParseStatus.SKIPPED_NON_TRANSACTIONAL]
        if unique_processed == 0:
            batch_status = BatchStatus.EMPTY
        elif handled_cleanly == unique_processed:
            batch_status = BatchStatus.SUCCESS
        elif handled_cleanly == 0:
            batch_status = BatchStatus.FAILED
        else:
            batch_status = BatchStatus.PARTIAL

        summary = ProcessingSummary(
            status=batch_status,
            total_received=total_received,
            within_limit=within_limit,
            unique_processed=unique_processed,
            duplicate_occurrences=duplicate_occurrences,
            duplicate_email_ids=tuple(duplicate_ids_ordered),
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

        batch_result = BatchRunResult(
            run_id=resolved_run_id,
            mapping=mapping,
            source=source,
            account_email=account_email,
            summary=summary,
            transactions=tuple(transactions),
            parse_results=tuple(parse_results),
            processing_errors=tuple(processing_errors),
        )

        if should_persist:
            finished_at_utc = datetime.now(timezone.utc).isoformat()
            self.last_persistence_summary = self.persist_batch_result(
                batch_result,
                email_entries=storage_entries,
                sync_mode=sync_mode,
                started_at_utc=started_at_utc,
                finished_at_utc=finished_at_utc,
                reprocess=reprocess,
            )
            storage_entries.clear()

        return batch_result

    def persist_batch_result(
        self,
        batch_result: BatchRunResult,
        *,
        email_entries: list[EmailStorageEntry],
        sync_mode: str = "manual",
        started_at_utc: str | None = None,
        finished_at_utc: str | None = None,
        reprocess: bool = False,
    ) -> dict[str, Any]:
        """Persiste en SQLite una corrida completa sin mezclar logica bancaria."""
        if self.db is None:
            raise RuntimeError("No hay una base de datos SQLite configurada en BankFlowService.")

        account_repo = AccountRepository(self.db)
        run_repo = SyncRunRepository(self.db)
        email_repo = EmailRepository(self.db)
        tx_repo = TransactionRepository(self.db)
        own_service = OwnAccountService(self.db, tx_repo=tx_repo)

        resolved_email = (batch_result.account_email or "local@fintrack.invalid").strip().lower()
        account_rec = account_repo.get_or_create_gmail_account(resolved_email)
        mapping_rec = account_repo.upsert_label_mapping(account_rec.id, batch_result.mapping)

        run_repo.save_run(
            batch_result,
            account_id=account_rec.id,
            label_mapping_id=mapping_rec.id,
            parser_version=self.parser_version,
            sync_mode=sync_mode,
            started_at_utc=started_at_utc,
            finished_at_utc=finished_at_utc,
        )

        email_report = email_repo.save_batch(
            email_entries,
            account_id=account_rec.id,
            label_mapping_id=mapping_rec.id,
            label_id=batch_result.mapping.label_id,
            bank_code=batch_result.mapping.bank_code,
            parser_version=self.parser_version,
            run_id=batch_result.run_id,
        )

        tx_report = tx_repo.save_batch(
            list(batch_result.parse_results),
            account_id=account_rec.id,
            label_mapping_id=mapping_rec.id,
            bank_code=batch_result.mapping.bank_code,
            run_id=batch_result.run_id,
            parser_version=self.parser_version,
            reprocess=reprocess,
            conflict_email_ids=set(email_report.bank_conflicts),
        )

        reconcile_report = own_service.reconcile_account_transactions(
            account_rec.id,
            bank_code=batch_result.mapping.bank_code,
        )

        return {
            "account_id": account_rec.id,
            "account_email": account_rec.email_address,
            "label_mapping_id": mapping_rec.id,
            "run_id": batch_result.run_id,
            "email_report": email_report,
            "tx_report": tx_report,
            "reconcile_report": reconcile_report,
        }

    def run_full_pipeline_from_gmail(
        self,
        mapping: BankLabelMapping,
        *,
        account_email: str | None = None,
        max_messages: int = DEFAULT_CONSOLE_BATCH_LIMIT,
        run_id: str | None = None,
        persist: bool = False,
        reprocess: bool = False,
    ) -> tuple[list[dict[str, Any]], BatchRunResult]:
        """Obtiene hasta max_messages mensajes RAW desde Gmail y ejecuta el flujo completo."""
        refs = self.gmail.list_messages_by_label(mapping.label_id, max_results=max_messages)
        raw_messages = [self.gmail.get_message_raw(ref["id"]) for ref in refs]
        result = self.run_full_pipeline(
            raw_messages,
            mapping,
            source="gmail",
            account_email=account_email,
            max_messages=max_messages,
            run_id=run_id,
            persist=persist,
            reprocess=reprocess,
        )
        return raw_messages, result

    def export_financial_results(
        self,
        batch_result: BatchRunResult,
        *,
        output_dir: Path | None = None,
    ) -> tuple[Path, Path, Path]:
        """Exporta resultados financieros finales en JSON, CSV y TXT como un conjunto por run_id.

        - Diferencia archivos financieros (`transactions_*`) de archivos intermedios.
        - Nunca incluye raw_html, cedulas ni informacion personal innecesaria.
        - Protege los campos textuales CSV contra interpretacion de formulas.
        """
        target_dir = output_dir or EXPORTS_DIR
        target_dir.mkdir(parents=True, exist_ok=True)

        mapping = batch_result.mapping
        bank_cfg = self.get_bank_config(mapping.bank_code)

        bank_slug = _safe_slug(mapping.bank_code)
        label_slug = _safe_slug(mapping.label_name)
        id_suffix = _safe_slug(mapping.label_id)[-8:]
        base_name = f"transactions_{bank_slug}_{label_slug}_{id_suffix}_{batch_result.run_id}"

        json_path = target_dir / f"{base_name}.json"
        csv_path = target_dir / f"{base_name}.csv"
        txt_path = target_dir / f"{base_name}.txt"

        # 1. JSON canonico (representacion estructurada de referencia)
        json_doc = {
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "phase": "4.6",
            "run_id": batch_result.run_id,
            "source": batch_result.source,
            "mapping": mapping.to_dict(),
            "bank_config": bank_cfg.to_dict(),
            "note": (
                "JSON es la representacion estructurada de referencia con precision Decimal exacta. "
                "Los archivos CSV pueden ser reformateados por programas de hojas de calculo."
            ),
            "summary": batch_result.summary.to_dict(),
            "transactions": [tx.to_dict() for tx in batch_result.transactions],
            "parse_results": [res.to_dict() for res in batch_result.parse_results],
            "processing_errors": [dict(err) for err in batch_result.processing_errors],
        }
        json_path.write_text(
            json.dumps(json_doc, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        # 2. CSV de movimientos bancarios validos (con sanitizacion anti-formula)
        csv_headers = [
            "email_id",
            "bank_code",
            "bank_name",
            "notification_type",
            "transaction_type",
            "direction",
            "amount",
            "currency",
            "currency_source",
            "source_account",
            "destination_account",
            "destination_bank",
            "card_number_masked",
            "merchant",
            "atm_location",
            "service_provider",
            "service_reference",
            "base_amount",
            "fee_amount",
            "beneficiary",
            "description",
            "reference",
            "transaction_date",
            "transaction_time",
            "email_date",
        ]
        with csv_path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(csv_headers)
            for tx in batch_result.transactions:
                row_dict = tx.to_dict()
                writer.writerow([
                    _sanitize_csv_cell(row_dict.get(col))
                    for col in csv_headers
                ])

        # 3. TXT reporte legible de movimientos, estados, errores y advertencias
        s = batch_result.summary
        txt_lines: list[str] = [
            "=" * 76,
            f"REPORTE FINANCIERO FINTRACK | RUN ID: {batch_result.run_id}",
            f"Banco:    {bank_cfg.name} ({bank_cfg.code})",
            f"Etiqueta: {mapping.label_name} (ID: {mapping.label_id})",
            f"Fuente:   {batch_result.source}",
            "=" * 76,
            f"Estado del lote:          {s.status.value}",
            f"Correos recibidos:        {s.total_received}",
            f"Incluidos tras limite:    {s.within_limit}",
            f"Unicos procesados:        {s.unique_processed}",
            f"Ocurrencias duplicadas:   {s.duplicate_occurrences}",
            f"Movimientos validos (OK): {s.valid_transactions}",
            f"No transaccionales:       {s.skipped_non_transactional}",
            f"Omitidos (no listos):     {s.skipped_not_ready}",
            f"Incompatibles:            {s.skipped_incompatible}",
            f"No soportados:            {s.unsupported_type}",
            f"Errores de parsing:       {s.parse_errors}",
            f"Errores de procesamiento: {s.processing_errors}",
            "-" * 76,
            "TOTALES EXACTOS (Decimal) POR MONEDA Y DIRECCION:",
        ]
        if s.totals_by_currency_direction:
            for currency, dirs in sorted(s.totals_by_currency_direction.items()):
                for direction, total_val in sorted(dirs.items()):
                    txt_lines.append(f"  - {currency} / {direction}: {total_val}")
        else:
            txt_lines.append("  (Sin movimientos validos)")

        txt_lines.extend(["-" * 76, "MOVIMIENTOS VALIDOS:"])
        if batch_result.transactions:
            for idx, tx in enumerate(batch_result.transactions, start=1):
                extras: list[str] = []
                if tx.source_account or tx.destination_account:
                    dest_bank_part = f" | banco_destino={tx.destination_bank}" if tx.destination_bank else ""
                    extras.append(f"{tx.source_account or 'N/A'} -> {tx.destination_account or 'N/A'}{dest_bank_part}")
                if tx.card_number_masked:
                    extras.append(f"tarjeta={tx.card_number_masked}")
                if tx.merchant:
                    extras.append(f"comercio={tx.merchant}")
                if tx.atm_location:
                    extras.append(f"cajero={tx.atm_location}")
                if tx.service_provider:
                    extras.append(f"servicio={tx.service_provider}")
                if tx.service_reference:
                    extras.append(f"contrapartida={tx.service_reference}")
                if tx.base_amount is not None:
                    extras.append(f"base={tx.base_amount}")
                if tx.fee_amount is not None:
                    extras.append(f"comision={tx.fee_amount}")
                if tx.beneficiary:
                    extras.append(f"beneficiario={tx.beneficiary}")
                if tx.reference:
                    extras.append(f"ref={tx.reference}")
                if tx.description:
                    extras.append(f"concepto={tx.description}")
                detail_str = " | ".join(extras)
                txt_lines.append(
                    f"  #{idx:02d} | email_id={tx.email_id} | {tx.transaction_type.value} | "
                    f"{tx.amount} {tx.currency} ({tx.currency_source.value}) | {tx.direction.value} | "
                    f"fecha_tx={tx.transaction_date} | hora_tx={tx.transaction_time or 'N/A'} | {detail_str}"
                )
        else:
            txt_lines.append("  (Ninguno)")

        non_tx = [r for r in batch_result.parse_results if r.status == ParseStatus.SKIPPED_NON_TRANSACTIONAL]
        txt_lines.extend(["-" * 76, f"NOTIFICACIONES RECONOCIDAS NO TRANSACCIONALES ({len(non_tx)}):"])
        if non_tx:
            for item in non_tx:
                txt_lines.append(
                    f"  - email_id={item.email_id} | status={item.status.value} | tipo={item.notification_type}"
                )
        else:
            txt_lines.append("  (Ninguna)")

        non_ok = [
            r for r in batch_result.parse_results
            if r.status not in {ParseStatus.OK, ParseStatus.SKIPPED_NON_TRANSACTIONAL}
        ]
        txt_lines.extend(["-" * 76, f"OMITIDOS / NO SOPORTADOS / ERRORES DE PARSING ({len(non_ok)}):"])
        if non_ok:
            for item in non_ok:
                err_msg = "; ".join(item.errors) if item.errors else "Sin detalle"
                txt_lines.append(
                    f"  - email_id={item.email_id} | status={item.status.value} | "
                    f"tipo={item.notification_type} | {err_msg}"
                )
        else:
            txt_lines.append("  (Ninguno)")

        if batch_result.processing_errors:
            txt_lines.extend(["-" * 76, f"ERRORES GENERALES DE PROCESAMIENTO ({len(batch_result.processing_errors)}):"])
            for err in batch_result.processing_errors:
                txt_lines.append(f"  - email_id={err['email_id']} | etapa={err['stage']} | {err['error']}")

        if s.warnings:
            txt_lines.extend(["-" * 76, f"ADVERTENCIAS ({len(s.warnings)}):"])
            for w in s.warnings:
                txt_lines.append(f"  - {w}")

        txt_lines.extend([
            "=" * 76,
            "Nota: JSON es la representacion estructurada de referencia (precision Decimal).",
            "      Algunos programas de hojas de calculo pueden reformatear cuentas/referencias en CSV.",
        ])
        txt_path.write_text("\n".join(txt_lines) + "\n", encoding="utf-8")

        return json_path, csv_path, txt_path
