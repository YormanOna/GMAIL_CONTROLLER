"""Limpiador compartido y configurable de tablas clave-valor de Banco Pichincha (Fase 4.7.3)."""

from dataclasses import dataclass
import html
import re
import unicodedata

from bs4 import BeautifulSoup, Comment

from banks.base import normalize_for_match
from models.bank import (
    CLEANING_OK,
    CLEANING_PARTIAL_WARNING,
    CLEANING_UNSUPPORTED_TEMPLATE,
    NotificationClassification,
    SpecificCleaningResult,
)
from models.email_message import EmailMessage

_IGNORED_TAGS = ("script", "style", "head", "noscript", "meta", "link", "title", "svg")
_HIDDEN_STYLE_RE = re.compile(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)", re.IGNORECASE)
_ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\ufeff\u00ad]")


def _clean_cell_text(text: str) -> str:
    text = html.unescape(text or "")
    text = unicodedata.normalize("NFC", text)
    text = text.replace("\xa0", " ")
    text = _ZERO_WIDTH_RE.sub("", text)
    return re.sub(r"[ \t\r\n]+", " ", text).strip()


def ensure_card_masked(raw_value: str) -> str:
    """Garantiza que nunca se conserve un numero completo de tarjeta (solo ultimos 4 digitos)."""
    cleaned = _clean_cell_text(raw_value)
    if not cleaned:
        return ""
    digits = re.findall(r"\d", cleaned)
    # Si ya viene enmascarado con <= 4 digitos visibles, conservar su representacion tal cual.
    if len(digits) <= 4:
        return cleaned
    last4 = "".join(digits[-4:])
    masked_len = max(12, len(digits) - 4)
    return ("*" * masked_len) + last4


@dataclass(frozen=True)
class KeyValueTemplateConfig:
    """Configuracion declarativa para una plantilla de tabla clave-valor de Pichincha."""

    template_name: str
    section_name: str
    # Mapa: etiqueta normalizada (sin tildes ni ':') -> nombre canonico del campo
    allowed_fields: dict[str, str]
    required_fields: tuple[str, ...]
    excluded_fields: frozenset[str] = frozenset()
    event_markers: tuple[str, ...] = ()
    event_title_label: str = ""
    event_action_label: str = ""
    time_regex: str | None = None
    header_datetime_regex: str | None = None
    masked_card_fields: frozenset[str] = frozenset()


INTERBANK_TRANSFER_TEMPLATE = KeyValueTemplateConfig(
    template_name="pichincha_transferencia_interbancaria_v1",
    section_name="Detalle",
    allowed_fields={
        "cuenta de origen": "Cuenta de origen",
        "banco destino": "Banco destino",
        "cuenta acreditada": "Cuenta acreditada",
        "fecha": "Fecha",
        "nombre del beneficiario": "Nombre del beneficiario",
        "monto": "Monto",
        "descripcion": "Descripción",
        "numero de documento": "Número de documento",
    },
    required_fields=(
        "Cuenta de origen",
        "Banco destino",
        "Cuenta acreditada",
        "Fecha",
        "Nombre del beneficiario",
        "Monto",
    ),
    excluded_fields=frozenset({
        "identificacion beneficiario",
        "identificacion del beneficiario",
        "cedula",
        "codigo de seguridad",
    }),
    event_markers=(
        "transferencia",
        "pago realizado correctamente",
    ),
    event_title_label="TRANSFERENCIA",
    event_action_label="Pago realizado correctamente",
)

_DEBIT_TIME_REGEX = r"a\s+la\(s\)\s+(\d{1,2}:\d{2})"

