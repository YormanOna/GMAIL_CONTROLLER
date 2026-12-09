"""Prueba 9 (Fase 2.5): Validacion de refinamiento de limpieza, tablas, fechas y multi-banco."""

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from bs4 import BeautifulSoup
from config.settings import EXPORTS_DIR
from processors.email_cleaner import EmailCleaner
from processors.email_pipeline import EmailProcessor


def _run_synthetic_checks() -> bool:
    print("=" * 64)
    print("   1. PRUEBAS SINTETICAS (INLINE, BLOQUES, TABLAS Y CELDAS VACIAS)")
    print("=" * 64)

    cleaner = EmailCleaner()
    all_ok = True

    def check(name: str, condition: bool, detail: str = "") -> None:
        nonlocal all_ok
        tag = "[OK]" if condition else "[FAIL]"
        suffix = f" ({detail})" if detail else ""
        print(f"  {tag} {name}{suffix}")
        if not condition:
            all_ok = False

    # 1) Etiquetas inline no deben partir una misma frase
    inline_html = (
        "<div><span>Tu <b>cédula</b> termina en: ******* "
        "<strong>5241</strong></span></div>"
        "<p>Contacta a <a href='mailto:soporte@ejemplo.com'>soporte@ejemplo.com</a> hoy.</p>"
    )
    cleaned_inline = cleaner.clean(inline_html, mime_type="text/html")
    lines_inline = [line for line in cleaned_inline.splitlines() if line]
    check(
        "Etiquetas inline (span/b/strong/a) sin saltos innecesarios",
        lines_inline == [
            "Tu cédula termina en: ******* 5241",
            "Contacta a soporte@ejemplo.com hoy.",
        ],
        f"obtenido={lines_inline}",
    )

    # 2) Tabla con celda vacia intermedia NO debe desplazar columnas
    table_html = """
    <table>
      <tr><th>Concepto</th><th>Débito</th><th>Crédito</th></tr>
      <tr><td>Transferencia</td><td></td><td>$50.00</td></tr>
      <tr><td>Consumo</td><td>$12.40</td><td></td></tr>
    </table>
    """
    cleaned_table = cleaner.clean(table_html, mime_type="text/html")
    table_lines = [line for line in cleaned_table.splitlines() if line]
    check(
        "Tabla conserva relacion de columnas con celdas vacias",
        table_lines == [
            "Concepto | Débito | Crédito",
            "Transferencia | | $50.00",
            "Consumo | $12.40 |",
        ],
        f"obtenido={table_lines}",
    )

    # 3) Tabla de maquetacion con columna de imagen vacia no agrega '|' artificial
    layout_html = """
    <table>
      <tr><td><img src="icon.png"/></td><td>¡Operación exitosa!</td></tr>
    </table>
    """
    cleaned_layout = cleaner.clean(layout_html, mime_type="text/html")
    check(
        "Tabla de maquetacion descarta columna vacia sin agregar '|'",
        cleaned_layout == "¡Operación exitosa!",
        f"obtenido={cleaned_layout!r}",
    )

    # 4) Preserva saludos, firmas y avisos legales sin eliminar texto bancario
    preserve_html = (
        "<p>Hola, Usuario,</p>"
        "<p>Detalle: $10.00</p>"
        "<p>La información contenida en este e-mail es confidencial.</p>"
    )
    cleaned_preserve = cleaner.clean(preserve_html, mime_type="text/html")
    check(
        "Conserva saludos y avisos legales",
        "Hola, Usuario," in cleaned_preserve and "confidencial." in cleaned_preserve,
    )

    return all_ok


def _check_date_consistency(email_date: datetime | None, internal_date_ms: int | None) -> tuple[str, float | None]:
    """Compara email_date (proveniente de date_header) contra internal_date_ms."""
    if email_date is None or internal_date_ms is None:
        return "INCOMPLETO", None
    internal_dt = datetime.fromtimestamp(internal_date_ms / 1000, tz=timezone.utc)
    delta_seconds = abs(email_date.astimezone(timezone.utc).timestamp() - internal_dt.timestamp())
    status = "CONSISTENTE" if delta_seconds <= 60 else "DIFERENCIA_ENTREGA"
    return status, round(delta_seconds, 2)


