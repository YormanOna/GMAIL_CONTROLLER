"""Decodificador universal de correos (Base64 URL-safe, MIME anidado, charsets y adjuntos)."""

import base64
from dataclasses import dataclass, field
from email import policy
from email.message import Message
from email.parser import BytesParser
from typing import Any

from charset_normalizer import from_bytes

from models.email_message import EmailAttachment


@dataclass
class DecodedEmail:
    """Resultado estructurado de la decodificacion de un correo antes de la limpieza."""

    id: str
    thread_id: str | None = None
    label_ids: tuple[str, ...] = ()
    internal_date_ms: int | None = None
    snippet: str = ""

    sender: str = ""
    recipient: str = ""
    subject: str = ""
    date_header: str = ""

    root_mime_type: str = "unknown"
    selected_mime_type: str = "unknown"
    detected_charset: str = "utf-8"
    mime_structure: dict[str, Any] = field(default_factory=dict)
    attachments: tuple[EmailAttachment, ...] = ()

    raw_plain: str = ""
    raw_html: str = ""
    original_content: str = ""
    warnings: tuple[str, ...] = ()


def decode_base64url_bytes(data: str | bytes | None) -> bytes:
    """Decodifica Base64 URL-safe agregando padding automatico si falta."""
    if not data:
        return b""
    if isinstance(data, bytes):
        raw_str = data.decode("ascii", errors="ignore")
    else:
        raw_str = data
    cleaned = "".join(raw_str.split())
    padding = "=" * (-len(cleaned) % 4)
    return base64.urlsafe_b64decode(cleaned + padding)


def decode_bytes_to_text(payload_bytes: bytes, declared_charset: str | None = None) -> tuple[str, str]:
    """Decodifica bytes a str probando el charset declarado, UTF-8 y deteccion automatica."""
    if not payload_bytes:
        return "", (declared_charset or "utf-8").lower()

    candidates: list[str] = []
    if declared_charset:
        candidates.append(declared_charset.strip().lower())
    for fallback in ("utf-8", "cp1252", "iso-8859-1"):
        if fallback not in candidates:
            candidates.append(fallback)

    # 1. Intentar primero el charset declarado y UTF-8 estrictos
    for enc in candidates[:2]:
        try:
            return payload_bytes.decode(enc), enc
        except (UnicodeDecodeError, LookupError):
            continue

    # 2. Deteccion automatica con charset_normalizer
    try:
        best = from_bytes(payload_bytes).best()
        if best is not None:
            return str(best), (best.encoding or "utf-8").lower()
    except Exception:
        pass

    # 3. Respaldo seguro sin perder el mensaje
    for enc in candidates[2:]:
        try:
            return payload_bytes.decode(enc), enc
        except (UnicodeDecodeError, LookupError):
            continue

    return payload_bytes.decode("utf-8", errors="replace"), "utf-8"


def _safe_header(message: Message, name: str) -> str:
    value = message.get(name)
    if value is None:
        return ""
    return str(value).strip()


