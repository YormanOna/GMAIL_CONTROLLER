"""Prueba 11 (Fase 3): Validacion y clasificacion de los primeros 10 mensajes de una etiqueta."""

from pathlib import Path
import sys

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from banks import create_default_registry
from config.settings import DEFAULT_SAMPLE_MESSAGES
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
    print("=" * 66)
    print("   FASE 3 - PASO 2: VALIDACION Y CLASIFICACION BANCARIA")
    print("=" * 66)
    print()

    gmail = GmailService()
    if not gmail.has_saved_token():
        print("[ERROR] No hay una sesion activa. Ejecuta primero tests/test_02_connection.py")
        sys.exit(1)

    try:
        gmail.connect()
        profile = gmail.get_profile()
        print(f"[OK] Cuenta conectada: {profile.get('emailAddress')}")

        labels = gmail.get_labels(include_system=False, include_details=True)
        if not labels:
            print("[INFO] No hay etiquetas personalizadas en Gmail.")
            return

        print("\n1) Etiquetas disponibles en Gmail:\n")
        for idx, label in enumerate(labels, start=1):
            print(f"  [{idx}] {label['name']} (ID: {label['id']} | {label['messages_total']} mensajes)")
        print("  [0] Salir")

        selected_label = _select_from_list(labels, "\nSelecciona una etiqueta: ")
        if selected_label is None:
            return

        registry = create_default_registry()
        flow = BankFlowService(registry=registry, gmail_service=gmail)
        banks = flow.list_available_banks()

        print("\n2) Bancos disponibles (BankRegistry):\n")
        for idx, bank_mod in enumerate(banks, start=1):
            print(f"  [{idx}] {bank_mod.config.name} ({bank_mod.config.code})")
        print("  [0] Salir")

        selected_bank = _select_from_list(banks, "\nSelecciona el banco asociado a la etiqueta: ")
        if selected_bank is None:
            return

        mapping = flow.associate_label(
            label_id=selected_label["id"],
            label_name=selected_label["name"],
            bank_code=selected_bank.config.code,
        )

        print()
        print("-" * 66)
        print(f"[OK] Asociacion: {mapping.label_name} (ID={mapping.label_id}) -> {selected_bank.config.name}")
        print(f"[INFO] Obteniendo y procesando los primeros {DEFAULT_SAMPLE_MESSAGES} mensajes desde Gmail...")
        print("-" * 66)

        emails, classifications = flow.process_label_from_gmail(
            mapping,
            max_results=DEFAULT_SAMPLE_MESSAGES,
        )

        if not classifications:
            print("\n[INFO] La etiqueta seleccionada no contiene mensajes.")
            return

        for idx, item in enumerate(classifications, start=1):
            fecha = (
                item.email_date.strftime("%Y-%m-%d %H:%M:%S %Z")
                if item.email_date
                else "No disponible"
            )
            signals = ", ".join(item.validation.matched_signals) or "ninguna"
            print(f"\n  #{idx:02d} email_id={item.email_id}")
            print(f"      Validacion:   [{item.validation.status}] (senales: {signals})")
            print(f"      Tipo:         {item.notification_type} | soportado={'Si' if item.is_supported else 'No'}")
            print(f"      Motivo:       {item.reason}")
            print(f"      Remitente:    {item.sender}")
            print(f"      Fecha correo: {fecha}")
            print(f"      Original:     conservado={'Si' if item.has_original_content else 'No'} | limpio={item.clean_content_length} chars")

        summary = flow.summarize(classifications)
        txt_path, json_path = flow.export_results(
            mapping=mapping,
            classifications=classifications,
        )

        print("\n" + "=" * 66)
        print("RESUMEN DE CLASIFICACION")
        print("=" * 66)
        print(f"  Mensajes procesados:  {summary['total']} (originales en memoria: {len(emails)})")
        print(f"  Soportados Fase 3:    {summary['supported']}")
        print(f"  Por validacion:       {summary['by_validation']}")
        print(f"  Por tipo:             {summary['by_notification_type']}")
        print(f"\n[OK] Exportacion TXT:  {txt_path}")
        print(f"[OK] Exportacion JSON: {json_path}")

    except Exception as error:
        print(f"\n[ERROR] Fallo el flujo de clasificacion bancaria: {error}")
        sys.exit(1)


if __name__ == "__main__":
    main()
