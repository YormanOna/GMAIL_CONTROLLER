"""Limpiador especifico para transferencias enviadas de Banco Pichincha (Fase 4.2)."""

import html
import re
import unicodedata

from bs4 import BeautifulSoup, Comment, Tag

from banks.base import normalize_for_match
from models.bank import (
    CLEANING_OK,
    CLEANING_PARTIAL_WARNING,
    CLEANING_UNSUPPORTED_TEMPLATE,
    NotificationClassification,
    SpecificCleaningResult,
)
from models.email_message import EmailMessage

_TEMPLATE_NAME = "pichincha_transferencia_enviada_v1"
_IGNORED_TAGS = ("script", "style", "head", "noscript", "meta", "link", "title", "svg")
_HIDDEN_STYLE_RE = re.compile(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", re.IGNORECASE)
_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\ufeff\u00ad]")

_SECTION_HEADERS_NORM = {
    "detalle de la transaccion": "Detalle de la transacción",
    "cuenta de origen": "Cuenta de origen",
    "cuenta destino": "Cuenta destino",
}

_REQUIRED_FIELDS: tuple[tuple[str, str], ...] = (
    ("Detalle de la transacción", "Monto"),
    ("Cuenta de origen", "Número de cuenta"),
    ("Cuenta destino", "Número de cuenta"),
    ("Datos de respaldo", "Documento"),
    ("Datos de respaldo", "Fecha"),
)


def _clean_inline_fragment(text: str) -> str:
    text = html.unescape(text or "")
    text = unicodedata.normalize("NFC", text)
    text = text.replace("\xa0", " ")
    text = _ZERO_WIDTH_RE.sub("", text)
    return re.sub(r"[ \t\r\n]+", " ", text).strip()


def _extract_br_lines(cell: Tag) -> list[str]:
    """Extrae lineas separadas por <br> desde la celda hoja, preservando slots vacios."""
    target = cell
    # Si la celda envuelve una tabla hoja de una sola celda, descender a esa celda hoja.
    inner_tables = target.find_all("table")
    if len(inner_tables) == 1:
        inner_tds = inner_tables[0].find_all(["td", "th"])
        if len(inner_tds) == 1:
            target = inner_tds[0]

    # Construir lineas partiendo exactamente por <br> dentro del contenedor hoja.
    lines: list[str] = [""]

    def walk(node) -> None:
        if isinstance(node, Comment):
            return
        if isinstance(node, Tag):
            name = (node.name or "").lower()
            if name in _IGNORED_TAGS:
                return
            if name == "br":
                lines.append("")
                return
            for child in node.children:
                walk(child)
        else:
            lines[-1] += str(node)

    walk(target)
    return [_clean_inline_fragment(line) for line in lines]


def _identify_block_name(left_lines: list[str]) -> str | None:
    """Identifica el bloque transaccional por sus encabezados/etiquetas, no por posicion."""
    norm_lines = [normalize_for_match(line.rstrip(":")) for line in left_lines if line]
    if not norm_lines:
        return None

    for line in norm_lines:
        if line in _SECTION_HEADERS_NORM:
            return _SECTION_HEADERS_NORM[line]

    norm_set = set(norm_lines)
    if "monto" in norm_set:
        return "Detalle de la transacción"
    if "documento" in norm_set or "fecha" in norm_set:
        return "Datos de respaldo"
    return None


def _render_specific_text(
    *,
    event_title: str,
    event_action: str,
    sections: dict[str, dict[str, str]],
) -> str:
    """Construye la representacion textual intermedia legible para consola y TXT."""
    out: list[str] = []
    if event_title:
        out.append(f"Evento: {event_title}")
    if event_action:
        out.append(f"Acción: {event_action}")

    for section_name, fields in sections.items():
        if out:
            out.append("")
        out.append(f"[{section_name}]")
        for field_name, value in fields.items():
            if value:
                out.append(f"{field_name}: {value}")
            else:
                out.append(f"{field_name}:")
    return "\n".join(out).strip()


