"""Prueba 18 (Fase 4.5 y 4.6): Integracion completa (regresion 10 correos + muestra ampliada 50 correos)."""

from collections import Counter
import csv
from decimal import Decimal
import json
from pathlib import Path
import sys
import tempfile

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from banks import create_default_registry
from config.settings import DEFAULT_CONSOLE_BATCH_LIMIT, EXPORTS_DIR
from models.transaction import ParseStatus
from services.bank_service import BankFlowService
from services.gmail_service import GmailService


def _run_10_email_regression(flow: BankFlowService) -> None:
    print("=" * 74)
    print("   PARTE A: REGRESION DE LOS 10 CORREOS ORIGINALES DE BANCO PICHINCHA")
    print("=" * 74)

    raw_10 = EXPORTS_DIR / "raw_pichincha_transacciones.json"
    if not raw_10.exists():
        print(f"[ERROR] No se encontro {raw_10}. Ejecuta tests/test_05_fetch_raw.py primero.")
        sys.exit(1)

    meta, raw_messages = flow.load_local_raw_file(raw_10)
    mapping = flow.associate_label(
        label_id=meta["label_id"] or "Label_2843959135197230882",
        label_name=meta["label_name"] or "PICHINCHA TRANSACCIONES",
        bank_code="pichincha",
    )

    batch = flow.run_full_pipeline(
        raw_messages,
        mapping,
        source="local_raw",
        account_email=meta.get("account_email"),
        max_messages=10,
    )
    s = batch.summary
    total_usd = s.totals_by_currency_direction.get("USD", {}).get("OUTFLOW", Decimal("0"))
    unique_refs = {tx.reference for tx in batch.transactions}
    unique_ids = {tx.email_id for tx in batch.transactions}

    assert s.valid_transactions == 10, f"Esperados 10 validos, obtenidos {s.valid_transactions}"
    assert len(unique_ids) == 10, "email_id no unicos"
    assert len(unique_refs) == 10, "referencias no unicas"
    assert total_usd == Decimal("70.75"), f"Total esperado 70.75, obtenido {total_usd}"

    # Verificar consistencia de exportaciones en directorio temporal
    with tempfile.TemporaryDirectory() as tmp:
        j_path, c_path, t_path = flow.export_financial_results(batch, output_dir=Path(tmp))
        j_data = json.loads(j_path.read_text(encoding="utf-8"))
        with c_path.open("r", encoding="utf-8", newline="") as handle:
            csv_rows = list(csv.DictReader(handle))
        assert len(j_data["transactions"]) == 10
        assert len(csv_rows) == 10
        assert t_path.exists()

    print(f"  [OK] 10/10 movimientos validos | 10 email_id unicos | 10 referencias | Total USD: {total_usd}")
    print("  [OK] Consistencia JSON / CSV / TXT verificada sin sobrescribir exportaciones reales.\n")


def _select_index(items: list, prompt: str):
    choice = input(prompt).strip()
    if choice == "0":
        return None
    try:
        idx = int(choice)
    except ValueError:
        print("[ERROR] Ingresa un numero valido.")
        sys.exit(1)
    if not 1 <= idx <= len(items):
        print("[ERROR] Opcion fuera de rango.")
        sys.exit(1)
    return items[idx - 1]


