"""Prueba 3 (Fase 1): Exploracion de etiquetas disponibles en la cuenta Gmail."""

from pathlib import Path
import sys

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from services.gmail_service import GmailService


def main() -> None:
    print("=" * 50)
    print("       ETIQUETAS DISPONIBLES EN GMAIL")
    print("=" * 50)
    print()

    gmail = GmailService()
    if not gmail.has_saved_token():
        print("[ERROR] No hay una sesion activa. Ejecuta primero test_02_connection.py")
        sys.exit(1)

    try:
        gmail.connect()
        profile = gmail.get_profile()
        print(f"[OK] Cuenta conectada: {profile.get('emailAddress')}")
        print("[INFO] Consultando etiquetas personalizadas...\n")

        user_labels = gmail.get_labels(include_system=False, include_details=True)

        if not user_labels:
            print("La cuenta no tiene etiquetas personalizadas creadas.")
            print("Puedes crear etiquetas en Gmail o explorar las etiquetas del sistema.")
            return

        print(f"Se encontraron {len(user_labels)} etiquetas personalizadas:\n")
        print("-" * 50)
        for index, label in enumerate(user_labels, start=1):
            print(f"[{index}] {label['name']}")
            print(f"    ID: {label['id']}")
            print(f"    Tipo: {label['type']}")
            print(f"    Mensajes totales: {label['messages_total']} (No leidos: {label['messages_unread']})")
            print(f"    Hilos totales: {label['threads_total']}")
            print("-" * 50)

        print(f"\nTotal de etiquetas personalizadas: {len(user_labels)}")

    except Exception as error:
        print(f"\n[ERROR] No se pudieron recuperar las etiquetas: {error}")
        sys.exit(1)


if __name__ == "__main__":
    main()
