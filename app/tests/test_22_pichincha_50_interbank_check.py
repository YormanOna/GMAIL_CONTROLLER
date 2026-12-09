"""Prueba 22 (Fase 4.7.3): Validacion offline de los 50 correos reales con transferencias interbancarias."""

import csv
from decimal import Decimal
import json
from pathlib import Path
import re
import sys

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from banks import create_default_registry
from banks.pichincha import NOTIFICATION_INTERBANK_TRANSFER, NOTIFICATION_SECURITY_OTP
from config.settings import EXPORTS_DIR
from models.bank import NOTIFICATION_TRANSFER_SENT, NOTIFICATION_UNKNOWN
from models.transaction import BatchStatus, CurrencySource, TransactionDirection, TransactionType
from services.bank_service import BankFlowService


def main() -> None:
    print("=" * 78)
    print("   FASE 4.7.3 - VALIDACION OFFLINE DE 50 CORREOS (38 + 2 INTERBANCARIAS)")
    print("=" * 78)
    print()

    raw_50_path = EXPORTS_DIR / "raw_50_pichincha_transacciones.json"
    prev_tx_path = EXPORTS_DIR / "transactions_pichincha_pichincha_transacciones_97230882_20261208_154138_966.json"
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

    interbank_txs = [tx for tx in batch.transactions if tx.notification_type == NOTIFICATION_INTERBANK_TRANSFER]
    sent_txs = [tx for tx in batch.transactions if tx.notification_type == NOTIFICATION_TRANSFER_SENT]

    print("Resumen del lote (50 correos reales):")
    print(f"  Estado del lote:             {s.status.value}")
    print(f"  Correos evaluados:           {s.unique_processed}")
    print(f"  Movimientos validos (OK):    {s.valid_transactions} ({len(sent_txs)} enviadas + {len(interbank_txs)} interbancarias)")
    print(f"  No transaccionales omitidos: {s.skipped_non_transactional}")
    print(f"  Pendientes de parser:        {s.unsupported_type}")
    print(f"  Incompatibles / errores:     {s.skipped_incompatible} / {s.parse_errors} / {s.processing_errors}")
    print(f"  Total USD / OUTFLOW:         {total_usd}")

    print("\nNuevos movimientos interbancarios extraidos:")
    for tx in interbank_txs:
        print(
            f"  - email_id={tx.email_id} | monto={tx.amount} {tx.currency} ({tx.currency_source.value}) | "
            f"dir={tx.direction.value} | banco_destino={tx.destination_bank} | "
            f"{tx.source_account} -> {tx.destination_account} | ref={tx.reference} | "
            f"fecha_tx={tx.transaction_date} | hora_tx={tx.transaction_time} | concepto={tx.description!r}"
        )

    # 1. Verificar individualmente los 2 movimientos interbancarios esperados
    ib_by_id = {tx.email_id: tx for tx in interbank_txs}
    tx_a = ib_by_id.get("1a2478fcc1816504")
    tx_b = ib_by_id.get("1a232979a3f26e2d")
    ib_checks_ok = (
        tx_a is not None
        and tx_a.amount == Decimal("2.15")
        and tx_a.reference == "33786177"
        and tx_a.destination_bank == "DE UNA"
        and tx_a.currency_source == CurrencySource.EXTRACTED
        and tx_a.direction == TransactionDirection.OUTFLOW
        and tx_a.transaction_type == TransactionType.TRANSFER
        and tx_a.transaction_time is None
        and tx_a.description is None
        and tx_b is not None
        and tx_b.amount == Decimal("8")
        and tx_b.reference == "36218740"
        and tx_b.destination_bank == "DE UNA"
        and tx_b.currency_source == CurrencySource.EXTRACTED
        and tx_b.direction == TransactionDirection.OUTFLOW
        and tx_b.transaction_type == TransactionType.TRANSFER
        and tx_b.transaction_time is None
        and tx_b.description is None
    )

    # 2. Comparar campo por campo los 38 movimientos anteriores (permitiendo solo destination_bank=None)
    prev_38_ok = True
    if prev_tx_path.exists():
        prev_doc = json.loads(prev_tx_path.read_text(encoding="utf-8"))
        prev_by_id = {tx["email_id"]: tx for tx in prev_doc.get("transactions", [])}
        curr_sent_by_id = {tx.email_id: tx.to_dict() for tx in sent_txs}
        if set(prev_by_id.keys()) != set(curr_sent_by_id.keys()):
            prev_38_ok = False
        else:
            for eid, prev_tx in prev_by_id.items():
                curr_tx = curr_sent_by_id[eid]
                if curr_tx.get("destination_bank") is not None:
                    prev_38_ok = False
                for field, prev_val in prev_tx.items():
                    if curr_tx.get(field) != prev_val:
                        print(f"  [DIFF] email_id={eid} campo={field}: {prev_val!r} vs {curr_tx.get(field)!r}")
                        prev_38_ok = False

    # 3. Exportar conjunto financiero independiente y validar consistencia + privacidad
    j_path, c_path, t_path = flow.export_financial_results(batch)
    j_text = j_path.read_text(encoding="utf-8")
    t_text = t_path.read_text(encoding="utf-8")
    j_data = json.loads(j_text)
    with c_path.open("r", encoding="utf-8", newline="") as handle:
        csv_rows = list(csv.DictReader(handle))

    exports_consistent = (
        len(j_data["transactions"]) == 40
        and len(csv_rows) == 40
        and j_data["summary"]["totals_by_currency_direction"]["USD"]["OUTFLOW"] == "464.85"
        and "USD / OUTFLOW: 464.85" in t_text
    )

    # Verificar ausencia de OTP y de cedulas de beneficiarios en exportaciones
    sensitive_tokens: list[str] = []
    for em, cl in zip(emails, classifications):
        if cl.notification_type == NOTIFICATION_SECURITY_OTP:
            sensitive_tokens.extend(re.findall(r"\b\d{6}\b", em.clean_content))
        if cl.notification_type == NOTIFICATION_INTERBANK_TRANSFER:
            for match in re.findall(r"Identificación beneficiario:\s*\|\s*(\d{10})", em.clean_content):
                sensitive_tokens.append(match)

    privacy_ok = all(
        token not in f.read_text(encoding="utf-8")
        for token in sensitive_tokens
        for f in (j_path, c_path, t_path)
    )

    unknown_count = sum(1 for c in classifications if c.notification_type == NOTIFICATION_UNKNOWN)
    checks = [
        ("50 correos evaluados", s.unique_processed == 50),
        ("40 movimientos validos (38 + 2)", s.valid_transactions == 40 and len(sent_txs) == 38 and len(interbank_txs) == 2),
        ("7 no transaccionales y 3 pendientes de parser", s.skipped_non_transactional == 7 and s.unsupported_type == 3),
        ("0 desconocidos, 0 incompatibles, 0 errores", unknown_count == 0 and s.skipped_incompatible == 0 and s.parse_errors == 0 and s.processing_errors == 0),
        ("Estado del lote PARTIAL", s.status == BatchStatus.PARTIAL),
        ("Total exacto Decimal('464.85')", total_usd == Decimal("464.85")),
        ("Verificacion individual de los 2 movimientos interbancarios", ib_checks_ok),
        ("38 movimientos previos identicos (con destination_bank=None)", prev_38_ok),
        ("Consistencia entre JSON, CSV y TXT", exports_consistent),
        ("Ausencia de OTP y cedulas de beneficiarios en exportaciones", privacy_ok),
    ]

    print("\n" + "-" * 78)
    print("VERIFICACIONES FASE 4.7.3:")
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
    print("\nValidacion de Fase 4.7.3 completada correctamente.")


if __name__ == "__main__":
    main()