DEBIT_CARD_PAYMENT_TEMPLATE = KeyValueTemplateConfig(
    template_name="pichincha_pago_tarjeta_debito_v1",
    section_name="Detalle",
    allowed_fields={
        "monto": "Monto",
        "comercio": "Comercio",
        "fecha": "Fecha",
        "numero de tarjeta": "Número de tarjeta",
    },
    required_fields=(
        "Monto",
        "Comercio",
        "Fecha",
        "Número de tarjeta",
    ),
    excluded_fields=frozenset({
        "cedula",
        "codigo de seguridad",
    }),
    event_markers=(
        "tarjetas de debito",
        "pago exitoso",
    ),
    event_title_label="TARJETAS DE DÉBITO",
    event_action_label="Pago exitoso",
    time_regex=_DEBIT_TIME_REGEX,
    masked_card_fields=frozenset({"Número de tarjeta"}),
)

DEBIT_ATM_WITHDRAWAL_TEMPLATE = KeyValueTemplateConfig(
    template_name="pichincha_retiro_cajero_debito_v1",
    section_name="Detalle",
    allowed_fields={
        "monto": "Monto",
        "cajero": "Cajero",
        "fecha": "Fecha",
        "numero de tarjeta": "Número de tarjeta",
    },
    required_fields=(
        "Monto",
        "Cajero",
        "Fecha",
        "Número de tarjeta",
    ),
    excluded_fields=frozenset({
        "cedula",
        "codigo de seguridad",
    }),
    event_markers=(
        "tarjetas de debito",
        "retiro realizado con exito",
    ),
    event_title_label="TARJETAS DE DÉBITO",
    event_action_label="Retiro realizado con éxito",
    time_regex=_DEBIT_TIME_REGEX,
    masked_card_fields=frozenset({"Número de tarjeta"}),
)

_SERVICE_HEADER_DATETIME_REGEX = (
    r"\bfecha:\s*(?:[a-z]+,\s*)?"
    r"(\d{1,2}\s+de\s+[a-z]+\s+de\s+\d{4})"
    r"(?:\s+(\d{1,2}:\d{2}))?"
)

SERVICE_PAYMENT_TEMPLATE = KeyValueTemplateConfig(
    template_name="pichincha_pago_servicios_v1",
    section_name="Detalle",
    allowed_fields={
        "empresa": "Empresa",
        "contrapartida": "Contrapartida",
        "valor": "Valor",
        "comision": "Comisión",
        "valor total": "Valor total",
        "cuenta": "Cuenta",
        "fecha": "Fecha",
    },
    required_fields=(
        "Empresa",
        "Valor",
        "Comisión",
        "Valor total",
        "Cuenta",
        "Fecha",
    ),
    excluded_fields=frozenset({
        "cedula",
        "codigo de seguridad",
    }),
    event_markers=(
        "pago de servicios",
        "el pago se realizo con exito",
    ),
    event_title_label="Pago de servicios",
    event_action_label="El pago se realizó con éxito.",
    header_datetime_regex=_SERVICE_HEADER_DATETIME_REGEX,
)


def _render_kv_text(
    *,
    event_title: str,
    event_action: str,
    section_name: str,
    fields: dict[str, str],
) -> str:
    lines: list[str] = []
    if event_title:
        lines.append(f"Evento: {event_title}")
    if event_action:
        lines.append(f"Acción: {event_action}")
    if lines:
        lines.append("")
    lines.append(f"[{section_name}]")
    for key, val in fields.items():
        if val:
            lines.append(f"{key}: {val}")
        else:
            lines.append(f"{key}:")
    return "\n".join(lines).strip()


