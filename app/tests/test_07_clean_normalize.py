"""Prueba 7 (Fase 2): Limpieza y normalizacion conservadora de contenido."""

import json
from pathlib import Path
import sys

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from config.settings import EXPORTS_DIR
from processors.email_cleaner import EmailCleaner
from processors.email_decoder import EmailDecoder


def _list_export_files() -> list[Path]:
    if not EXPORTS_DIR.exists():
        return []
    return sorted(EXPORTS_DIR.glob("raw_*.json")) + sorted(EXPORTS_DIR.glob("mensajes_*.json"))


def main() -> None:
    print("=" * 60)
    print("   FASE 2 - PASO 3: LIMPIEZA Y NORMALIZACION")
    print("=" * 60)
    print()

    files = _list_export_files()
    if not files:
        print(f"[ERROR] No hay archivos exportados en {EXPORTS_DIR}.")
        print("Ejecuta primero tests/test_05_fetch_raw.py (o tests/test_04_label_messages.py).")
        sys.exit(1)

    print("Archivos locales disponibles:\n")
    for idx, path in enumerate(files, start=1):
        print(f"  [{idx}] {path.name}")
    print("  [0] Salir")

    choice = input("\nSelecciona un archivo: ").strip()
    if choice == "0":
        return
    try:
        selected_file = files[int(choice) - 1]
    except (ValueError, IndexError):
        print("[ERROR] Opcion no valida.")
        sys.exit(1)

    decoder = EmailDecoder()
    cleaner = EmailCleaner()

    data = json.loads(selected_file.read_text(encoding="utf-8"))
    messages = data.get("messages", [])
    label_name = (data.get("label") or {}).get("name", selected_file.stem)

    print(f"\nLimpiando {len(messages)} mensajes de '{label_name}'...\n")

    txt_sections: list[str] = []
    for idx, raw_msg in enumerate(messages, start=1):
        decoded = decoder.decode(raw_msg)
        clean_text = cleaner.clean(decoded.original_content, mime_type=decoded.selected_mime_type)
        lines = clean_text.splitlines()

        print(f"  Mensaje #{idx:02d} | ID={decoded.id} | fuente={decoded.selected_mime_type}")
        print(
            f"    Original: {len(decoded.original_content)} chars -> "
            f"Limpio: {len(clean_text)} chars ({len(lines)} lineas)"
        )
        print("    Vista previa (primeras 12 lineas limpias):")
        for preview_line in lines[:12]:
            print(f"      | {preview_line}")
        if len(lines) > 12:
            print(f"      | ... ({len(lines) - 12} lineas adicionales)")
        print("-" * 60)

        section = (
            f"{'=' * 70}\n"
            f"MENSAJE #{idx} | ID: {decoded.id}\n"
            f"REMITENTE: {decoded.sender}\n"
            f"ASUNTO: {decoded.subject}\n"
            f"FECHA HEADER: {decoded.date_header}\n"
            f"FUENTE: {decoded.selected_mime_type}\n"
            f"{'-' * 70}\n"
            f"{clean_text}\n"
        )
        txt_sections.append(section)

    out_stem = selected_file.stem.replace("raw_", "").replace("mensajes_", "")
    out_path = EXPORTS_DIR / f"clean_{out_stem}.txt"
    out_path.write_text("\n".join(txt_sections), encoding="utf-8")

    print(f"\n[OK] Limpieza finalizada ({len(messages)} mensajes).")
    print(f"[OK] Texto limpio completo guardado para inspeccion en: {out_path}")


if __name__ == "__main__":
    main()
