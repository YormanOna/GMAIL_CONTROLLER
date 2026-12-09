"""Prueba 24 (Fase 4.7.4): Validacion offline de 50 correos reales (40 + pago debito + retiro cajero)."""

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
    NOTIFICATION_DEBIT_ATM_WITHDRAWAL,
    NOTIFICATION_DEBIT_CARD_PAYMENT,
    NOTIFICATION_INTERBANK_TRANSFER,
    NOTIFICATION_SECURITY_OTP,
    NOTIFICATION_SERVICE_PAYMENT,
)
from config.settings import EXPORTS_DIR
from models.bank import NOTIFICATION_TRANSFER_SENT, NOTIFICATION_UNKNOWN
from models.transaction import BatchStatus, CurrencySource, TransactionDirection, TransactionType
from services.bank_service import BankFlowService


def main() -> None:
    print("=" * 78)
    print("   FASE 4.7.4 - VALIDACION OFFLINE DE 50 CORREOS (42 VALIDOS)")
    print("=" * 78)
    print()

    raw_50_path = EXPORTS_DIR / "raw_50_pichincha_transacciones.json"
    prev_40_files = sorted(EXPORTS_DIR.glob("transactions_pichincha_pichincha_transacciones_97230882_*.json"))
    prev_40_path = None
    for candidate in reversed(prev_40_files):
        doc = json.loads(candidate.read_text(encoding="utf-8"))
        if doc.get("summary", {}).get("valid_transactions") == 40:
            prev_40_path = candidate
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

    pay_tx = tx_by_id.get("1a21de2ada508a95")
    atm_tx = tx_by_id.get("1a246c56a9f4a41c")
    pending = [r for r in batch.parse_results if r.status.value == "UNSUPPORTED_TYPE"]

    print("Resumen del lote (50 correos reales):")
    print(f"  Estado del lote:             {s.status.value}")
    print(f"  Correos evaluados:           {s.unique_processed}")
    print(f"  Movimientos validos (OK):    {s.valid_transactions}")
    print(f"  No transaccionales omitidos: {s.skipped_non_transactional}")
    print(f"  Pendientes de parser:        {s.unsupported_type} ({[r.notification_type for r in pending]})")
    print(f"  Incompatibles / errores:     {s.skipped_incompatible} / {s.parse_errors} / {s.processing_errors}")
    print(f"  Total USD / OUTFLOW:         {total_usd}")

    print("\nNuevos movimientos de tarjeta de debito:")
    for tx in (pay_tx, atm_tx):
        if tx is not None:
            print(
                f"  - email_id={tx.email_id} | {tx.transaction_type.value} | {tx.amount} {tx.currency} ({tx.currency_source.value}) | "
                f"fecha_tx={tx.transaction_date} | hora_tx={tx.transaction_time} | tarjeta={tx.card_number_masked} | "
                f"comercio={tx.merchant} | cajero={tx.atm_location}"
            )

    new_txs_ok = (
        pay_tx is not None
        and pay_tx.notification_type == NOTIFICATION_DEBIT_CARD_PAYMENT
        and pay_tx.transaction_type == TransactionType.CARD_PAYMENT
        and pay_tx.direction == TransactionDirection.OUTFLOW
        and pay_tx.amount == Decimal("4.99")
        and pay_tx.currency == "USD"
        and pay_tx.currency_source == CurrencySource.BANK_CONFIG
        and pay_tx.transaction_date == date(2026, 11, 27)
        and pay_tx.transaction_time == time(11, 40)
        and pay_tx.merchant == "GOOGLE Google One"
        and pay_tx.atm_location is None
        and pay_tx.card_number_masked == "************8197"
        and pay_tx.source_account is None
        and atm_tx is not None
        and atm_tx.notification_type == NOTIFICATION_DEBIT_ATM_WITHDRAWAL
        and atm_tx.transaction_type == TransactionType.WITHDRAWAL
        and atm_tx.direction == TransactionDirection.OUTFLOW
        and atm_tx.amount == Decimal("60.00")
        and atm_tx.currency == "USD"
        and atm_tx.currency_source == CurrencySource.BANK_CONFIG
        and atm_tx.transaction_date == date(2026, 12, 5)
        and atm_tx.transaction_time == time(10, 13)
        and atm_tx.atm_location == "LUIS SAA"
        and atm_tx.merchant is None
        and atm_tx.card_number_masked == "************8197"
        and atm_tx.source_account is None
    )

    # Comparar los 40 movimientos previos campo por campo (nuevos campos opcionales = None)
    prev_40_ok = True
    if prev_40_path is not None:
        prev_doc = json.loads(prev_40_path.read_text(encoding="utf-8"))
        prev_by_id = {tx["email_id"]: tx for tx in prev_doc.get("transactions", [])}
        for eid, prev_tx in prev_by_id.items():
            curr_tx = tx_by_id[eid].to_dict()
            for new_field in ("card_number_masked", "merchant", "atm_location"):
                if curr_tx.get(new_field) is not None:
                    prev_40_ok = False
            for field, prev_val in prev_tx.items():
                if curr_tx.get(field) != prev_val:
                    print(f"  [DIFF] email_id={eid} campo={field}: {prev_val!r} vs {curr_tx.get(field)!r}")
                    prev_40_ok = False

    # Exportar conjunto independiente y verificar consistencia + privacidad
    j_path, c_path, t_path = flow.export_financial_results(batch)
    j_data = json.loads(j_path.read_text(encoding="utf-8"))
    t_text = t_path.read_text(encoding="utf-8")
    with c_path.open("r", encoding="utf-8", newline="") as handle:
        csv_rows = list(csv.DictReader(handle))

    exports_ok = (
        len(j_data["transactions"]) == 42
        and len(csv_rows) == 42
        and j_data["summary"]["totals_by_currency_direction"]["USD"]["OUTFLOW"] == "529.84"
        and "USD / OUTFLOW: 529.84" in t_text
    )

    sensitive_tokens: list[str] = []
    for em, cl in zip(emails, classifications):
        if cl.notification_type == NOTIFICATION_SECURITY_OTP:
            sensitive_tokens.extend(re.findall(r"\b\d{6}\b", em.clean_content))
        if cl.notification_type == NOTIFICATION_INTERBANK_TRANSFER:
            sensitive_tokens.extend(re.findall(r"Identificación beneficiario:\s*\|\s*(\d{10})", em.clean_content))

    privacy_ok = all(
        tok not in f.read_text(encoding="utf-8")
        for tok in sensitive_tokens
        for f in (j_path, c_path, t_path)
    )

    unknown_count = sum(1 for c in classifications if c.notification_type == NOTIFICATION_UNKNOWN)
    checks = [
        ("50 correos evaluados", s.unique_processed == 50),
        ("42 movimientos validos (40 + pago debito + retiro cajero)", s.valid_transactions == 42),
        ("7 no transaccionales y 1 pendiente (PAGO_SERVICIOS)", s.skipped_non_transactional == 7 and s.unsupported_type == 1 and pending[0].notification_type == NOTIFICATION_SERVICE_PAYMENT),
        ("0 desconocidos, 0 incompatibles, 0 errores", unknown_count == 0 and s.skipped_incompatible == 0 and s.parse_errors == 0 and s.processing_errors == 0),
        ("Estado del lote PARTIAL", s.status == BatchStatus.PARTIAL),
        ("Total exacto Decimal('529.84')", total_usd == Decimal("529.84")),
        ("Verificacion individual de pago debito y retiro cajero", new_txs_ok),
        ("40 movimientos previos identicos campo por campo", prev_40_ok),
        ("Consistencia entre JSON, CSV y TXT", exports_ok),
        ("Ausencia de OTP y cedulas en exportaciones", privacy_ok),
    ]

    print("\n" + "-" * 78)
    print("VERIFICACIONES FASE 4.7.4:")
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
    print("\nValidacion de Fase 4.7.4 completada correctamente.")


if __name__ == "__main__":
    main()
