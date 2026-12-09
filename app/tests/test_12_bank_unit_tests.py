"""Prueba 12 (Fase 3): Pruebas unitarias sinteticas (sin datos bancarios personales)."""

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
    NOTIFICATION_INCOMPATIBLE,
    NOTIFICATION_TRANSFER_SENT,
    NOTIFICATION_UNKNOWN,
    VALIDATION_INVALID,
    VALIDATION_UNKNOWN,
    VALIDATION_VALID,
)
from models.email_message import EmailMessage
from services.bank_service import BankFlowService


def _make_raw_gmail_message(
    *,
    email_id: str,
    thread_id: str = "thread_demo_1",
    sender: str = "Banco Pichincha <banco@pichincha.com>",
    subject: str = "NOTIFICACION BANCO PICHINCHA",
    html_body: str = "",
    snippet: str = "",
) -> dict:
    msg = StdEmailMessage()
    msg["From"] = sender
    msg["To"] = "cliente.prueba@ejemplo.com"
    msg["Subject"] = subject
    msg["Date"] = "Tue, 08 Dec 2026 15:00:00 +0000"
    msg.set_content(html_body, subtype="html", charset="utf-8")
    raw_b64 = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
    return {
        "id": email_id,
        "threadId": thread_id,
        "labelIds": ["Label_TEST"],
        "internalDate": "1796742000000",
        "snippet": snippet,
        "raw": raw_b64,
    }


class _FictionalBankModule(BankModule):
    """Banco ficticio solo para probar extensibilidad del registro y del servicio."""

    _CONFIG = BankConfig(
        code="banco_ejemplo",
        name="Banco Ejemplo S.A.",
        sender_emails=("alertas@bancoejemplo.test",),
        sender_domains=("bancoejemplo.test",),
        subject_keywords=("ALERTA BANCO EJEMPLO",),
    )

    @property
    def config(self) -> BankConfig:
        return self._CONFIG

    def _classify_valid_email(self, email: EmailMessage) -> tuple[str, bool, str]:
        if "transferencia enviada" in email.clean_content.lower():
            return NOTIFICATION_TRANSFER_SENT, True, "Transferencia ficticia detectada."
        return NOTIFICATION_UNKNOWN, False, "Notificacion ficticia no soportada."


