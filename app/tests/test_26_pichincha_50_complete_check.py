"""Prueba 26 (Fase 4.7.5): Validacion offline completa de los 50 correos reales (43 validos, lote SUCCESS)."""

import csv
from datetime import date, time
from decimal import Decimal
import json
from pathlib import Path
import re
import sys

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from banks import create_default_registry
from banks.pichincha import (
    NOTIFICATION_SECURITY_OTP,
    NOTIFICATION_SERVICE_PAYMENT,
)
from config.settings import EXPORTS_DIR
from models.bank import NOTIFICATION_UNKNOWN
from models.transaction import BatchStatus, CurrencySource, TransactionDirection, TransactionType
from services.bank_service import BankFlowService


def main() -> None:
    print("=" * 78)
    print("   FASE 4.7.5 - VALIDACION COMPLETA DE 50 CORREOS REALES (43 VALIDOS)")
    print("=" * 78)
    print()

    raw_50_path = EXPORTS_DIR / "raw_50_pichincha_transacciones.json"
    prev_42_files = sorted(EXPORTS_DIR.glob("transactions_pichincha_pichincha_transacciones_97230882_*.json"))
    prev_42_path = None
    for candidate in reversed(prev_42_files):
        doc = json.loads(candidate.read_text(encoding="utf-8"))
        if doc.get("summary", {}).get("valid_transactions") == 42:
            prev_42_path = candidate
            break

    if not raw_50_path.exists():
        print(f"[ERROR] No se encontro {raw_50_path}.")
        sys.exit(1)

    flow = BankFlowService(registry=create_default_registry())
    meta, raw_messages = flow.load_local_raw_file(raw_50_path)
    mapping = flow.associate_label(
        label_id=meta["label_id"] or "Label_2843959135197230882",
        label_name=meta["label_name"] or "PICHINCHA TRANSACCIONES",
        bank_code="pichincha",
    )

    emails, classifications = flow.process_raw_messages(raw_messages, mapping)
    batch = flow.run_full_pipeline(
        raw_messages,
        mapping,
        source="local_raw",
        account_email=meta.get("account_email"),
        max_messages=50,
    )

    s = batch.summary
    total_usd = s.totals_by_currency_direction.get("USD", {}).get("OUTFLOW", Decimal("0"))
    tx_by_id = {tx.email_id: tx for tx in batch.transactions}
    svc_tx = tx_by_id.get("1a24c79017421d7b")

    print("Resumen del lote (50 correos reales):")
    print(f"  Estado del lote:             {s.status.value}")
    print(f"  Correos evaluados:           {s.unique_processed}")
    print(f"  Movimientos validos (OK):    {s.valid_transactions}")
    print(f"  No transaccionales omitidos: {s.skipped_non_transactional}")
    print(f"  Pendientes de parser:        {s.unsupported_type}")
    print(f"  Incompatibles / errores:     {s.skipped_incompatible} / {s.parse_errors} / {s.processing_errors}")
    print(f"  Total USD / OUTFLOW:         {total_usd}")

    if svc_tx is not None:
        print("\nNuevo movimiento de pago de servicios:")
        print(
            f"  - email_id={svc_tx.email_id} | {svc_tx.transaction_type.value} | "
            f"total={svc_tx.amount} (base={svc_tx.base_amount} + comision={svc_tx.fee_amount}) "
            f"{svc_tx.currency} ({svc_tx.currency_source.value}) | "
            f"empresa={svc_tx.service_provider} | contrapartida={svc_tx.service_reference} | "
            f"ref={svc_tx.reference} | cuenta={svc_tx.source_account} | "
            f"fecha_tx={svc_tx.transaction_date} | hora_tx={svc_tx.transaction_time}"
        )

    svc_ok = (
        svc_tx is not None
        and svc_tx.notification_type == NOTIFICATION_SERVICE_PAYMENT
        and svc_tx.transaction_type == TransactionType.PAYMENT
        and svc_tx.direction == TransactionDirection.OUTFLOW
        and svc_tx.amount == Decimal("2.00")
        and svc_tx.base_amount == Decimal("2.00")
        and svc_tx.fee_amount == Decimal("0.00")
        and svc_tx.base_amount + svc_tx.fee_amount == svc_tx.amount
        and svc_tx.currency == "USD"
        and svc_tx.currency_source == CurrencySource.EXTRACTED
        and svc_tx.service_provider == "TIGO"
        and svc_tx.service_reference == "0998850132"
        and svc_tx.reference is None
        and svc_tx.source_account == "XXXXXX1100"
        and svc_tx.transaction_date == date(2026, 12, 6)
        and svc_tx.transaction_time == time(12, 48)
    )

    prev_42_ok = True
    if prev_42_path is not None:
        prev_doc = json.loads(prev_42_path.read_text(encoding="utf-8"))
        prev_by_id = {tx["email_id"]: tx for tx in prev_doc.get("transactions", [])}
        for eid, prev_tx in prev_by_id.items():
            curr_tx = tx_by_id[eid].to_dict()
            for new_field in ("service_provider", "service_reference", "base_amount", "fee_amount"):
                if curr_tx.get(new_field) is not None:
                    prev_42_ok = False
            for field, prev_val in prev_tx.items():
                if curr_tx.get(field) != prev_val:
                    print(f"  [DIFF] email_id={eid} campo={field}: {prev_val!r} vs {curr_tx.get(field)!r}")
                    prev_42_ok = False

    j_path, c_path, t_path = flow.export_financial_results(batch)
    j_data = json.loads(j_path.read_text(encoding="utf-8"))
    t_text = t_path.read_text(encoding="utf-8")
    with c_path.open("r", encoding="utf-8", newline="") as handle:
        csv_rows = list(csv.DictReader(handle))

    svc_csv = next((r for r in csv_rows if r["email_id"] == "1a24c79017421d7b"), None)
    exports_ok = (
        len(j_data["transactions"]) == 43
        and len(csv_rows) == 43
        and j_data["summary"]["status"] == "SUCCESS"
        and j_data["summary"]["totals_by_currency_direction"]["USD"]["OUTFLOW"] == "531.84"
        and "USD / OUTFLOW: 531.84" in t_text
        and svc_csv is not None
        and svc_csv["service_reference"] == "0998850132"
        and svc_csv["reference"] == ""
    )

    sensitive_tokens: list[str] = []
    for em, cl in zip(emails, classifications):
        if cl.notification_type == NOTIFICATION_SECURITY_OTP:
            sensitive_tokens.extend(re.findall(r"\b\d{6}\b", em.clean_content))
        sensitive_tokens.extend(re.findall(r"Identificación beneficiario:\s*\|\s*(\d{10})", em.clean_content))

    privacy_ok = all(
        tok not in f.read_text(encoding="utf-8")
        for tok in sensitive_tokens
        for f in (j_path, c_path, t_path)
    )

    unknown_count = sum(1 for c in classifications if c.notification_type == NOTIFICATION_UNKNOWN)
    checks = [
        ("50 correos evaluados", s.unique_processed == 50),
        ("43 movimientos validos (100% de movimientos de la muestra)", s.valid_transactions == 43),
        ("7 no transaccionales y 0 pendientes de parser", s.skipped_non_transactional == 7 and s.unsupported_type == 0),
        ("0 desconocidos, 0 incompatibles, 0 errores", unknown_count == 0 and s.skipped_incompatible == 0 and s.parse_errors == 0 and s.processing_errors == 0),
        ("Estado del lote SUCCESS", s.status == BatchStatus.SUCCESS),
        ("Total exacto Decimal('531.84')", total_usd == Decimal("531.84")),
        ("Verificacion individual del pago de servicios (TIGO)", svc_ok),
        ("42 movimientos previos identicos campo por campo", prev_42_ok),
        ("Consistencia entre JSON, CSV y TXT (incluye ceros iniciales)", exports_ok),
        ("Ausencia de OTP y cedulas en exportaciones", privacy_ok),
    ]

    print("\n" + "-" * 78)
    print("VERIFICACIONES FASE 4.7.5:")
    all_ok = True
    for title, ok in checks:
        print(f"  [{'OK' if ok else 'FAIL'}] {title}")
        if not ok:
            all_ok = False
    print("-" * 78)
    print(f"[OK] JSON: {j_path}")
    print(f"[OK] CSV:  {c_path}")
    print(f"[OK] TXT:  {t_path}")
    if not all_ok:
        sys.exit(1)
    print("\nValidacion completa de Fase 4.7.5 finalizada con estado SUCCESS.")


if __name__ == "__main__":
    main()