def _parse_internal_date(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (ValueError, TypeError):
        return None


def _select_primary_content(raw_plain: str, raw_html: str) -> tuple[str, str]:
    """Elige la fuente principal conservando siempre ambas en el modelo.

    Usa texto plano cuando tiene contenido sustancial; si el texto plano esta vacio
    o es solo un aviso minimo mientras existe HTML mas completo, selecciona HTML.
    """
    plain_stripped = raw_plain.strip()
    html_stripped = raw_html.strip()

    if plain_stripped and not html_stripped:
        return raw_plain, "text/plain"
    if html_stripped and not plain_stripped:
        return raw_html, "text/html"
    if plain_stripped and html_stripped:
        # Si el texto plano es muy corto (ej. "Ver en navegador") frente al HTML, usar HTML
        if len(plain_stripped) < 40 and len(html_stripped) > len(plain_stripped) * 3:
            return raw_html, "text/html"
        return raw_plain, "text/plain"
    return "", "unknown"


class EmailDecoder:
    """Decodifica correos desde Gmail RAW (RFC822 Base64 URL-safe) o estructura JSON."""

    def decode(self, gmail_message: dict[str, Any]) -> DecodedEmail:
        """Decodifica un diccionario de mensaje Gmail (format='raw', 'full' o exportado)."""
        if "raw" in gmail_message and gmail_message.get("raw"):
            return self.decode_raw_message(gmail_message)
        if "payload" in gmail_message and isinstance(gmail_message.get("payload"), dict):
            return self.decode_full_payload(gmail_message)
        if "headers" in gmail_message and ("body_plain" in gmail_message or "body_html" in gmail_message):
            return self.decode_exported_message(gmail_message)
        raise ValueError(
            "El mensaje no contiene 'raw', 'payload' ni campos exportados decodificables."
        )

    def decode_raw_message(self, gmail_message: dict[str, Any]) -> DecodedEmail:
        """Decodifica un mensaje Gmail en formato 'raw' (RFC822 en Base64 URL-safe)."""
        raw_b64 = gmail_message.get("raw", "")
        raw_bytes = decode_base64url_bytes(raw_b64)
        if not raw_bytes:
            raise ValueError("El campo 'raw' esta vacio tras la decodificacion Base64.")

        mime_msg = BytesParser(policy=policy.default).parsebytes(raw_bytes)

        plain_parts: list[str] = []
        html_parts: list[str] = []
        attachments: list[EmailAttachment] = []
        charsets: list[str] = []
        warnings: list[str] = []

        def walk_mime(part: Message) -> dict[str, Any]:
            content_type = (part.get_content_type() or "application/octet-stream").lower()
            disposition = (part.get_content_disposition() or "").lower()
            filename = part.get_filename() or ""
            content_id = (part.get("Content-ID") or "").strip("<> ") or None
            charset = part.get_content_charset()

            node: dict[str, Any] = {"mime_type": content_type}
            if charset:
                node["charset"] = charset
            if disposition:
                node["disposition"] = disposition
            if filename:
                node["filename"] = filename

            if part.is_multipart():
                subparts = part.get_payload() or []
                node["parts"] = [walk_mime(child) for child in subparts if isinstance(child, Message)]
                return node

            payload_bytes = part.get_payload(decode=True)
            if payload_bytes is None:
                raw_text = part.get_payload()
                payload_bytes = raw_text.encode("utf-8", errors="replace") if isinstance(raw_text, str) else b""

            size = len(payload_bytes)
            node["size"] = size

            has_inline_cid = content_id is not None and not content_type.startswith("text/")
            is_inline_media = (
                disposition == "inline"
                or has_inline_cid
                or (content_type.startswith("image/") and disposition != "attachment")
            )
            is_attachment = (not is_inline_media) and (
                disposition == "attachment" or (bool(filename) and not content_type.startswith("text/"))
            )

            if is_attachment or is_inline_media:
                attachments.append(
                    EmailAttachment(
                        filename=filename or f"sin_nombre.{content_type.split('/')[-1]}",
                        mime_type=content_type,
                        size=size,
                        is_inline=is_inline_media,
                        content_id=content_id,
                    )
                )
                return node

            if content_type == "text/plain":
                text, used_enc = decode_bytes_to_text(payload_bytes, charset)
                charsets.append(used_enc)
                if text.strip():
                    plain_parts.append(text)
            elif content_type == "text/html":
                text, used_enc = decode_bytes_to_text(payload_bytes, charset)
                charsets.append(used_enc)
                if text.strip():
                    html_parts.append(text)
            else:
                # Parte no textual sin filename ni disposition explicito
                attachments.append(
                    EmailAttachment(
                        filename=filename or f"parte.{content_type.split('/')[-1]}",
                        mime_type=content_type,
                        size=size,
                        is_inline=False,
                        content_id=content_id,
                    )
                )

            return node

        structure = walk_mime(mime_msg)
        raw_plain = "\n\n".join(plain_parts)
        raw_html = "\n\n".join(html_parts)
        original_content, selected_mime = _select_primary_content(raw_plain, raw_html)
        if not original_content:
            warnings.append("No se encontro cuerpo de texto plano ni HTML.")

        return DecodedEmail(
            id=str(gmail_message.get("id", "")),
            thread_id=gmail_message.get("threadId") or gmail_message.get("thread_id"),
            label_ids=tuple(gmail_message.get("labelIds") or gmail_message.get("label_ids") or ()),
            internal_date_ms=_parse_internal_date(
                gmail_message.get("internalDate") or gmail_message.get("internal_date")
            ),
            snippet=str(gmail_message.get("snippet", "")),
            sender=_safe_header(mime_msg, "From"),
            recipient=_safe_header(mime_msg, "To"),
            subject=_safe_header(mime_msg, "Subject"),
            date_header=_safe_header(mime_msg, "Date"),
            root_mime_type=(mime_msg.get_content_type() or "unknown").lower(),
            selected_mime_type=selected_mime,
            detected_charset=charsets[0] if charsets else "utf-8",
            mime_structure=structure,
            attachments=tuple(attachments),
            raw_plain=raw_plain,
            raw_html=raw_html,
            original_content=original_content,
            warnings=tuple(warnings),
        )

    def decode_full_payload(self, gmail_message: dict[str, Any]) -> DecodedEmail:
        """Decodifica un mensaje Gmail obtenido con format='full'."""
        payload = gmail_message.get("payload", {}) or {}
        headers_list = payload.get("headers", []) or []
        headers_map = {
            str(h.get("name", "")).lower(): str(h.get("value", ""))
            for h in headers_list
            if h.get("name")
        }

        plain_parts: list[str] = []
        html_parts: list[str] = []
        attachments: list[EmailAttachment] = []
        charsets: list[str] = []
        warnings: list[str] = []

        def walk_payload(part: dict[str, Any]) -> dict[str, Any]:
            mime_type = str(part.get("mimeType", "application/octet-stream")).lower()
            filename = str(part.get("filename", "") or "")
            body = part.get("body", {}) or {}
            size = int(body.get("size", 0) or 0)
            data = body.get("data")
            attachment_id = body.get("attachmentId")

            part_headers = {
                str(h.get("name", "")).lower(): str(h.get("value", ""))
                for h in part.get("headers", []) or []
                if h.get("name")
            }
            disposition = part_headers.get("content-disposition", "").lower()
            content_id = part_headers.get("content-id", "").strip("<> ") or None

            node: dict[str, Any] = {"mime_type": mime_type, "size": size}
            if filename:
                node["filename"] = filename

            subparts = part.get("parts") or []
            if subparts:
                node["parts"] = [walk_payload(child) for child in subparts]
                return node

            has_inline_cid = content_id is not None and not mime_type.startswith("text/")
            is_inline = (
                "inline" in disposition
                or has_inline_cid
                or (mime_type.startswith("image/") and "attachment" not in disposition)
            )
            is_attachment = (not is_inline) and (
                "attachment" in disposition
                or bool(attachment_id)
                or (bool(filename) and not mime_type.startswith("text/"))
            )

            if is_attachment or is_inline:
                attachments.append(
                    EmailAttachment(
                        filename=filename or f"sin_nombre.{mime_type.split('/')[-1]}",
                        mime_type=mime_type,
                        size=size,
                        is_inline=is_inline,
                        content_id=content_id,
                    )
                )
                return node

            if data and mime_type in {"text/plain", "text/html"}:
                raw_bytes = decode_base64url_bytes(data)
                text, used_enc = decode_bytes_to_text(raw_bytes)
                charsets.append(used_enc)
                if text.strip():
                    if mime_type == "text/plain":
                        plain_parts.append(text)
                    else:
                        html_parts.append(text)
            return node

        structure = walk_payload(payload)
        raw_plain = "\n\n".join(plain_parts)
        raw_html = "\n\n".join(html_parts)
        original_content, selected_mime = _select_primary_content(raw_plain, raw_html)
        if not original_content:
            warnings.append("No se encontro cuerpo de texto plano ni HTML.")

        return DecodedEmail(
            id=str(gmail_message.get("id", "")),
            thread_id=gmail_message.get("threadId"),
            label_ids=tuple(gmail_message.get("labelIds") or ()),
            internal_date_ms=_parse_internal_date(gmail_message.get("internalDate")),
            snippet=str(gmail_message.get("snippet", "")),
            sender=headers_map.get("from", ""),
            recipient=headers_map.get("to", ""),
            subject=headers_map.get("subject", ""),
            date_header=headers_map.get("date", ""),
            root_mime_type=str(payload.get("mimeType", "unknown")).lower(),
            selected_mime_type=selected_mime,
            detected_charset=charsets[0] if charsets else "utf-8",
            mime_structure=structure,
            attachments=tuple(attachments),
            raw_plain=raw_plain,
            raw_html=raw_html,
            original_content=original_content,
            warnings=tuple(warnings),
        )

    def decode_exported_message(self, exported_message: dict[str, Any]) -> DecodedEmail:
        """Adapta mensajes previamente exportados en Fase 1 (mensajes_*.json)."""
        headers = exported_message.get("headers", {}) or {}
        structure = exported_message.get("payload_structure", {}) or {}
        raw_plain = str(exported_message.get("body_plain", "") or "")
        raw_html = str(exported_message.get("body_html", "") or "")
        original_content, selected_mime = _select_primary_content(raw_plain, raw_html)

        attachments: list[EmailAttachment] = []

        def collect_attachments(node: dict[str, Any]) -> None:
            mime_type = str(node.get("mime_type", "")).lower()
            filename = str(node.get("filename", "") or "")
            if filename or mime_type.startswith("image/") or mime_type.startswith("application/"):
                attachments.append(
                    EmailAttachment(
                        filename=filename or f"sin_nombre.{mime_type.split('/')[-1]}",
                        mime_type=mime_type,
                        size=int(node.get("size", 0) or 0),
                        is_inline=mime_type.startswith("image/"),
                    )
                )
            for child in node.get("parts", []) or []:
                collect_attachments(child)

        collect_attachments(structure)

        return DecodedEmail(
            id=str(exported_message.get("id", "")),
            thread_id=exported_message.get("thread_id"),
            label_ids=tuple(exported_message.get("label_ids") or ()),
            internal_date_ms=_parse_internal_date(exported_message.get("internal_date")),
            snippet=str(exported_message.get("snippet", "")),
            sender=str(headers.get("from", "")),
            recipient=str(headers.get("to", "")),
            subject=str(headers.get("subject", "")),
            date_header=str(headers.get("date", "")),
            root_mime_type=str(structure.get("mime_type", "unknown")).lower(),
            selected_mime_type=selected_mime,
            detected_charset="utf-8",
            mime_structure=structure,
            attachments=tuple(attachments),
            raw_plain=raw_plain,
            raw_html=raw_html,
            original_content=original_content,
            warnings=() if original_content else ("No se encontro cuerpo de texto plano ni HTML.",),
        )
