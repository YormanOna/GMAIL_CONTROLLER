"""Prueba 5 (Fase 2): Obtener contenido completo (RAW) de correos y guardarlo localmente."""

from pathlib import Path
import sys

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from config.settings import DEFAULT_SAMPLE_MESSAGES, EXPORTS_DIR
from services.gmail_service import GmailService


def _validate_raw_structure(raw_msg: dict) -> tuple[bool, list[str]]:
    missing: list[str] = []
    for field in ("id", "threadId", "internalDate", "raw"):
        if not raw_msg.get(field):
            missing.append(field)
    return len(missing) == 0, missing


def _fetch_label_raw(gmail: GmailService, account_email: str, label: dict, limit: int) -> None:
    print()
    print("=" * 60)
    print(f"OBTENCION RAW - ETIQUETA: {label['name']}")
    print("=" * 60)

    refs = gmail.list_messages_by_label(label["id"], max_results=limit)
    if not refs:
        print("[INFO] La etiqueta no tiene mensajes.")
        return

    raw_messages: list[dict] = []
    valid_count = 0

    for index, ref in enumerate(refs, start=1):
        raw_msg = gmail.get_message_raw(ref["id"])
        raw_messages.append(raw_msg)
        ok, missing = _validate_raw_structure(raw_msg)
        if ok:
            valid_count += 1
        status_tag = "[OK]" if ok else f"[WARN falta: {', '.join(missing)}]"
        raw_len = len(raw_msg.get("raw", ""))
        size_est = raw_msg.get("sizeEstimate", 0)

        print(
            f"  #{index:02d} {status_tag} ID={raw_msg['id']} | "
            f"sizeEstimate={size_est} B | raw_b64={raw_len} chars"
        )

    saved_path = gmail.export_raw_messages(
        account_email=account_email,
        label_info=label,
        raw_messages=raw_messages,
    )
    print("-" * 60)
    print(f"[OK] Mensajes validos para decodificar: {valid_count}/{len(raw_messages)}")
    print(f"[OK] Contenido RAW guardado en: {saved_path}")


def main() -> None:
    print("=" * 60)
    print("   FASE 2 - PASO 1: CONTENIDO COMPLETO (RAW) DE CORREOS")
    print("=" * 60)
    print()

    gmail = GmailService()
    if not gmail.has_saved_token():
        print("[ERROR] No hay una sesion activa. Ejecuta primero tests/test_02_connection.py")
        sys.exit(1)

    try:
        gmail.connect()
        profile = gmail.get_profile()
        account_email = profile.get("emailAddress", "desconocido")
        print(f"[OK] Cuenta conectada: {account_email}")

        labels = gmail.get_labels(include_system=False, include_details=True)
        if not labels:
            print("\nNo hay etiquetas personalizadas disponibles.")
            return

        print("\nEtiquetas disponibles:\n")
        for index, label in enumerate(labels, start=1):
            print(f"  [{index}] {label['name']} ({label['messages_total']} mensajes)")
        print("  [T] Todas las etiquetas")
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
                print("[ERROR] Opcion no valida.")
                sys.exit(1)
            if not 1 <= idx <= len(labels):
                print("[ERROR] Numero fuera de rango.")
                sys.exit(1)
            selected = [labels[idx - 1]]

        for label in selected:
            _fetch_label_raw(gmail, account_email, label, limit=DEFAULT_SAMPLE_MESSAGES)

        print()
        print(f"Archivos RAW disponibles en: {EXPORTS_DIR}")

    except Exception as error:
        print(f"\n[ERROR] Fallo la obtencion de contenido RAW: {error}")
        sys.exit(1)


if __name__ == "__main__":
    main()
