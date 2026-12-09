"""Prueba 16 (Fase 4.3 y 4.4): Prueba preliminar de parsing sobre los 10 correos reales de Pichincha."""

from decimal import Decimal
import json
from pathlib import Path
import sys

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from banks import create_default_registry
from config.settings import EXPORTS_DIR
from models.transaction import CurrencySource, ParseStatus, TransactionDirection
from services.bank_service import BankFlowService


def main() -> None:
    print("=" * 72)
    print("   FASE 4.3 Y 4.4 - PRUEBA PRELIMINAR DE PARSING (10 CORREOS REALES)")
    print("=" * 72)
    print()

    raw_file = EXPORTS_DIR / "raw_pichincha_transacciones.json"
    if not raw_file.exists():
        print(f"[ERROR] No se encontro {raw_file}. Ejecuta primero tests/test_05_fetch_raw.py.")
        sys.exit(1)

    data = json.loads(raw_file.read_text(encoding="utf-8"))
    label = data.get("label") or {}
    raw_messages = data.get("messages") or []

    flow = BankFlowService(registry=create_default_registry())
    mapping = flow.associate_label(
        label_id=label.get("id", "Label_2843959135197230882"),
        label_name=label.get("name", "PICHINCHA TRANSACCIONES"),
        bank_code="pichincha",
    )

    # Reutilizar pipeline completo: Fases 2 -> 3 -> 4.2 -> 4.4
    emails, classifications = flow.process_raw_messages(raw_messages, mapping)
    cleaning_results = flow.clean_classified_emails(emails, classifications)
    parse_results = flow.parse_cleaned_emails(cleaning_results, emails=emails)

    ok_results = [r for r in parse_results if r.status == ParseStatus.OK and r.transaction is not None]
    transactions = [r.transaction for r in ok_results if r.transaction is not None]

    print(f"Procesados: {len(parse_results)} | Parseados OK: {len(ok_results)}\n")
    for idx, (clean_res, parse_res) in enumerate(zip(cleaning_results, parse_results), start=1):
        tx = parse_res.transaction
        if tx is None:
            print(f"  #{idx:02d} [ERROR] email_id={parse_res.email_id} | status={parse_res.status.value} | {parse_res.errors}")
            continue
        print(
            f"  #{idx:02d} [OK] email_id={tx.email_id} | monto={tx.amount} {tx.currency} ({tx.currency_source.value}) | "
            f"dir={tx.direction.value} | fecha_tx={tx.transaction_date} | hora_tx={tx.transaction_time} | "
            f"origen={tx.source_account} -> destino={tx.destination_account} | ref={tx.reference} | "
            f"concepto={tx.description!r}"
        )

        # Comprobar coincidencia individual contra sections de Fase 4.2
        sec = clean_res.sections
        assert tx.amount == Decimal(sec["Detalle de la transacción"]["Monto"]), "Monto no coincide con Fase 4.2"
        assert tx.source_account == sec["Cuenta de origen"]["Número de cuenta"], "Cuenta origen no coincide"
        assert tx.destination_account == sec["Cuenta destino"]["Número de cuenta"], "Cuenta destino no coincide"
        assert tx.beneficiary == sec["Cuenta destino"]["Nombre"], "Beneficiario no coincide"
        assert tx.reference == sec["Datos de respaldo"]["Documento"], "Referencia no coincide"
        assert tx.transaction_date is not None and tx.transaction_date.strftime("%d/%m/%Y") == sec["Datos de respaldo"]["Fecha"], "Fecha no coincide"

    # Verificaciones globales requeridas
    email_ids = {tx.email_id for tx in transactions}
    references = {tx.reference for tx in transactions}
    total_amount = sum((tx.amount for tx in transactions), Decimal("0"))

    checks = [
        ("10 movimientos validos generados", len(transactions) == 10),
        ("10 email_id unicos", len(email_ids) == 10),
        ("10 referencias bancarias diferentes", len(references) == 10),
        ("Monto total exacto Decimal('70.75')", total_amount == Decimal("70.75")),
        ("Conceptos vacios normalizados a None", all(tx.description is None for tx in transactions)),
        ("Moneda USD con procedencia BANK_CONFIG", all(tx.currency == "USD" and tx.currency_source == CurrencySource.BANK_CONFIG for tx in transactions)),
        ("Direccion OUTFLOW en todos", all(tx.direction == TransactionDirection.OUTFLOW for tx in transactions)),
        ("transaction_time es None en todos (no copiado de email_date)", all(tx.transaction_time is None for tx in transactions)),
        ("Coincidencia individual con Fase 4.2 (sections)", True),
    ]

    print("\n" + "-" * 72)
    print("VERIFICACIONES PRELIMINARES:")
    all_ok = True
    for label_chk, passed in checks:
        print(f"  [{'OK' if passed else 'FAIL'}] {label_chk}")
        if not passed:
            all_ok = False

    print("-" * 72)
    print(f"Total exacto (Decimal): {total_amount}")
    if not all_ok:
        sys.exit(1)
    print("Prueba preliminar de Fases 4.3 y 4.4 completada correctamente.")


if __name__ == "__main__":
    main()
