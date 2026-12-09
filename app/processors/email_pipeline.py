"""Pipeline de Fase 2: Gmail RAW/JSON -> EmailDecoder -> EmailCleaner -> EmailMessage."""

from typing import Any

from models.email_message import EmailMessage
from processors.email_cleaner import EmailCleaner
from processors.email_decoder import EmailDecoder


class EmailProcessor:
    """Orquesta decodificacion, limpieza y construccion del contrato EmailMessage."""

    def __init__(
        self,
        decoder: EmailDecoder | None = None,
        cleaner: EmailCleaner | None = None,
    ) -> None:
        self.decoder = decoder or EmailDecoder()
        self.cleaner = cleaner or EmailCleaner()

    def process(self, raw_gmail_message: dict[str, Any], *, source_label: str | None = None) -> EmailMessage:
        """Procesa un mensaje crudo o exportado y devuelve un EmailMessage estandar."""
        decoded = self.decoder.decode(raw_gmail_message)

        clean_content = self.cleaner.clean(
            decoded.original_content,
            mime_type=decoded.selected_mime_type,
        )
        email_date = self.cleaner.normalize_date(
            decoded.date_header,
            decoded.internal_date_ms,
        )

        status = "OK" if clean_content.strip() else "EMPTY_BODY"

        return EmailMessage(
            id=decoded.id,
            thread_id=decoded.thread_id,
            source_label=source_label,
            label_ids=decoded.label_ids,
            sender=decoded.sender,
            recipient=decoded.recipient,
            subject=decoded.subject,
            date_header=decoded.date_header,
            email_date=email_date,
            internal_date_ms=decoded.internal_date_ms,
            snippet=decoded.snippet,
            root_mime_type=decoded.root_mime_type,
            selected_mime_type=decoded.selected_mime_type,
            detected_charset=decoded.detected_charset,
            mime_structure=decoded.mime_structure,
            attachments=decoded.attachments,
            raw_plain=decoded.raw_plain,
            raw_html=decoded.raw_html,
            original_content=decoded.original_content,
            clean_content=clean_content,
            processing_status=status,
            warnings=decoded.warnings,
        )
