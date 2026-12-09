"""Prueba 4 (Fase 1): Obtener y exportar los 10 primeros mensajes por etiqueta."""

from pathlib import Path
import sys

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from config.settings import DEFAULT_SAMPLE_MESSAGES, EXPORTS_DIR
from services.gmail_service import GmailService


def _process_label(gmail: GmailService, account_email: str, label: dict, limit: int) -> None:
    print()
    print("=" * 60)
    print(f"ETIQUETA: {label['name']}")
    print("=" * 60)
    print(f"ID:               {label['id']}")
    print(f"Tipo:             {label['type']}")
    print(f"Mensajes totales: {label['messages_total']} (No leidos: {label['messages_unread']})")
    print(f"Hilos totales:    {label['threads_total']}")
    print("-" * 60)

    print(f"Recuperando los primeros {limit} mensajes...")
    refs = gmail.list_messages_by_label(label["id"], max_results=limit)

    if not refs:
        print("[INFO] Esta etiqueta no contiene mensajes.")
        saved = gmail.export_label_messages(
            account_email=account_email,
            label_info=label,
            messages=[],
        )
        print(f"[OK] Registro guardado en: {saved}")
        return

    detailed_messages: list[dict] = []
    for index, ref in enumerate(refs, start=1):
        msg = gmail.get_message_structure(ref["id"])
        detailed_messages.append(msg)
        headers = msg["headers"]

        print(f"\n  Mensaje #{index}")
        print(f"    ID:        {msg['id']}")
        print(f"    Fecha:     {headers['date']}")
        print(f"    Remitente: {headers['from']}")
        print(f"    Asunto:    {headers['subject']}")
        print(f"    MIME:      {msg['payload_structure'].get('mime_type', '')}")
        print(f"    Snippet:   {msg['snippet'][:100]}")

    saved_path = gmail.export_label_messages(
        account_email=account_email,
        label_info=label,
        messages=detailed_messages,
    )
    print()
    print(f"[OK] {len(detailed_messages)} mensajes exportados en: {saved_path}")


def main() -> None:
    print("=" * 60)
    print("   EXPLORACION DE MENSAJES POR ETIQUETA (PRIMEROS 10)")
    print("=" * 60)
    print()

    gmail = GmailService()
    if not gmail.has_saved_token():
        print("[ERROR] No hay una sesion activa. Ejecuta primero test_02_connection.py")
        sys.exit(1)

    try:
        gmail.connect()
        profile = gmail.get_profile()
        account_email = profile.get("emailAddress", "desconocido")
        print(f"[OK] Cuenta conectada: {account_email}")

        labels = gmail.get_labels(include_system=False, include_details=True)
        if not labels:
            print("\nLa cuenta no tiene etiquetas personalizadas disponibles.")
            return

        print("\nEtiquetas disponibles:\n")
        for index, label in enumerate(labels, start=1):
            print(f"  [{index}] {label['name']} ({label['messages_total']} mensajes)")
        print("  [T] Todas las etiquetas (10 primeros mensajes de cada una)")
        print("  [0] Salir")

        choice = input("\nSelecciona una opcion: ").strip().upper()
        if choice == "0":
            print("Saliendo.")
            return

        if choice == "T":
            selected = labels
        else:
            try:
                idx = int(choice)
            except ValueError:
                print("[ERROR] Opcion no valida. Ingresa un numero o 'T'.")
                sys.exit(1)
            if not 1 <= idx <= len(labels):
                print("[ERROR] El numero ingresado no corresponde a ninguna etiqueta.")
                sys.exit(1)
            selected = [labels[idx - 1]]

        for label in selected:
            _process_label(gmail, account_email, label, limit=DEFAULT_SAMPLE_MESSAGES)

        print()
        print("=" * 60)
        print(f"Exploracion finalizada. Archivos guardados en: {EXPORTS_DIR}")
        print("=" * 60)

    except Exception as error:
        print(f"\n[ERROR] Error durante la exploracion de mensajes: {error}")
        sys.exit(1)


if __name__ == "__main__":
    main()
