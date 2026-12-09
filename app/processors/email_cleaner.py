"""Limpieza y normalizacion conservadora de contenido de correos (Fase 2.5)."""

from datetime import datetime
from email.utils import parsedate_to_datetime
import html
import re
import unicodedata
from zoneinfo import ZoneInfo

from bs4 import (
    BeautifulSoup,
    Comment,
    Declaration,
    Doctype,
    NavigableString,
    ProcessingInstruction,
    Tag,
)

from config.settings import TIMEZONE

_HIDDEN_STYLE_RE = re.compile(
    r"(?:display\s*:\s*none|visibility\s*:\s*hidden)",
    re.IGNORECASE,
)
_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\ufeff\u00ad]")
_IGNORED_TAGS = ("script", "style", "head", "noscript", "meta", "link", "title", "svg")
_BLOCK_TAGS = frozenset({
    "address",
    "article",
    "aside",
    "blockquote",
    "dd",
    "div",
    "dl",
    "dt",
    "fieldset",
    "figcaption",
    "figure",
    "footer",
    "form",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "header",
    "hr",
    "li",
    "main",
    "nav",
    "ol",
    "p",
    "pre",
    "section",
    "table",
    "tbody",
    "tfoot",
    "thead",
    "tr",
    "ul",
})


class EmailCleaner:
    """Limpia HTML/texto preservando bloques, tablas, saltos de linea y caracteres especiales.

    - Evita saltos de linea innecesarios entre etiquetas inline (span, b, strong, a, em, etc.).
    - Preserva relaciones de columnas en tablas HTML sin desplazar valores por celdas vacias.
    - No elimina saludos, firmas, avisos legales ni textos especificos de bancos.
    """

    def __init__(self, timezone_name: str = TIMEZONE) -> None:
        self.timezone = ZoneInfo(timezone_name)

    def _render_inline_text(self, node: Tag | NavigableString) -> str:
        """Extrae texto de un nodo respetando bloques y manteniendo juntas etiquetas inline."""
        parts: list[str] = []

        def walk(current: Tag | NavigableString) -> None:
            if isinstance(current, (Comment, Doctype, ProcessingInstruction, Declaration)):
                return
            if isinstance(current, NavigableString):
                raw = str(current)
                # En HTML los saltos/tabs del codigo fuente equivalen a espacios simples
                collapsed = re.sub(r"[ \t\r\n]+", " ", raw)
                if collapsed:
                    parts.append(collapsed)
                return
            if not isinstance(current, Tag):
                return

            name = (current.name or "").lower()
            if name in _IGNORED_TAGS:
                return
            if name == "br":
                parts.append("\n")
                return
            if name == "hr":
                parts.append("\n")
                return
            if name == "table" and current.find("table") is None:
                formatted = self._format_leaf_table(current)
                if formatted:
                    parts.append(f"\n{formatted}\n")
                return

            is_block = name in _BLOCK_TAGS
            if is_block:
                parts.append("\n")
            for child in current.children:
                walk(child)
            if is_block:
                parts.append("\n")

        walk(node)
        return "".join(parts)

    def _format_leaf_table(self, table: Tag) -> str:
        """Formatea una tabla HTML hoja preservando columnas y evitando desplazamientos."""
        rows = table.find_all("tr")
        if not rows:
            return ""

        grid: list[list[str]] = []
        max_cols = 0

        for tr in rows:
            cells = tr.find_all(["td", "th"], recursive=False)
            if not cells:
                continue
            row_values: list[str] = []
            for cell in cells:
                rendered = self._render_inline_text(cell)
                # Limpiar espacios dentro de cada linea de la celda
                cell_lines = [
                    re.sub(r"[ \t]+", " ", line).strip()
                    for line in rendered.splitlines()
                ]
                cell_lines = [line for line in cell_lines if line]
                row_values.append("\n".join(cell_lines))
            if any(row_values):
                grid.append(row_values)
                if len(row_values) > max_cols:
                    max_cols = len(row_values)

        if not grid or max_cols == 0:
            return ""

        # Rellenar filas mas cortas para mantener alineacion de indices de columna
        padded_grid = [row + [""] * (max_cols - len(row)) for row in grid]

        # Eliminar solo columnas completamente vacias en TODAS las filas (ej. columnas de iconos/espaciado)
        active_col_indices = [
            col_idx
            for col_idx in range(max_cols)
            if any(row[col_idx] for row in padded_grid)
        ]
        if not active_col_indices:
            return ""

        # Si solo queda una columna con contenido, preservar sus saltos internos sin separador '|'
        if len(active_col_indices) == 1:
            col = active_col_indices[0]
            return "\n".join(row[col] for row in padded_grid if row[col])

        # Para tablas multi-columna reales, conservar la posicion de celdas vacias con ' | '
        formatted_rows: list[str] = []
        for row in padded_grid:
            selected = [
                re.sub(r"\s*\n\s*", " ", row[col]).strip()
                for col in active_col_indices
            ]
            if any(selected):
                formatted_rows.append(" | ".join(selected))

        return "\n".join(formatted_rows)

    def clean_html(self, html_content: str) -> str:
        """Convierte HTML a texto estructurado preservando bloques, tablas y etiquetas inline."""
        if not html_content or not html_content.strip():
            return ""

        soup = BeautifulSoup(html_content, "html.parser")

        # 1. Eliminar etiquetas no visibles, comentarios y elementos ocultos por CSS
        for tag in soup(list(_IGNORED_TAGS)):
            tag.decompose()

        for comment in soup.find_all(string=lambda text: isinstance(text, Comment)):
            comment.extract()

        for tag in soup.find_all(style=_HIDDEN_STYLE_RE):
            tag.decompose()

        # 2. Renderizar el arbol respetando bloques, tablas hoja y etiquetas inline
        return self._render_inline_text(soup)

    def normalize_text(self, text: str) -> str:
        """Normaliza Unicode, entidades HTML, espacios y saltos de linea conservando estructura."""
        if not text:
            return ""

        # Decodificar entidades HTML residuales (incluso en correos text/plain)
        text = html.unescape(text)

        # Preservar tildes y caracteres especiales en forma canonica NFC
        text = unicodedata.normalize("NFC", text)

        # Reemplazar espacios duros y eliminar caracteres invisibles de ancho cero
        text = text.replace("\xa0", " ")
        text = _ZERO_WIDTH_RE.sub("", text)

        # Unificar saltos de linea
        text = text.replace("\r\n", "\n").replace("\r", "\n")

        # Limpiar espacios horizontales por linea y limitar lineas vacias consecutivas
        normalized_lines: list[str] = []
        blank_streak = 0
        for raw_line in text.splitlines():
            line = re.sub(r"[ \t]+", " ", raw_line).strip()
            if not line:
                blank_streak += 1
                if blank_streak == 1 and normalized_lines:
                    normalized_lines.append("")
                continue
            blank_streak = 0
            normalized_lines.append(line)

        while normalized_lines and normalized_lines[-1] == "":
            normalized_lines.pop()

        return "\n".join(normalized_lines)

    def clean(self, content: str, mime_type: str = "text/plain") -> str:
        """Aplica limpieza de HTML (si corresponde) y normalizacion de texto."""
        if not content:
            return ""
        working = self.clean_html(content) if mime_type == "text/html" else content
        return self.normalize_text(working)

    def normalize_date(self, date_header: str | None, internal_date_ms: int | None) -> datetime | None:
        """Convierte la fecha del encabezado o internalDate a la zona horaria local.

        Nota: representa la fecha/hora del correo, no necesariamente la de la transaccion.
        """
        if date_header:
            try:
                parsed = parsedate_to_datetime(date_header)
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=self.timezone)
                return parsed.astimezone(self.timezone)
            except (ValueError, TypeError, OverflowError):
                pass

        if internal_date_ms is not None:
            try:
                return datetime.fromtimestamp(int(internal_date_ms) / 1000, tz=self.timezone)
            except (ValueError, TypeError, OverflowError):
                pass

        return None
