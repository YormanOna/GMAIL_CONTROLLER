"""Prueba 14 (Fase 4.2): Pruebas unitarias sinteticas de limpieza especifica (sin datos personales)."""

import base64
from email.message import EmailMessage as StdEmailMessage
from pathlib import Path
import sys
import tempfile
import unittest

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from banks import BankModule, BankRegistry, PichinchaBankModule, create_default_registry
from models.bank import (
    BankConfig,
    CLEANING_OK,
    CLEANING_PARTIAL_WARNING,
    CLEANING_SKIPPED_INCOMPATIBLE,
    CLEANING_UNSUPPORTED_TEMPLATE,
    NOTIFICATION_TRANSFER_SENT,
    NOTIFICATION_UNKNOWN,
    SpecificCleaningResult,
)
from models.email_message import EmailMessage
from services.bank_service import BankFlowService


def _build_pichincha_transfer_html(
    *,
    amount: str = "25.50",
    concept_mode: str = "empty",  # "empty" | "filled" | "absent"
    origin_account: str = "******0001",
    dest_name: str = "CLIENTE PRUEBA",
    dest_account: str = "******0002",
    document: str = "999888777",
    tx_date: str = "08/12/2026",
    extra_decorative_tables: bool = False,
    custom_styles: bool = False,
    misalign_detail_block: bool = False,
    omit_document: bool = False,
) -> str:
    style_attr = (
        'style="color: #112233; padding: 24px; background: #fafafa;" data-theme="v2"'
        if custom_styles
        else 'style="font-family: Arial;"'
    )
    deco_top = (
        "<table><tr><td><img src='banner1.png'/></td></tr></table>"
        "<table><tr><td>Promo decorativa</td><td><img src='icon.png'/></td></tr></table>"
        if extra_decorative_tables
        else ""
    )
    deco_mid = (
        "<table><tr><td>--- separador visual ---</td></tr></table>"
        if extra_decorative_tables
        else ""
    )

    if concept_mode == "empty":
        detail_left = "<strong>Detalle de la transacción</strong><br/>Monto:<br/>Concepto"
        detail_right = f"<br/>{amount}<br/>"
    elif concept_mode == "filled":
        detail_left = "<strong>Detalle de la transacción</strong><br/>Monto:<br/>Concepto"
        detail_right = f"<br/>{amount}<br/>Pago de almuerzo"
    else:  # absent
        detail_left = "<strong>Detalle de la transacción</strong><br/>Monto:"
        detail_right = f"<br/>{amount}"

    if misalign_detail_block:
        detail_right = f"{amount}"  # solo 1 linea frente a 3 etiquetas -> desalineado

    if omit_document:
        doc_left = "Fecha:"
        doc_right = tx_date
    else:
        doc_left = "Documento:<br/>Fecha:"
        doc_right = f"{document}<br/>{tx_date}"

    return f"""<!DOCTYPE html>
<html>
<head><style>.x {{ color: red; }}</style></head>
<body>
  {deco_top}
  <table><tr><td><span>CLIENTE PRUEBA</span><br/><span>Tu cédula termina en: ******* <strong>0000</strong></span></td><td><img src="logo.png"/></td></tr></table>
  <table><tr><td><img src="check.png"/></td><td>¡Transferencia exitosa!</td></tr></table>
  <p>Hola, CLIENTE PRUEBA,<br/>Realizaste una transferencia.</p>
  <table {style_attr}>
    <tr>
      <td><table><tr><td>{detail_left}</td></tr></table></td>
      <td><table><tr><td>{detail_right}</td></tr></table></td>
    </tr>
  </table>
  {deco_mid}
  <table {style_attr}>
    <tr>
      <td><table><tr><td><strong>Cuenta de origen</strong><br/>Número de cuenta:</td></tr></table></td>
      <td><table><tr><td><br/>{origin_account}</td></tr></table></td>
    </tr>
  </table>
  <table {style_attr}>
    <tr>
      <td><table><tr><td><strong>Cuenta destino</strong><br/>Nombre:<br/>Número de cuenta:</td></tr></table></td>
      <td><table><tr><td><br/>{dest_name}<br/>{dest_account}</td></tr></table></td>
    </tr>
  </table>
  <table {style_attr}>
    <tr>
      <td><table><tr><td>{doc_left}</td></tr></table></td>
      <td><table><tr><td>{doc_right}</td></tr></table></td>
    </tr>
  </table>
  <table><tr><td><img src="phone.png"/></td><td>Si no has solicitado este servicio, repórtalo a nuestra Banca Telefónica 02 2999 999</td></tr></table>
  <table><tr><td>Tu seguridad es importante para nosotros. Asegúrate de que termine en @pichincha.com</td></tr></table>
  <table><tr><td>La información contenida en este e-mail es confidencial del BANCO PICHINCHA C.A.</td></tr></table>
</body>
</html>"""


