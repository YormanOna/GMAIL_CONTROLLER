"""Prueba 1 (Fase 1): Verificacion de credenciales OAuth para Gmail."""

from pathlib import Path
import sys

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from config.settings import CREDENTIALS_FILE, SCOPES, TOKEN_FILE
from services.gmail_service import GmailService


def main() -> None:
    print("=" * 40)
    print("   VERIFICACION DE CREDENCIALES")
    print("=" * 40)
    print()

    gmail = GmailService()
    ok, cred_path, message = gmail.check_credentials_file()

    if not ok:
        print(f"[ERROR] {message}")
        print(f"\nColoca tu archivo OAuth en: {CREDENTIALS_FILE}")
        sys.exit(1)

    print(f"[OK] Credenciales encontradas: {cred_path}")
    print(f"[OK] Estructura OAuth valida ({message})")
    print(f"[OK] Permisos configurados (solo lectura): {', '.join(SCOPES)}")

    if gmail.has_saved_token():
        print(f"[INFO] Token existente encontrado en: {TOKEN_FILE}")
    else:
        print(f"[INFO] Aun no existe token guardado en: {TOKEN_FILE}")
        print("       Se solicitara autorizacion OAuth en la siguiente prueba.")

    print("\nVerificacion de credenciales completada correctamente.")


if __name__ == "__main__":
    main()