def main() -> None:
    print("=" * 74)
    print("   FASE 4.5 Y 4.6 - INTEGRACION COMPLETA (10 REGRESION + 50 REALES)")
    print("=" * 74)
    print()

    registry = create_default_registry()
    gmail = GmailService()
    flow = BankFlowService(registry=registry, gmail_service=gmail)

    # 1. Regresion obligatoria de los 10 correos originales (sin tocar Gmail)
    _run_10_email_regression(flow)

    # 2. Prueba ampliada con hasta 50 correos reales
    print("=" * 74)
    print(f"   PARTE B: INTEGRACION AMPLIADA (HASTA {DEFAULT_CONSOLE_BATCH_LIMIT} CORREOS REALES)")
    print("=" * 74)

    if not gmail.has_saved_token():
        print("[ERROR] No hay sesion activa de Gmail. Ejecuta primero tests/test_02_connection.py.")
        sys.exit(1)

    gmail.connect()
    profile = gmail.get_profile()
    account_email = profile.get("emailAddress", "desconocido")
    print(f"[OK] Cuenta conectada: {account_email}")

    labels = gmail.get_labels(include_system=False, include_details=True)
    if not labels:
        print("[INFO] No hay etiquetas personalizadas en Gmail.")
        return

    print("\n1) Etiquetas disponibles en Gmail:\n")
    for idx, lbl in enumerate(labels, start=1):
        print(f"  [{idx}] {lbl['name']} (ID: {lbl['id']} | {lbl['messages_total']} msgs)")
    print("  [0] Salir")

    selected_label = _select_index(labels, "\nSelecciona una etiqueta: ")
    if selected_label is None:
        return

    banks = flow.list_available_banks()
    print("\n2) Bancos disponibles (BankRegistry):\n")
    for idx, mod in enumerate(banks, start=1):
        print(f"  [{idx}] {mod.config.name} ({mod.config.code})")
    print("  [0] Salir")

    selected_bank = _select_index(banks, "\nSelecciona el banco asociado: ")
    if selected_bank is None:
        return

    mapping = flow.associate_label(
        label_id=selected_label["id"],
        label_name=selected_label["name"],
        bank_code=selected_bank.config.code,
    )

    limit_input = input(
        f"\nCantidad maxima de mensajes [predeterminado {DEFAULT_CONSOLE_BATCH_LIMIT}]: "
    ).strip()
    limit = int(limit_input) if limit_input.isdigit() and int(limit_input) > 0 else DEFAULT_CONSOLE_BATCH_LIMIT

    print(f"\n[INFO] Descargando hasta {limit} correos RAW desde Gmail (con paginacion)...")
    raw_messages, batch = flow.run_full_pipeline_from_gmail(
        mapping,
        account_email=account_email,
        max_messages=limit,
    )

    # Guardar archivo RAW independiente que NO sobrescriba raw_pichincha_transacciones.json
    label_slug = selected_label["name"].strip().lower().replace(" ", "_")
    raw_50_filename = f"raw_{limit}_{label_slug}.json"
    raw_saved = gmail.export_raw_messages(
        account_email=account_email,
        label_info=selected_label,
        raw_messages=raw_messages,
        custom_filename=raw_50_filename,
    )

    # Exportar resultados financieros finales (JSON, CSV, TXT) con run_id unico
    json_path, csv_path, txt_path = flow.export_financial_results(batch)

    # Comparar movimientos validos contra los IDs de origen recibidos
    raw_ids = {str(m.get("id")) for m in raw_messages if isinstance(m, dict)}
    for tx in batch.transactions:
        assert tx.email_id in raw_ids, f"Movimiento {tx.email_id} no corresponde a ningun mensaje de origen."

    # Resumen detallado
    s = batch.summary
    by_notif_type = Counter(r.notification_type for r in batch.parse_results)
    non_ok = [r for r in batch.parse_results if r.status != ParseStatus.OK]

    print("\n" + "=" * 74)
    print(f"RESUMEN INTEGRACION AMPLIADA ({limit} CORREOS) | RUN ID: {batch.run_id}")
    print("=" * 74)
    print(f"  Estado del lote:          {s.status.value}")
    print(f"  Correos recibidos:        {s.total_received}")
    print(f"  Incluidos tras limite:    {s.within_limit}")
    print(f"  Unicos procesados:        {s.unique_processed}")
    print(f"  Ocurrencias duplicadas:   {s.duplicate_occurrences}")
    print(f"  Movimientos validos (OK): {s.valid_transactions}")
    print(f"  Omitidos (no listos):     {s.skipped_not_ready}")
    print(f"  Incompatibles:            {s.skipped_incompatible}")
    print(f"  No soportados:            {s.unsupported_type}")
    print(f"  Errores de parsing:       {s.parse_errors}")
    print(f"  Errores de procesamiento: {s.processing_errors}")
    print(f"  Por tipo de notificacion: {dict(by_notif_type)}")
    print("-" * 74)
    print("  Totales exactos (Decimal) por moneda y direccion:")
    for currency, dirs in sorted(s.totals_by_currency_direction.items()):
        for direction, total_val in sorted(dirs.items()):
            print(f"    - {currency} / {direction}: {total_val}")

    if non_ok:
        print("-" * 74)
        print(f"  Notificaciones no soportadas / plantillas desconocidas / errores ({len(non_ok)}):")
        for item in non_ok[:15]:
            reason = "; ".join(item.errors) if item.errors else "Sin detalle"
            print(f"    - email_id={item.email_id} | {item.status.value} | tipo={item.notification_type} | {reason}")
        if len(non_ok) > 15:
            print(f"    ... y {len(non_ok) - 15} mas (ver reporte TXT/JSON).")

    if batch.processing_errors:
        print("-" * 74)
        print(f"  Errores generales de procesamiento ({len(batch.processing_errors)}):")
        for err in batch.processing_errors:
            print(f"    - email_id={err['email_id']} | {err['error']}")

    if s.warnings:
        print("-" * 74)
        print(f"  Advertencias ({len(s.warnings)}):")
        for w in s.warnings[:10]:
            print(f"    - {w}")

    print("=" * 74)
    print(f"[OK] RAW independiente ({len(raw_messages)} msgs): {raw_saved}")
    print(f"[OK] Exportacion JSON: {json_path}")
    print(f"[OK] Exportacion CSV:  {csv_path}")
    print(f"[OK] Exportacion TXT:  {txt_path}")
    print("=" * 74)


if __name__ == "__main__":
    main()
