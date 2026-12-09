"""Modelo de datos estandar para correos procesados (contrato entre Fase 2 y fases futuras)."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class EmailAttachment:
    """Metadatos de un archivo adjunto o imagen embebida en un correo."""

    filename: str
    mime_type: str
    size: int = 0
    is_inline: bool = False
    content_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "filename": self.filename,
            "mime_type": self.mime_type,
            "size": self.size,
            "is_inline": self.is_inline,
            "content_id": self.content_id,
        }


@dataclass
class EmailMessage:
    """Contrato estandar de un correo decodificado, limpio y normalizado.

    Conserva tanto el contenido original (texto plano y/o HTML sin limpiar)
    como el contenido limpio para permitir depuracion y reprocesamiento sin
    perdida de informacion.
    """

    id: str
    thread_id: str | None = None
    source_label: str | None = None
    label_ids: tuple[str, ...] = ()

    # Encabezados y metadatos temporales
    sender: str = ""
    recipient: str = ""
    subject: str = ""
    date_header: str = ""
    email_date: datetime | None = None
    internal_date_ms: int | None = None
    snippet: str = ""

    # Estructura MIME y adjuntos
    root_mime_type: str = "unknown"
    selected_mime_type: str = "unknown"
    detected_charset: str = "utf-8"
    mime_structure: dict[str, Any] = field(default_factory=dict)
    attachments: tuple[EmailAttachment, ...] = ()

    # Contenido original y contenido limpio (ambos conservados)
    raw_plain: str = ""
    raw_html: str = ""
    original_content: str = ""
    clean_content: str = ""

    # Estado del procesamiento
    processing_status: str = "OK"
    warnings: tuple[str, ...] = ()

    @property
    def has_attachments(self) -> bool:
        return any(not att.is_inline for att in self.attachments)

    @property
    def has_inline_images(self) -> bool:
        return any(
            att.is_inline or att.mime_type.lower().startswith("image/")
            for att in self.attachments
        )

    def to_dict(self, include_raw_html: bool = False) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "thread_id": self.thread_id,
            "source_label": self.source_label,
            "label_ids": list(self.label_ids),
            "sender": self.sender,
            "recipient": self.recipient,
            "subject": self.subject,
            "date_header": self.date_header,
            "email_date": self.email_date.isoformat() if self.email_date else None,
            "internal_date_ms": self.internal_date_ms,
            "snippet": self.snippet,
            "root_mime_type": self.root_mime_type,
            "selected_mime_type": self.selected_mime_type,
            "detected_charset": self.detected_charset,
            "has_attachments": self.has_attachments,
            "has_inline_images": self.has_inline_images,
            "attachments": [att.to_dict() for att in self.attachments],
            "mime_structure": self.mime_structure,
            "raw_plain_length": len(self.raw_plain),
            "raw_html_length": len(self.raw_html),
            "original_content_length": len(self.original_content),
            "clean_content_length": len(self.clean_content),
            "clean_content": self.clean_content,
            "processing_status": self.processing_status,
            "warnings": list(self.warnings),
        }
        if include_raw_html:
            data["raw_plain"] = self.raw_plain
            data["raw_html"] = self.raw_html
            data["original_content"] = self.original_content
        return data