class PichinchaKeyValueTableCleaner:
    """Limpiador generico interno para plantillas de Banco Pichincha basadas en tablas 2-columnas.

    - Usa exclusivamente `email.raw_html`.
    - No depende de numero total de tablas ni de indices absolutos.
    - Detecta campos duplicados/contradictorios tras normalizar etiquetas sin sobrescribir.
    - Excluye identificaciones personales innecesarias (ej. cedula de beneficiario) y OTP.
    - Diferencia campos explicitamente vacios (`""`) de campos inexistentes.
    """

    def __init__(self, template: KeyValueTemplateConfig) -> None:
        self.template = template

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

        doc_text_norm = normalize_for_match(_clean_cell_text(soup.get_text(" ")))
        for marker in self.template.event_markers:
            if normalize_for_match(marker) not in doc_text_norm:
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
                    warnings=(
                        f"La estructura HTML no contiene el marcador esperado '{marker}' "
                        f"para la plantilla {self.template.template_name}.",
                    ),
                    has_raw_html=True,
                    raw_html_length=len(raw_html),
                    generic_clean_length=len(email.clean_content),
                    specific_clean_length=0,
                )

        extracted: dict[str, str] = {}
        warnings: list[str] = []
        has_conflict = False

        # Recorrer unicamente filas hoja de 2 columnas sin tablas anidadas.
        for tr in soup.find_all("tr"):
            if tr.find("table") is not None:
                continue
            cells = tr.find_all(["td", "th"], recursive=False)
            if len(cells) != 2:
                continue

            raw_label = _clean_cell_text(cells[0].get_text(" ", strip=True))
            if not raw_label:
                continue

            label_norm = normalize_for_match(raw_label.rstrip(":"))
            if not label_norm or label_norm in self.template.excluded_fields:
                continue

            canonical_key = self.template.allowed_fields.get(label_norm)
            if canonical_key is None:
                continue

            raw_value = _clean_cell_text(cells[1].get_text(" ", strip=True))
            if canonical_key in self.template.masked_card_fields and raw_value:
                raw_value = ensure_card_masked(raw_value)

            # Detectar duplicados/contradicciones tras normalizar etiquetas sin sobrescribir.
            if canonical_key in extracted:
                has_conflict = True
                if extracted[canonical_key] != raw_value:
                    warnings.append(
                        f"Campo duplicado y contradictorio '{canonical_key}': "
                        f"se conservo el primer valor sin sobrescribir."
                    )
                else:
                    warnings.append(
                        f"Campo duplicado '{canonical_key}' detectado en la plantilla."
                    )
                continue

            extracted[canonical_key] = raw_value

        if not extracted:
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
                warnings=(
                    f"No se encontraron filas clave-valor compatibles con {self.template.template_name}.",
                ),
                has_raw_html=True,
                raw_html_length=len(raw_html),
                generic_clean_length=len(email.clean_content),
                specific_clean_length=0,
            )

        # Extraer fecha/hora de cabecera si la plantilla define header_datetime_regex.
        if self.template.header_datetime_regex:
            dt_match = re.search(self.template.header_datetime_regex, doc_text_norm, re.IGNORECASE)
            if dt_match:
                if "Fecha" not in extracted and dt_match.group(1):
                    extracted["Fecha"] = dt_match.group(1).strip()
                if (
                    "Hora" not in extracted
                    and dt_match.lastindex is not None
                    and dt_match.lastindex >= 2
                    and dt_match.group(2)
                ):
                    extracted["Hora"] = dt_match.group(2).strip()

        # Extraer hora explicita del texto visible solo si la plantilla define time_regex.
        if self.template.time_regex and "Hora" not in extracted:
            time_match = re.search(self.template.time_regex, doc_text_norm, re.IGNORECASE)
            if time_match:
                extracted["Hora"] = time_match.group(1).strip()

        missing_required = 0
        for req_field in self.template.required_fields:
            if req_field not in extracted or not extracted[req_field].strip():
                missing_required += 1
                warnings.append(
                    f"Campo obligatorio ausente o vacio: [{self.template.section_name}] -> '{req_field}'."
                )

        sections = {self.template.section_name: extracted}
        specific_text = _render_kv_text(
            event_title=self.template.event_title_label,
            event_action=self.template.event_action_label,
            section_name=self.template.section_name,
            fields=extracted,
        )

        status = (
            CLEANING_PARTIAL_WARNING
            if (has_conflict or missing_required > 0)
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
            template_name=self.template.template_name,
            source_used="raw_html",
            event_title=self.template.event_title_label,
            event_action=self.template.event_action_label,
            specific_clean_content=specific_text,
            sections=sections,
            warnings=tuple(warnings),
            has_raw_html=True,
            raw_html_length=len(raw_html),
            generic_clean_length=len(email.clean_content),
            specific_clean_length=len(specific_text),
        )
