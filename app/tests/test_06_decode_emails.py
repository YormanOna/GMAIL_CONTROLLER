"""Prueba 6 (Fase 2): Decodificacion de correos (Base64 URL-safe, MIME anidado, charsets, adjuntos)."""

import base64
from email.message import EmailMessage as StdEmailMessage
import json
from pathlib import Path
import sys

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from config.settings import EXPORTS_DIR
from processors.email_decoder import EmailDecoder


def _format_mime_tree(node: dict, indent: int = 4) -> list[str]:
    lines: list[str] = []
    prefix = " " * indent
    mime = node.get("mime_type", "unknown")
    extras: list[str] = []
    if node.get("charset"):
        extras.append(f"charset={node['charset']}")
    if node.get("filename"):
        extras.append(f"archivo={node['filename']}")
    if "size" in node and not node.get("parts"):
        extras.append(f"{node['size']} B")
    extra_str = f" ({', '.join(extras)})" if extras else ""
    lines.append(f"{prefix}- {mime}{extra_str}")
    for child in node.get("parts", []) or []:
        lines.extend(_format_mime_tree(child, indent + 2))
    return lines


def _run_synthetic_edge_cases(decoder: EmailDecoder) -> bool:
    """Verifica casos complejos de MIME/charset/adjuntos/imagenes sin tocar Gmail."""
    print("-" * 60)
    print("PRUEBAS DE CASOS BORDE (Base64 sin padding, ISO-8859-1, MIME anidado, imagen + PDF)")
    print("-" * 60)

    msg = StdEmailMessage()
    msg["From"] = "Banco Prueba <notificaciones@banco.ec>"
    msg["To"] = "usuario@ejemplo.com"
    msg["Subject"] = "Confirmación de débito — Operación #42"
    msg["Date"] = "Tue, 08 Dec 2026 09:00:00 -0500"

    # Cuerpo alternativo (texto plano en latin-1 + HTML con tildes e imagen embebida)
    msg.set_content("Hola, notificación en texto plano: café, año, ñandú, $12.50.", charset="iso-8859-1")
    msg.add_alternative(
        "<html><body><p>Confirmación de <b>débito</b>: $12.50</p><img src='cid:logo1'></body></html>",
        subtype="html",
        charset="utf-8",
    )
    # Imagen inline + PDF adjunto -> fuerza multipart/mixed -> multipart/related -> multipart/alternative
    html_part = msg.get_payload()[1]
    html_part.add_related(b"\x89PNG\r\n\x1a\nFAKEPNG", maintype="image", subtype="png", cid="logo1", filename="logo.png")
    msg.add_attachment(b"%PDF-1.4 FAKEPDF", maintype="application", subtype="pdf", filename="comprobante.pdf")

    # Codificar en Base64 URL-safe eliminando '=' para probar auto-padding
    raw_b64_no_pad = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii").rstrip("=")
    decoded = decoder.decode({"id": "sintetico_001", "raw": raw_b64_no_pad})

    checks = [
        ("Asunto con tildes decodificado", "Confirmación" in decoded.subject and "débito" in decoded.subject),
        ("Texto plano ISO-8859-1 con tildes", "café" in decoded.raw_plain and "ñandú" in decoded.raw_plain),
        ("HTML decodificado preservado", "<b>débito</b>" in decoded.raw_html),
        ("Adjunto PDF detectado", any(a.filename == "comprobante.pdf" and not a.is_inline for a in decoded.attachments)),
        ("Imagen embebida detectada", any(a.mime_type == "image/png" and a.is_inline for a in decoded.attachments)),
    ]

    all_ok = True
    for label, passed in checks:
        tag = "[OK]" if passed else "[FAIL]"
        print(f"  {tag} {label}")
        if not passed:
            all_ok = False
    return all_ok


def _list_export_files() -> list[Path]:
    if not EXPORTS_DIR.exists():
        return []
    raw_files = sorted(EXPORTS_DIR.glob("raw_*.json"))
    phase1_files = sorted(EXPORTS_DIR.glob("mensajes_*.json"))
    return raw_files + phase1_files


def main() -> None:
    print("=" * 60)
    print("   FASE 2 - PASO 2: DECODIFICACION DE MENSAJES")
    print("=" * 60)
    print()

    decoder = EmailDecoder()

    # 1. Validar casos borde sinteticos
    edge_ok = _run_synthetic_edge_cases(decoder)
    if not edge_ok:
        print("\n[ERROR] Fallo alguna verificacion de decodificacion sintetica.")
        sys.exit(1)

    # 2. Seleccionar archivo local exportado (sin llamar a Gmail)
    files = _list_export_files()
    if not files:
        print(f"\n[INFO] No se encontraron archivos en {EXPORTS_DIR}.")
        print("Ejecuta primero tests/test_05_fetch_raw.py (o tests/test_04_label_messages.py).")
        return

    print("\nArchivos locales disponibles para decodificar:\n")
    for idx, path in enumerate(files, start=1):
        kind = "RAW completo" if path.name.startswith("raw_") else "Exportado Fase 1"
        print(f"  [{idx}] {path.name} ({kind})")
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
    print(f"\nDecodificando {len(messages)} mensajes desde {selected_file.name}...\n")

    ok_count = 0
    for idx, raw_msg in enumerate(messages, start=1):
        try:
            decoded = decoder.decode(raw_msg)
            ok_count += 1
            print(f"  Mensaje #{idx:02d} [OK] ID={decoded.id}")
            print(f"    Remitente:   {decoded.sender}")
            print(f"    Asunto:      {decoded.subject}")
            print(f"    MIME raiz:   {decoded.root_mime_type} -> Fuente principal: {decoded.selected_mime_type} (charset: {decoded.detected_charset})")
            print(f"    Longitudes:  plain={len(decoded.raw_plain)} chars | html={len(decoded.raw_html)} chars")
            if decoded.attachments:
                att_desc = ", ".join(
                    f"{a.filename} ({a.mime_type}, {'inline' if a.is_inline else 'adjunto'})"
                    for a in decoded.attachments
                )
                print(f"    Adjuntos:    {att_desc}")
            print("    Arbol MIME:")
            for line in _format_mime_tree(decoded.mime_structure, indent=6):
                print(line)
            if decoded.warnings:
                print(f"    Avisos:      {'; '.join(decoded.warnings)}")
            print("-" * 60)
        except Exception as error:
            print(f"  Mensaje #{idx:02d} [ERROR] ID={raw_msg.get('id')}: {error}")
            print("-" * 60)

    print(f"\nDecodificacion completada: {ok_count}/{len(messages)} mensajes decodificados correctamente.")


if __name__ == "__main__":
    main()