class PichinchaTransferCleaner:
    """Limpiador especializado para notificaciones TRANSFERENCIA_ENVIADA de Banco Pichincha.

    Extrae exclusivamente los bloques transaccionales desde `email.raw_html`
    mediante encabezados, etiquetas y alineacion de columnas por `<br>`,
    eliminando saludos, cabecera de cedula, soporte, recomendaciones de seguridad
    y avisos legales, sin realizar conversiones financieras.
    """

    def clean(
        self,
        email: EmailMessage,
        classification: NotificationClassification,
    ) -> SpecificCleaningResult:
        raw_html = email.raw_html or ""
        if not raw_html.strip():
            return SpecificCleaningResult(
                email_id=email.id,
                label_id=classification.label_id,
                label_name=classification.label_name,
                bank_code=classification.bank_code,
                bank_name=classification.bank_name,
                notification_type=classification.notification_type,
                status=CLEANING_UNSUPPORTED_TEMPLATE,
                template_name=None,
                source_used="none",
                warnings=(
                    "HTML original no disponible; no se reconstruyen asociaciones desde texto plano.",
                ),
                has_raw_html=False,
                raw_html_length=0,
                generic_clean_length=len(email.clean_content),
                specific_clean_length=0,
            )

        soup = BeautifulSoup(raw_html, "html.parser")
        for tag in soup(list(_IGNORED_TAGS)):
            tag.decompose()
        for comment in soup.find_all(string=lambda text: isinstance(text, Comment)):
            comment.extract()
        for tag in soup.find_all(style=_HIDDEN_STYLE_RE):
            tag.decompose()

        event_title = ""
        event_action = ""
        for text_node in soup.stripped_strings:
            cleaned_node = _clean_inline_fragment(text_node)
            norm_node = normalize_for_match(cleaned_node)
            if not event_title and "transferencia exitosa" in norm_node:
                event_title = cleaned_node
            if not event_action and "realizaste una transferencia" in norm_node:
                event_action = cleaned_node

        sections: dict[str, dict[str, str]] = {}
        warnings: list[str] = []
        misaligned_blocks = 0

        # Buscar filas de 2 columnas que contengan bloques transaccionales por contenido/etiquetas.
        for tr in soup.find_all("tr"):
            direct_cells = tr.find_all(["td", "th"], recursive=False)
            if len(direct_cells) != 2:
                continue

            left_td, right_td = direct_cells[0], direct_cells[1]
            # Evitar filas contenedoras que a su vez tienen multiples tablas anidadas.
            if len(left_td.find_all("table")) > 1 or len(right_td.find_all("table")) > 1:
                continue

            left_lines = _extract_br_lines(left_td)
            block_name = _identify_block_name(left_lines)
            if block_name is None or block_name in sections:
                continue

            right_lines = _extract_br_lines(right_td)

            if len(left_lines) != len(right_lines):
                misaligned_blocks += 1
                warnings.append(
                    f"Columnas desalineadas en bloque '{block_name}': "
                    f"{len(left_lines)} etiquetas vs {len(right_lines)} valores; "
                    "no se fabricaron asociaciones."
                )
                continue

            block_fields: dict[str, str] = {}
            for raw_label, raw_value in zip(left_lines, right_lines):
                if not raw_label and not raw_value:
                    continue
                label_clean = raw_label.rstrip(":").strip()
                label_norm = normalize_for_match(label_clean)

                # Saltar la linea de encabezado de seccion cuando su celda derecha esta vacia.
                if label_norm in _SECTION_HEADERS_NORM and not raw_value:
                    continue
                if not label_clean:
                    if raw_value:
                        warnings.append(
                            f"Valor sin etiqueta en bloque '{block_name}': '{raw_value}'."
                        )
                    continue

                # Conservar campos explicitamente vacios como "" (distinto de campo inexistente).
                block_fields[label_clean] = raw_value

            if block_fields:
                sections[block_name] = block_fields

        if not sections:
            if not warnings:
                warnings.append(
                    "No se reconocieron bloques transaccionales compatibles con la plantilla "
                    f"{_TEMPLATE_NAME}."
                )
            return SpecificCleaningResult(
                email_id=email.id,
                label_id=classification.label_id,
                label_name=classification.label_name,
                bank_code=classification.bank_code,
                bank_name=classification.bank_name,
                notification_type=classification.notification_type,
                status=CLEANING_UNSUPPORTED_TEMPLATE,
                template_name=None,
                source_used="raw_html",
                event_title=event_title,
                event_action=event_action,
                specific_clean_content="",
                sections={},
                warnings=tuple(warnings),
                has_raw_html=True,
                raw_html_length=len(raw_html),
                generic_clean_length=len(email.clean_content),
                specific_clean_length=0,
            )

        # Verificar presencia de campos obligatorios (sin convertir tipos financieros).
        missing_required = 0
        for req_section, req_field in _REQUIRED_FIELDS:
            sec_map = sections.get(req_section)
            if sec_map is None or req_field not in sec_map or not sec_map[req_field].strip():
                missing_required += 1
                warnings.append(
                    f"Campo obligatorio ausente o vacio: [{req_section}] -> '{req_field}'."
                )

        specific_text = _render_specific_text(
            event_title=event_title,
            event_action=event_action,
            sections=sections,
        )

        status = (
            CLEANING_PARTIAL_WARNING
            if (misaligned_blocks > 0 or missing_required > 0)
            else CLEANING_OK
        )

        return SpecificCleaningResult(
            email_id=email.id,
            label_id=classification.label_id,
            label_name=classification.label_name,
            bank_code=classification.bank_code,
            bank_name=classification.bank_name,
            notification_type=classification.notification_type,
            status=status,
            template_name=_TEMPLATE_NAME,
            source_used="raw_html",
            event_title=event_title,
            event_action=event_action,
            specific_clean_content=specific_text,
            sections=sections,
            warnings=tuple(warnings),
            has_raw_html=True,
            raw_html_length=len(raw_html),
            generic_clean_length=len(email.clean_content),
            specific_clean_length=len(specific_text),
        )
