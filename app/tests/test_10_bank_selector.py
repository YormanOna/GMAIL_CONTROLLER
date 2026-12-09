"""Prueba 10 (Fase 3): Seleccion dinamica de etiqueta de Gmail y asociacion con banco."""

from pathlib import Path
import sys

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from banks import create_default_registry
from services.bank_service import BankFlowService
from services.gmail_service import GmailService


def _select_from_list(items: list, prompt: str):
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
    print("=" * 64)
    print("   FASE 3 - PASO 1: SELECTOR DE ETIQUETA Y BANCO")
    print("=" * 64)
    print()

    gmail = GmailService()
    if not gmail.has_saved_token():
        print("[ERROR] No hay una sesion activa. Ejecuta primero tests/test_02_connection.py")
        sys.exit(1)

    gmail.connect()
    profile = gmail.get_profile()
    print(f"[OK] Cuenta conectada: {profile.get('emailAddress')}")

    labels = gmail.get_labels(include_system=False, include_details=True)
    if not labels:
        print("[INFO] La cuenta no tiene etiquetas personalizadas en Gmail.")
        return

    registry = create_default_registry()
    flow = BankFlowService(registry=registry, gmail_service=gmail)
    banks = flow.list_available_banks()

    while True:
        print("\nEtiquetas disponibles en Gmail:\n")
        for idx, label in enumerate(labels, start=1):
            mapped = flow.get_mapping(label["id"])
            tag = f" -> asociada a [{mapped.bank_code}]" if mapped else ""
            print(f"  [{idx}] {label['name']} (ID: {label['id']} | {label['messages_total']} msgs){tag}")
        print("  [0] Finalizar")

        selected_label = _select_from_list(labels, "\nSelecciona una etiqueta de Gmail: ")
        if selected_label is None:
            break

        print("\nBancos disponibles (cargados dinamicamente desde BankRegistry):\n")
        for idx, bank_mod in enumerate(banks, start=1):
            cfg = bank_mod.config
            print(f"  [{idx}] {cfg.name} (codigo: {cfg.code} | moneda: {cfg.default_currency})")
        print("  [0] Cancelar")

        selected_bank = _select_from_list(banks, "\nSelecciona el banco al que pertenece esta etiqueta: ")
        if selected_bank is None:
            continue

        mapping = flow.associate_label(
            label_id=selected_label["id"],
            label_name=selected_label["name"],
            bank_code=selected_bank.config.code,
        )
        cfg = flow.get_bank_config(mapping.bank_code)

        print("\n" + "-" * 64)
        print("[OK] Asociacion creada en sesion (identificada por label_id):")
        print(f"     label_id:   {mapping.label_id}")
        print(f"     label_name: {mapping.label_name}")
        print(f"     bank_code:  {mapping.bank_code}")
        print("\nConfiguracion del banco seleccionado:")
        print(f"     Nombre:     {cfg.name}")
        print(f"     Pais:       {cfg.country} | Moneda: {cfg.default_currency}")
        print(f"     Remitentes: {', '.join(cfg.sender_emails) or 'Ninguno'}")
        print(f"     Dominios:   {', '.join(cfg.sender_domains) or 'Ninguno'}")
        print(f"     Asuntos:    {', '.join(cfg.subject_keywords) or 'Ninguno'}")
        print("-" * 64)

        otra = input("\nDeseas asociar otra etiqueta a un banco? [s/N]: ").strip().lower()
        if otra not in {"s", "si", "sí", "y", "yes"}:
            break

    mappings = flow.list_mappings()
    print("\n" + "=" * 64)
    print(f"RESUMEN DE ASOCIACIONES ACTIVAS ({len(mappings)}):")
    for m in mappings:
        print(f"  - {m.label_name} (ID={m.label_id})  ==>  {m.bank_code}")
    print("=" * 64)


if __name__ == "__main__":
    main()