def _make_raw_msg(
    *,
    email_id: str,
    sender: str = "Banco Pichincha <banco@pichincha.com>",
    subject: str = "NOTIFICACION BANCO PICHINCHA",
    html_body: str | None = None,
    plain_body: str | None = None,
    snippet: str = "Vista previa de prueba",
) -> dict:
    msg = StdEmailMessage()
    msg["From"] = sender
    msg["To"] = "cliente.prueba@ejemplo.com"
    msg["Subject"] = subject
    msg["Date"] = "Tue, 08 Dec 2026 15:00:00 +0000"
    if html_body is not None:
        msg.set_content(html_body, subtype="html", charset="utf-8")
    else:
        msg.set_content(plain_body or "", subtype="plain", charset="utf-8")
    raw_b64 = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
    return {
        "id": email_id,
        "threadId": "thread_sintetico",
        "labelIds": ["Label_TEST"],
        "internalDate": "1796742000000",
        "snippet": snippet,
        "raw": raw_b64,
    }


class Phase42SpecificCleaningTests(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = create_default_registry()
        self.flow = BankFlowService(registry=self.registry)
        self.mapping = self.flow.associate_label(
            label_id="Label_PICH_42",
            label_name="PRUEBA PICHINCHA",
            bank_code="pichincha",
        )

    def test_valid_template_with_empty_concept_removes_noise_and_preserves_empty_field(self) -> None:
        raw = _make_raw_msg(
            email_id="msg_empty_concept",
            html_body=_build_pichincha_transfer_html(concept_mode="empty"),
        )
        emails, classifications = self.flow.process_raw_messages([raw], self.mapping)
        results = self.flow.clean_classified_emails(emails, classifications)
        res = results[0]

        self.assertEqual(res.status, CLEANING_OK)
        self.assertTrue(res.ready_for_parsing)
        self.assertEqual(res.warnings, ())
        # Diferencia campo explicitamente vacio (clave presente con valor "")
        detail_sec = res.sections["Detalle de la transacción"]
        self.assertIn("Concepto", detail_sec)
        self.assertEqual(detail_sec["Concepto"], "")
        self.assertEqual(detail_sec["Monto"], "25.50")
        self.assertEqual(res.sections["Cuenta de origen"]["Número de cuenta"], "******0001")
        self.assertEqual(res.sections["Cuenta destino"]["Número de cuenta"], "******0002")
        self.assertEqual(res.sections["Datos de respaldo"]["Documento"], "999888777")
        self.assertEqual(res.sections["Datos de respaldo"]["Fecha"], "08/12/2026")

        # Saludos, cedula, soporte, seguridad y aviso legal eliminados de specific_clean_content
        self.assertNotIn("Hola,", res.specific_clean_content)
        self.assertNotIn("cédula", res.specific_clean_content)
        self.assertNotIn("Banca Telefónica", res.specific_clean_content)
        self.assertNotIn("confidencial", res.specific_clean_content)

    def test_valid_template_with_filled_and_absent_concept(self) -> None:
        raw_filled = _make_raw_msg(
            email_id="msg_filled",
            html_body=_build_pichincha_transfer_html(concept_mode="filled"),
        )
        raw_absent = _make_raw_msg(
            email_id="msg_absent",
            html_body=_build_pichincha_transfer_html(concept_mode="absent"),
        )
        emails, classifications = self.flow.process_raw_messages([raw_filled, raw_absent], self.mapping)
        results = self.flow.clean_classified_emails(emails, classifications)

        self.assertEqual(results[0].status, CLEANING_OK)
        self.assertEqual(results[0].sections["Detalle de la transacción"]["Concepto"], "Pago de almuerzo")

        # Cuando Concepto no existe en la plantilla, la clave NO debe aparecer en sections
        self.assertEqual(results[1].status, CLEANING_OK)
        self.assertNotIn("Concepto", results[1].sections["Detalle de la transacción"])

    def test_resilient_to_decorative_tables_and_style_changes(self) -> None:
        raw = _make_raw_msg(
            email_id="msg_deco",
            html_body=_build_pichincha_transfer_html(
                extra_decorative_tables=True,
                custom_styles=True,
                amount="140.00",
            ),
        )
        emails, classifications = self.flow.process_raw_messages([raw], self.mapping)
        res = self.flow.clean_classified_emails(emails, classifications)[0]

        self.assertEqual(res.status, CLEANING_OK)
        self.assertEqual(res.sections["Detalle de la transacción"]["Monto"], "140.00")

    def test_missing_required_field_returns_partial_warning(self) -> None:
        raw = _make_raw_msg(
            email_id="msg_missing_doc",
            html_body=_build_pichincha_transfer_html(omit_document=True),
        )
        emails, classifications = self.flow.process_raw_messages([raw], self.mapping)
        res = self.flow.clean_classified_emails(emails, classifications)[0]

        self.assertEqual(res.status, CLEANING_PARTIAL_WARNING)
        self.assertFalse(res.ready_for_parsing)
        self.assertTrue(any("Documento" in w for w in res.warnings))

    def test_misaligned_columns_returns_partial_warning_without_fabricating_pairs(self) -> None:
        raw = _make_raw_msg(
            email_id="msg_misaligned",
            html_body=_build_pichincha_transfer_html(misalign_detail_block=True),
        )
        emails, classifications = self.flow.process_raw_messages([raw], self.mapping)
        res = self.flow.clean_classified_emails(emails, classifications)[0]

        self.assertEqual(res.status, CLEANING_PARTIAL_WARNING)
        self.assertFalse(res.ready_for_parsing)
        self.assertNotIn("Detalle de la transacción", res.sections)
        self.assertTrue(any("desalineadas" in w.lower() for w in res.warnings))

    def test_missing_raw_html_never_reconstructs_from_clean_content(self) -> None:
        raw = _make_raw_msg(
            email_id="msg_plain_only",
            html_body=None,
            plain_body=(
                "¡Transferencia exitosa!\n"
                "Realizaste una transferencia.\n"
                "Monto: 10.00\n"
                "Documento: 12345\n"
            ),
        )
        emails, classifications = self.flow.process_raw_messages([raw], self.mapping)
        res = self.flow.clean_classified_emails(emails, classifications)[0]

        self.assertEqual(res.status, CLEANING_UNSUPPORTED_TEMPLATE)
        self.assertFalse(res.ready_for_parsing)
        self.assertFalse(res.has_raw_html)
        self.assertEqual(res.sections, {})
        self.assertTrue(any("HTML original no disponible" in w for w in res.warnings))

    def test_unsupported_notification_and_incompatible_email_statuses(self) -> None:
        unsupported = _make_raw_msg(
            email_id="msg_other_pich",
            html_body="<html><body><p>Actualización de términos del servicio.</p></body></html>",
        )
        incompatible = _make_raw_msg(
            email_id="msg_other_sender",
            sender="Otro <info@externo.test>",
            subject="Promoción",
            html_body="<html><body><p>Descuento especial.</p></body></html>",
        )
        emails, classifications = self.flow.process_raw_messages([unsupported, incompatible], self.mapping)
        results = self.flow.clean_classified_emails(emails, classifications)

        self.assertEqual(results[0].status, CLEANING_UNSUPPORTED_TEMPLATE)
        self.assertFalse(results[0].ready_for_parsing)
        self.assertEqual(results[1].status, CLEANING_SKIPPED_INCOMPATIBLE)
        self.assertFalse(results[1].ready_for_parsing)

    def test_original_email_message_is_preserved_and_immutable(self) -> None:
        raw = _make_raw_msg(
            email_id="msg_immut",
            html_body=_build_pichincha_transfer_html(),
        )
        emails, classifications = self.flow.process_raw_messages([raw], self.mapping)
        em = emails[0]
        raw_html_before = em.raw_html
        orig_before = em.original_content
        clean_before = em.clean_content
        snippet_before = em.snippet

        _ = self.flow.clean_classified_emails(emails, classifications)

        self.assertEqual(em.raw_html, raw_html_before)
        self.assertEqual(em.original_content, orig_before)
        self.assertEqual(em.clean_content, clean_before)
        self.assertEqual(em.snippet, snippet_before)

    def test_multi_cleaner_selection_by_notification_type_and_independent_export(self) -> None:
        class _DummySecondCleaner:
            def clean(self, email: EmailMessage, classification) -> SpecificCleaningResult:
                return SpecificCleaningResult(
                    email_id=email.id,
                    label_id=classification.label_id,
                    label_name=classification.label_name,
                    bank_code=classification.bank_code,
                    bank_name=classification.bank_name,
                    notification_type=classification.notification_type,
                    status=CLEANING_OK,
                    template_name="dummy_card_v1",
                    specific_clean_content="Evento: Consumo tarjeta",
                    sections={"Consumo": {"Comercio": "Cafetería"}},
                    has_raw_html=bool(email.raw_html),
                    raw_html_length=len(email.raw_html),
                    generic_clean_length=len(email.clean_content),
                    specific_clean_length=23,
                )

        class _MultiCleanerBank(BankModule):
            _CFG = BankConfig(
                code="multi_demo",
                name="Banco Multi Demo",
                sender_emails=("alertas@multidemo.test",),
                sender_domains=("multidemo.test",),
                subject_keywords=("ALERTA",),
            )

            def __init__(self) -> None:
                self.specific_cleaners = {"CONSUMO_TARJETA": _DummySecondCleaner()}
                self.transaction_parsers = {}

            @property
            def config(self) -> BankConfig:
                return self._CFG

            def _classify_valid_email(self, email: EmailMessage) -> tuple[str, bool, str]:
                if "consumo" in email.clean_content.lower():
                    return "CONSUMO_TARJETA", True, "Consumo detectado."
                return NOTIFICATION_UNKNOWN, False, "No soportado."

        reg = BankRegistry()
        reg.register(PichinchaBankModule())
        reg.register(_MultiCleanerBank())
        flow = BankFlowService(registry=reg)
        m = flow.associate_label(label_id="Label_MD1", label_name="MULTI", bank_code="multi_demo")
        raw = _make_raw_msg(
            email_id="msg_md_1",
            sender="Alertas <alertas@multidemo.test>",
            subject="ALERTA",
            html_body="<html><body><p>Consumo aprobado en Cafetería.</p></body></html>",
        )
        emails, classifications = flow.process_raw_messages([raw], m)
        cleaned = flow.clean_classified_emails(emails, classifications)
        self.assertEqual(cleaned[0].status, CLEANING_OK)
        self.assertEqual(cleaned[0].template_name, "dummy_card_v1")

        with tempfile.TemporaryDirectory() as tmp:
            txt_path, json_path = flow.export_specific_cleaning(
                mapping=m,
                emails=emails,
                classifications=classifications,
                cleaning_results=cleaned,
                output_dir=Path(tmp),
            )
            self.assertTrue(txt_path.exists() and json_path.exists())
            self.assertIn("specific_clean_multi_demo_multi", txt_path.name)


if __name__ == "__main__":
    print("=" * 68)
    print("   FASE 4.2 - PRUEBAS UNITARIAS SINTETICAS DE LIMPIEZA ESPECIFICA")
    print("=" * 68)
    unittest.main(verbosity=2)