def _token_retention_ratio(raw_html: str, clean_content: str) -> float:
    """Mide que porcentaje de palabras visibles del HTML se conserva en clean_content."""
    if not raw_html:
        return 1.0
    soup = BeautifulSoup(raw_html, "html.parser")
    for tag in soup(["script", "style", "head", "noscript", "meta", "link", "title", "svg"]):
        tag.decompose()
    raw_words = set(re.findall(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ0-9]{3,}", soup.get_text(" ")))
    if not raw_words:
        return 1.0
    clean_words = set(re.findall(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ0-9]{3,}", clean_content))
    retained = raw_words.intersection(clean_words)
    return len(retained) / len(raw_words)


def _compare_with_previous_model(source_file: Path, new_models: list) -> None:
    stem = source_file.stem.replace("raw_", "").replace("mensajes_", "")
    prev_model_path = EXPORTS_DIR / f"model_{stem}.json"
    if not prev_model_path.exists():
        print(f"  [INFO] No existe {prev_model_path.name} previo para comparacion antes/despues.")
        return

    prev_data = json.loads(prev_model_path.read_text(encoding="utf-8"))
    prev_by_id = {item["id"]: item for item in prev_data.get("emails", [])}

    print(f"\n  Comparacion ANTES vs DESPUES contra {prev_model_path.name}:")
    for model in new_models[:3]:
        prev = prev_by_id.get(model.id)
        if not prev:
            continue
        prev_lines = len(prev.get("clean_content", "").splitlines())
        new_lines = len(model.clean_content.splitlines())
        prev_len = prev.get("clean_content_length", len(prev.get("clean_content", "")))
        new_len = len(model.clean_content)
        print(
            f"    ID={model.id}: lineas {prev_lines} -> {new_lines} | "
            f"chars {prev_len} -> {new_len}"
        )


def main() -> None:
    print("=" * 64)
    print("   FASE 2.5 - VALIDACION DE REFINAMIENTO DE LIMPIEZA")
    print("=" * 64)
    print()

    if not _run_synthetic_checks():
        print("\n[ERROR] Fallo alguna prueba sintetica de Fase 2.5.")
        sys.exit(1)

    export_files = sorted(EXPORTS_DIR.glob("raw_*.json")) + sorted(EXPORTS_DIR.glob("mensajes_*.json"))
    if not export_files:
        print(f"\n[INFO] No hay archivos en {EXPORTS_DIR} para validacion real.")
        return

    print()
    print("=" * 64)
    print("   2. VALIDACION MULTI-BANCO, MIME, FECHAS Y RETENCION DE DATOS")
    print("=" * 64)
    print("Nota: date_header, email_date e internal_date_ms reflejan fechas del correo,")
    print("      no necesariamente la fecha/hora exacta de la transaccion bancaria.")

    processor = EmailProcessor()

    for path in export_files:
        data = json.loads(path.read_text(encoding="utf-8"))
        messages = data.get("messages", [])
        label_name = (data.get("label") or {}).get("name", path.stem)
        print()
        print("-" * 64)
        print(f"Archivo: {path.name} | Etiqueta: {label_name} ({len(messages)} mensajes)")
        print("-" * 64)

        models = []
        date_diffs = 0
        min_retention = 1.0
        mime_types_seen: set[str] = set()

        for msg in messages:
            model = processor.process(msg, source_label=label_name)
            models.append(model)
            mime_types_seen.add(f"{model.root_mime_type}->{model.selected_mime_type}")

            # Verificar que snippet no reemplazo al contenido limpio ni se perdio original_content
            assert model.original_content, f"original_content vacio en {model.id}"
            assert model.clean_content, f"clean_content vacio en {model.id}"

            d_status, delta = _check_date_consistency(model.email_date, model.internal_date_ms)
            if d_status != "CONSISTENTE":
                date_diffs += 1
                print(f"  [INFO] ID={model.id}: fecha correo {d_status} (delta={delta}s)")

            if model.selected_mime_type == "text/html":
                ratio = _token_retention_ratio(model.raw_html, model.clean_content)
                if ratio < min_retention:
                    min_retention = ratio

        print(f"  [OK] Mensajes procesados: {len(models)}/{len(messages)}")
        print(f"  [OK] Estructuras MIME cubiertas: {', '.join(sorted(mime_types_seen))}")
        print(f"  [OK] Consistencia fechas de correo: {len(models) - date_diffs}/{len(models)} dentro de <=60s")
        print(f"  [OK] Retencion minima de texto visible (HTML): {min_retention * 100:.1f}%")

        if models:
            sample = models[0]
            print(f"  Vista previa mensaje #1 (ID={sample.id}, {len(sample.clean_content.splitlines())} lineas):")
            for line in sample.clean_content.splitlines()[:14]:
                print(f"    | {line}")

        _compare_with_previous_model(path, models)

    print()
    print("=" * 64)
    print("Validacion Fase 2.5 finalizada correctamente.")
    print("=" * 64)


if __name__ == "__main__":
    main()