class Phase3BankArchitectureTests(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = create_default_registry()
        self.flow = BankFlowService(registry=self.registry)

    def test_default_registry_contains_only_pichincha(self) -> None:
        banks = self.flow.list_available_banks()
        self.assertEqual([b.config.code for b in banks], ["pichincha"])
        self.assertIsInstance(banks[0], PichinchaBankModule)

    def test_multiple_labels_can_map_to_same_bank_by_label_id(self) -> None:
        m1 = self.flow.associate_label(
            label_id="Label_1001",
            label_name="MIS TRANSFERENCIAS",
            bank_code="pichincha",
        )
        m2 = self.flow.associate_label(
            label_id="Label_1002",
            label_name="MIS TRANSFERENCIAS",  # mismo nombre, distinto ID de Gmail
            bank_code="pichincha",
        )
        self.assertNotEqual(m1.label_id, m2.label_id)
        self.assertEqual(len(self.flow.list_mappings(bank_code="pichincha")), 2)

    def test_pichincha_valid_transfer_sent_classified(self) -> None:
        mapping = self.flow.associate_label(
            label_id="Label_P1",
            label_name="BANCOS",
            bank_code="pichincha",
        )
        raw = _make_raw_gmail_message(
            email_id="msg_tx_01",
            html_body=(
                "<html><body>"
                "<p>¡Transferencia exitosa!</p>"
                "<p>Hola, Cliente Prueba, Realizaste una transferencia.</p>"
                "<p>Monto: 25.00</p>"
                "</body></html>"
            ),
            snippet="Vista previa corta",
        )
        emails, results = self.flow.process_raw_messages([raw], mapping)
        self.assertEqual(len(results), 1)
        res = results[0]
        self.assertEqual(res.email_id, "msg_tx_01")
        self.assertEqual(res.validation.status, VALIDATION_VALID)
        self.assertEqual(res.notification_type, NOTIFICATION_TRANSFER_SENT)
        self.assertTrue(res.is_supported)
        self.assertTrue(res.has_original_content)
        self.assertTrue(emails[0].raw_html)

    def test_pichincha_unknown_notification_not_misclassified(self) -> None:
        mapping = self.flow.associate_label(
            label_id="Label_P1",
            label_name="BANCOS",
            bank_code="pichincha",
        )
        raw = _make_raw_gmail_message(
            email_id="msg_unknown_01",
            html_body="<html><body><p>Actualizacion de terminos y condiciones.</p></body></html>",
            # Aunque el snippet diga transferencia, NO debe usarse como fuente de clasificacion.
            snippet="¡Transferencia exitosa! Realizaste una transferencia.",
        )
        _, results = self.flow.process_raw_messages([raw], mapping)
        res = results[0]
        self.assertEqual(res.validation.status, VALIDATION_VALID)
        self.assertEqual(res.notification_type, NOTIFICATION_UNKNOWN)
        self.assertFalse(res.is_supported)

    def test_incompatible_and_unknown_sender_handling(self) -> None:
        mapping = self.flow.associate_label(
            label_id="Label_P1",
            label_name="BANCOS",
            bank_code="pichincha",
        )
        non_bank = _make_raw_gmail_message(
            email_id="msg_promo_01",
            sender="Tienda <ofertas@comercio.test>",
            subject="Descuentos de temporada",
            html_body="<html><body><p>Aprovecha 20% de descuento.</p></body></html>",
        )
        spoofed_subject = _make_raw_gmail_message(
            email_id="msg_spoof_01",
            sender="Desconocido <alguien@externo.test>",
            subject="NOTIFICACION BANCO PICHINCHA",
            html_body="<html><body><p>¡Transferencia exitosa! Realizaste una transferencia.</p></body></html>",
        )
        _, results = self.flow.process_raw_messages([non_bank, spoofed_subject], mapping)
        self.assertEqual(results[0].validation.status, VALIDATION_INVALID)
        self.assertEqual(results[0].notification_type, NOTIFICATION_INCOMPATIBLE)
        self.assertEqual(results[1].validation.status, VALIDATION_UNKNOWN)
        self.assertEqual(results[1].notification_type, NOTIFICATION_UNKNOWN)

    def test_shared_thread_id_uses_email_id_as_unique_key(self) -> None:
        mapping = self.flow.associate_label(
            label_id="Label_P1",
            label_name="BANCOS",
            bank_code="pichincha",
        )
        m1 = _make_raw_gmail_message(
            email_id="msg_A",
            thread_id="same_thread_99",
            html_body="<html><body><p>¡Transferencia exitosa! Realizaste una transferencia.</p></body></html>",
        )
        m2 = _make_raw_gmail_message(
            email_id="msg_B",
            thread_id="same_thread_99",
            html_body="<html><body><p>¡Transferencia exitosa! Realizaste una transferencia.</p></body></html>",
        )
        _, results = self.flow.process_raw_messages([m1, m2], mapping)
        self.assertEqual([r.email_id for r in results], ["msg_A", "msg_B"])

    def test_extensibility_with_fictional_bank_without_touching_service(self) -> None:
        custom_registry = BankRegistry()
        custom_registry.register(PichinchaBankModule())
        custom_registry.register(_FictionalBankModule())
        flow = BankFlowService(registry=custom_registry)

        self.assertEqual(len(flow.list_available_banks()), 2)
        mapping = flow.associate_label(
            label_id="Label_EXT",
            label_name="OTRO BANCO",
            bank_code="banco_ejemplo",
        )
        raw = _make_raw_gmail_message(
            email_id="msg_ext_01",
            sender="Alertas <alertas@bancoejemplo.test>",
            subject="ALERTA BANCO EJEMPLO",
            html_body="<html><body><p>Transferencia enviada correctamente.</p></body></html>",
        )
        _, results = flow.process_raw_messages([raw], mapping)
        self.assertEqual(results[0].validation.status, VALIDATION_VALID)
        self.assertEqual(results[0].notification_type, NOTIFICATION_TRANSFER_SENT)

    def test_exports_do_not_overwrite_different_labels(self) -> None:
        m1 = self.flow.associate_label(label_id="Label_11111111", label_name="BANCO", bank_code="pichincha")
        m2 = self.flow.associate_label(label_id="Label_22222222", label_name="BANCO", bank_code="pichincha")
        raw = _make_raw_gmail_message(
            email_id="msg_exp_01",
            html_body="<html><body><p>¡Transferencia exitosa! Realizaste una transferencia.</p></body></html>",
        )
        _, res1 = self.flow.process_raw_messages([raw], m1)
        _, res2 = self.flow.process_raw_messages([raw], m2)

        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_path = Path(tmp_dir)
            txt1, json1 = self.flow.export_results(mapping=m1, classifications=res1, output_dir=tmp_path)
            txt2, json2 = self.flow.export_results(mapping=m2, classifications=res2, output_dir=tmp_path)
            self.assertNotEqual(txt1, txt2)
            self.assertNotEqual(json1, json2)
            self.assertTrue(txt1.exists() and json1.exists())
            self.assertTrue(txt2.exists() and json2.exists())


if __name__ == "__main__":
    print("=" * 66)
    print("   FASE 3 - PRUEBAS UNITARIAS SINTETICAS (SIN DATOS PERSONALES)")
    print("=" * 66)
    unittest.main(verbosity=2)
