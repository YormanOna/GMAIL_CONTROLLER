"""Prueba 13 (Fase 4.2): Limpieza especifica bancaria con flujo etiqueta -> banco."""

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
    print("=" * 68)
    print("   FASE 4.2 - LIMPIEZA ESPECIFICA POR BANCO Y TIPO DE NOTIFICACION")
    print("=" * 68)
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
        print("-" * 68)
        print(f"[OK] Asociacion: {mapping.label_name} (ID={mapping.label_id}) -> {selected_bank.config.name}")
        print(f"[INFO] Procesando los primeros {DEFAULT_SAMPLE_MESSAGES} mensajes (Fases 1-3 + Limpieza 4.2)...")
        print("-" * 68)

        emails, classifications = flow.process_label_from_gmail(
            mapping,
            max_results=DEFAULT_SAMPLE_MESSAGES,
        )
        if not emails:
            print("\n[INFO] La etiqueta seleccionada no contiene mensajes.")
            return

        cleaning_results = flow.clean_classified_emails(emails, classifications)

        for idx, item in enumerate(cleaning_results, start=1):
            print(f"\n  #{idx:02d} email_id={item.email_id}")
            print(
                f"      Estado: {item.status} | Listo parsing: {'Si' if item.ready_for_parsing else 'No'} | "
                f"Tipo: {item.notification_type} | Plantilla: {item.template_name or 'N/A'}"
            )
            print(
                f"      Tamanos: HTML={item.raw_html_length} -> Generico={item.generic_clean_length} -> "
                f"Especifico={item.specific_clean_length} chars"
            )
            if item.warnings:
                print(f"      Advertencias: {'; '.join(item.warnings)}")
            if idx <= 2 and item.specific_clean_content:
                print("      Vista previa limpia especifica:")
                for line in item.specific_clean_content.splitlines():
                    print(f"        | {line}")

        summary = flow.summarize_cleaning(cleaning_results)
        txt_path, json_path = flow.export_specific_cleaning(
            mapping=mapping,
            emails=emails,
            classifications=classifications,
            cleaning_results=cleaning_results,
        )

        print("\n" + "=" * 68)
        print("RESUMEN DE LIMPIEZA ESPECIFICA (FASE 4.2)")
        print("=" * 68)
        print(f"  Mensajes procesados:       {summary['total']}")
        print(f"  Listos para parsing (OK):  {summary['ready_for_parsing']}")
        print(f"  Con advertencias:          {summary['with_warnings']}")
        print(f"  Por estado:                {summary['by_status']}")
        print(f"\n[OK] Exportacion TXT:  {txt_path}")
        print(f"[OK] Exportacion JSON: {json_path}")

    except Exception as error:
        print(f"\n[ERROR] Fallo la limpieza especifica: {error}")
        sys.exit(1)


if __name__ == "__main__":
    main()
