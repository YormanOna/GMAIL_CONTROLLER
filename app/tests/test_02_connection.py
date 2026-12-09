"""Prueba 2 (Fase 1): Conexion y autenticacion OAuth con Gmail."""

from pathlib import Path
import sys

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from services.gmail_service import GmailService


def _ask_yes_no(prompt: str, default: bool = True) -> bool:
    suffix = " [S/n]: " if default else " [s/N]: "
    answer = input(prompt + suffix).strip().lower()
    if not answer:
        return default
    return answer in {"s", "si", "sí", "y", "yes"}


def main() -> None:
    print("=" * 40)
    print("       CONEXION CON GMAIL")
    print("=" * 40)
    print()

    gmail = GmailService()
    ok, cred_path, message = gmail.check_credentials_file()
    if not ok:
        print(f"[ERROR] {message}")
        sys.exit(1)

    print("[OK] Credenciales encontradas")

    force_reauth = False
    if gmail.has_saved_token():
        print("\nYa existe una sesion guardada en app/credentials/token.json.")
        if _ask_yes_no("Deseas conectar otra cuenta o volver a autorizar en el navegador?", default=False):
            force_reauth = True
    else:
        print("\nSe abrira el navegador para confirmar que la cuenta autoriza acceso de solo lectura a Gmail.")
        if not _ask_yes_no("Deseas continuar con la autenticacion?", default=True):
            print("\nOperacion cancelada por el usuario.")
            return

    try:
        gmail.connect(force_reauth=force_reauth)
        print("[OK] Autenticacion exitosa")
        print("[OK] Servicio Gmail inicializado")

        profile = gmail.get_profile()
        email = profile.get("emailAddress", "Desconocido")
        total_messages = profile.get("messagesTotal", 0)

        print()
        print(f"Correo: {email}")
        print(f"Total de mensajes: {total_messages}")
        print()
        print("Conexion establecida correctamente.")

    except Exception as error:
        print(f"\n[ERROR] No se pudo establecer la conexion con Gmail: {error}")
        sys.exit(1)


if __name__ == "__main__":
    main()
