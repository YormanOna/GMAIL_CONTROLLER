"""Prueba 20 (Fase 4.7.2): Validacion offline de clasificacion ampliada sobre los 50 correos reales."""

from collections import Counter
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
    NOTIFICATION_CREDIT_CARD_INFO,
    NOTIFICATION_DEBIT_ATM_WITHDRAWAL,
    NOTIFICATION_DEBIT_CARD_PAYMENT,
    NOTIFICATION_DEBIT_INSUFFICIENT_FUNDS,
    NOTIFICATION_INTERBANK_TRANSFER,
    NOTIFICATION_SECURITY_OTP,
    NOTIFICATION_SERVICE_PAYMENT,
)
from config.settings import EXPORTS_DIR
from models.bank import NOTIFICATION_TRANSFER_SENT, NOTIFICATION_UNKNOWN
from models.transaction import BatchStatus
from services.bank_service import BankFlowService


def main() -> None:
    print("=" * 76)
    print("   FASE 4.7.2 - VALIDACION OFFLINE DE CLASIFICACION (50 CORREOS REALES)")
    print("=" * 76)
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

    # 1. Clasificacion y flujo financiero completo (100% offline, sin Gmail)
    emails, classifications = flow.process_raw_messages(raw_messages, mapping)
    batch = flow.run_full_pipeline(
        raw_messages,
        mapping,
        source="local_raw",
        account_email=meta.get("account_email"),
        max_messages=50,
    )

    by_type = Counter(c.notification_type for c in classifications)
    s = batch.summary
    total_usd = s.totals_by_currency_direction.get("USD", {}).get("OUTFLOW", Decimal("0"))

    print("Desglose de clasificacion (50 mensajes):")
    for ntype, count in sorted(by_type.items()):
        print(f"  - {ntype}: {count}")

    print("\nResumen del flujo financiero:")
    print(f"  Estado del lote:             {s.status.value}")
    print(f"  Movimientos validos (OK):    {s.valid_transactions}")
    print(f"  Transaccionales sin parser:  {s.unsupported_type}")
    print(f"  No transaccionales omitidos: {s.skipped_non_transactional}")
    print(f"  Incompatibles:               {s.skipped_incompatible}")
    print(f"  Errores parsing/proceso:     {s.parse_errors} / {s.processing_errors}")
    print(f"  Total USD / OUTFLOW:         {total_usd}")

    # 2. Verificaciones exactas requeridas
    expected_counts = {
        NOTIFICATION_TRANSFER_SENT: 38,
        NOTIFICATION_INTERBANK_TRANSFER: 2,
        NOTIFICATION_DEBIT_CARD_PAYMENT: 1,
        NOTIFICATION_DEBIT_ATM_WITHDRAWAL: 1,
        NOTIFICATION_SERVICE_PAYMENT: 1,
        NOTIFICATION_DEBIT_INSUFFICIENT_FUNDS: 5,
        NOTIFICATION_CREDIT_CARD_INFO: 1,
        NOTIFICATION_SECURITY_OTP: 1,
    }
    checks = [
        ("50 mensajes evaluados", s.unique_processed == 50),
        ("Desglose exacto de los 8 tipos", dict(by_type) == expected_counts),
        ("0 mensajes DESCONOCIDA", by_type.get(NOTIFICATION_UNKNOWN, 0) == 0),
        ("38 movimientos validos", s.valid_transactions == 38),
        ("5 transaccionales pendientes de parser", s.unsupported_type == 5),
        ("7 no transaccionales correctamente omitidos", s.skipped_non_transactional == 7),
        ("0 incompatibles, 0 errores parsing/proceso", s.skipped_incompatible == 0 and s.parse_errors == 0 and s.processing_errors == 0),
        ("Estado del lote PARTIAL", s.status == BatchStatus.PARTIAL),
        ("Total exacto Decimal('454.70')", total_usd == Decimal("454.70")),
    ]

    # 3. Comparacion individual de los 38 movimientos validos contra la ejecucion anterior
    individual_match = True
    if prev_tx_path.exists():
        prev_doc = json.loads(prev_tx_path.read_text(encoding="utf-8"))
        prev_by_id = {tx["email_id"]: tx for tx in prev_doc.get("transactions", [])}
        curr_by_id = {tx.email_id: tx.to_dict() for tx in batch.transactions}
        if set(prev_by_id.keys()) != set(curr_by_id.keys()):
            individual_match = False
        else:
            compare_fields = (
                "email_id", "bank_code", "notification_type", "transaction_type",
                "direction", "amount", "currency", "currency_source",
                "source_account", "destination_account", "beneficiary",
                "description", "reference", "transaction_date", "transaction_time",
            )
            for eid, prev_tx in prev_by_id.items():
                curr_tx = curr_by_id[eid]
                for field in compare_fields:
                    if prev_tx.get(field) != curr_tx.get(field):
                        print(f"  [DIFF] email_id={eid} campo={field}: {prev_tx.get(field)!r} vs {curr_tx.get(field)!r}")
                        individual_match = False
        checks.append(("Coincidencia individual de los 38 movimientos con ejecucion anterior", individual_match))
    else:
        print(f"  [INFO] No se encontro {prev_tx_path.name} para comparacion individual.")

    # 4. Generar exportaciones independientes y comprobar ausencia de codigos OTP
    cls_txt, cls_json = flow.export_results(mapping=mapping, classifications=classifications)
    fin_json, fin_csv, fin_txt = flow.export_financial_results(batch)

    # Extraer cualquier codigo OTP del correo de seguridad (solo en memoria para verificar que NO se filtro)
    otp_codes: list[str] = []
    for em, cl in zip(emails, classifications):
        if cl.notification_type == NOTIFICATION_SECURITY_OTP:
            otp_codes.extend(re.findall(r"\b\d{6}\b", em.clean_content))

    otp_safe = True
    for fpath in (cls_txt, cls_json, fin_json, fin_csv, fin_txt):
        text = fpath.read_text(encoding="utf-8")
        for code in otp_codes:
            if code in text:
                otp_safe = False
    checks.append(("Ausencia total de codigos OTP en exportaciones", otp_safe))

    print("\n" + "-" * 76)
    print("VERIFICACIONES FASE 4.7.2:")
    all_ok = True
    for title, ok in checks:
        print(f"  [{'OK' if ok else 'FAIL'}] {title}")
        if not ok:
            all_ok = False

    print("-" * 76)
    print(f"[OK] Clasificacion TXT:  {cls_txt}")
    print(f"[OK] Clasificacion JSON: {cls_json}")
    print(f"[OK] Financiero JSON:    {fin_json}")
    print(f"[OK] Financiero CSV:     {fin_csv}")
    print(f"[OK] Financiero TXT:     {fin_txt}")
    if not all_ok:
        sys.exit(1)
    print("\nValidacion de Fase 4.7.2 completada correctamente.")


if __name__ == "__main__":
    main()
