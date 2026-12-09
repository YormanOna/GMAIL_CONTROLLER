"""Prueba 8 (Fase 2): Construccion y validacion del modelo estandar EmailMessage."""

import json
from pathlib import Path
import sys

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from config.settings import EXPORTS_DIR
from models.email_message import EmailMessage
from processors.email_pipeline import EmailProcessor


def _list_export_files() -> list[Path]:
    if not EXPORTS_DIR.exists():
        return []
    return sorted(EXPORTS_DIR.glob("raw_*.json")) + sorted(EXPORTS_DIR.glob("mensajes_*.json"))


def _validate_model(item: EmailMessage) -> list[str]:
    issues: list[str] = []
    if not item.id:
        issues.append("id vacio")
    if not item.sender:
        issues.append("sender vacio")
    if item.email_date is None:
        issues.append("email_date es None")
    if not item.original_content:
        issues.append("original_content vacio")
    if not item.clean_content:
        issues.append("clean_content vacio")
    if item.processing_status != "OK":
        issues.append(f"status={item.processing_status}")
    return issues


def main() -> None:
    print("=" * 60)
    print("   FASE 2 - PASO 4: MODELO DE DATOS ESTANDAR (EmailMessage)")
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

    data = json.loads(selected_file.read_text(encoding="utf-8"))
    messages = data.get("messages", [])
    label_name = (data.get("label") or {}).get("name", selected_file.stem)

    processor = EmailProcessor()
    models: list[EmailMessage] = []
    valid_count = 0

    print(f"\nProcesando {len(messages)} mensajes hacia EmailMessage (etiqueta: {label_name})...\n")

    for idx, raw_msg in enumerate(messages, start=1):
        model = processor.process(raw_msg, source_label=label_name)
        models.append(model)
        issues = _validate_model(model)
        if not issues:
            valid_count += 1
        tag = "[OK]" if not issues else f"[WARN: {', '.join(issues)}]"

        fecha_local = model.email_date.strftime("%Y-%m-%d %H:%M:%S %Z") if model.email_date else "No disponible"
        print(f"  #{idx:02d} {tag} ID={model.id}")
        print(f"      Remitente: {model.sender}")
        print(f"      Asunto:    {model.subject}")
        print(f"      Fecha:     {fecha_local}")
        print(
            f"      Contrato:  original={len(model.original_content)} chars | "
            f"limpio={len(model.clean_content)} chars | "
            f"adjuntos={len(model.attachments)} | status={model.processing_status}"
        )
        print("-" * 60)

    out_stem = selected_file.stem.replace("raw_", "").replace("mensajes_", "")
    out_path = EXPORTS_DIR / f"model_{out_stem}.json"
    out_document = {
        "source_file": selected_file.name,
        "source_label": label_name,
        "total_processed": len(models),
        "valid_models": valid_count,
        "emails": [m.to_dict(include_raw_html=False) for m in models],
    }
    out_path.write_text(json.dumps(out_document, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\n[OK] Modelos validos: {valid_count}/{len(models)}")
    print(f"[OK] Contrato EmailMessage exportado en: {out_path}")
    print("     (Nota: en memoria EmailMessage conserva tambien raw_plain, raw_html y original_content completos.)")


if __name__ == "__main__":
    main()
