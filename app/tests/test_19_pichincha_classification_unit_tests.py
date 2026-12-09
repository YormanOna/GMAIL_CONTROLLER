"""Prueba 19 (Fase 4.7.2): Pruebas unitarias sinteticas de clasificacion ampliada y proteccion OTP."""

import base64
from decimal import Decimal
from email.message import EmailMessage as StdEmailMessage
import json
from pathlib import Path
import sys
import tempfile
import unittest

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from banks import create_default_registry
from banks.pichincha import (
    NOTIFICATION_CREDIT_CARD_INFO,
    NOTIFICATION_DEBIT_ATM_WITHDRAWAL,
    NOTIFICATION_DEBIT_CARD_PAYMENT,
    NOTIFICATION_DEBIT_INSUFFICIENT_FUNDS,
    NOTIFICATION_INTERBANK_TRANSFER,
    NOTIFICATION_SECURITY_OTP,
    NOTIFICATION_SERVICE_PAYMENT,
)
from models.bank import NOTIFICATION_TRANSFER_SENT, NOTIFICATION_UNKNOWN
from models.transaction import BatchStatus, ParseStatus
from services.bank_service import BankFlowService


def _raw_email(
    *,
    email_id: str,
    subject: str = "NOTIFICACION BANCO PICHINCHA",
    html_body: str = "",
    snippet: str = "Vista previa",
) -> dict:
    msg = StdEmailMessage()
    msg["From"] = "Banco Pichincha <banco@pichincha.com>"
    msg["To"] = "usuario@ejemplo.test"
    msg["Subject"] = subject
    msg["Date"] = "Tue, 08 Dec 2026 15:00:00 +0000"
    msg.set_content(html_body, subtype="html", charset="utf-8")
    return {
        "id": email_id,
        "threadId": "thread_472",
        "labelIds": ["Label_TEST"],
        "internalDate": "1796742000000",
        "snippet": snippet,
        "raw": base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii"),
    }


def _valid_transfer_sent_html(amount: str = "20.00", doc: str = "100200300") -> str:
    return f"""<!DOCTYPE html><html><body>
    <table><tr><td><img src="ok.png"/></td><td>¡Transferencia exitosa!</td></tr></table>
    <p>Hola, CLIENTE PRUEBA,<br/>Realizaste una transferencia.</p>
    <table><tr>
      <td><table><tr><td><strong>Detalle de la transacción</strong><br/>Monto:<br/>Concepto</td></tr></table></td>
      <td><table><tr><td><br/>{amount}<br/></td></tr></table></td>
    </tr></table>
    <table><tr>
      <td><table><tr><td><strong>Cuenta de origen</strong><br/>Número de cuenta:</td></tr></table></td>
      <td><table><tr><td><br/>******0001</td></tr></table></td>
    </tr></table>
    <table><tr>
      <td><table><tr><td><strong>Cuenta destino</strong><br/>Nombre:<br/>Número de cuenta:</td></tr></table></td>
      <td><table><tr><td><br/>CLIENTE PRUEBA<br/>******0002</td></tr></table></td>
    </tr></table>
    <table><tr>
      <td><table><tr><td>Documento:<br/>Fecha:</td></tr></table></td>
      <td><table><tr><td>{doc}<br/>08/12/2026</td></tr></table></td>
    </tr></table>
    </body></html>"""


class Phase472ClassificationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.flow = BankFlowService(registry=create_default_registry())
        self.mapping = self.flow.associate_label(
            label_id="Label_472",
            label_name="PICHINCHA 472",
            bank_code="pichincha",
        )

    def test_all_new_transactional_types_recognized_but_pending_parser(self) -> None:
        msgs = [
            _raw_email(
                email_id="interbank_1",
                html_body="<p>TRANSFERENCIA</p><p>Pago realizado correctamente</p><table><tr><td>Cuenta acreditada:</td><td>******7293</td></tr></table>",
            ),
            _raw_email(
                email_id="debit_pay_1",
                html_body="<p>TARJETAS DE DÉBITO</p><p>Pago exitoso</p><p>El día 08/12/2026 a la(s) 11:40 tu pago con tu Tarjeta de Débito fué realizado exitosamente.</p>",
            ),
            _raw_email(
                email_id="atm_1",
                html_body="<p>TARJETAS DE DÉBITO</p><p>Retiro realizado con éxito</p><p>El día 08/12/2026 a la(s) 10:13 tu retiro en cajero automático con tu Tarjeta de Débito.</p>",
            ),
            _raw_email(
                email_id="service_1",
                html_body="<p>Pago de servicios</p><p>El pago se realizó con éxito.</p><table><tr><td>Empresa:</td><td>TIGO</td></tr></table>",
            ),
        ]
        _, classifications = self.flow.process_raw_messages(msgs, self.mapping)
        expected_types = [
            NOTIFICATION_INTERBANK_TRANSFER,
            NOTIFICATION_DEBIT_CARD_PAYMENT,
            NOTIFICATION_DEBIT_ATM_WITHDRAWAL,
            NOTIFICATION_SERVICE_PAYMENT,
        ]
        self.assertEqual([c.notification_type for c in classifications], expected_types)
        self.assertTrue(all(c.is_transactional for c in classifications))
        # Desde Fase 4.7.5, los 4 tipos transaccionales nuevos estan soportados.
        self.assertTrue(all(c.is_supported for c in classifications))

        # Verificar que is_transactional=True por si solo NO genera BankTransaction si no hay parser.
        from banks import BankRegistry, PichinchaBankModule
        mod_no_parser = PichinchaBankModule()
        mod_no_parser.transaction_parsers = {}
        reg_no_parser = BankRegistry()
        reg_no_parser.register(mod_no_parser)
        flow_no_parser = BankFlowService(registry=reg_no_parser)
        batch = flow_no_parser.run_full_pipeline([msgs[3]], self.mapping, source="local_raw")
        self.assertEqual(batch.summary.valid_transactions, 0)
        self.assertEqual(batch.summary.unsupported_type, 1)
        self.assertEqual(batch.transactions, ())

    def test_rejected_payment_has_priority_over_payment_keywords(self) -> None:
        # Contiene "TARJETAS DE DÉBITO" y "pago", pero es un rechazo por fondos insuficientes
        rejected = _raw_email(
            email_id="rej_1",
            html_body=(
                "<p>TARJETAS DE DÉBITO</p><p>Fondos insuficientes</p>"
                "<p>No se pudo procesar el pago con tu Tarjeta de Débito por falta de fondos.</p>"
            ),
        )
        _, classifications = self.flow.process_raw_messages([rejected], self.mapping)
        self.assertEqual(classifications[0].notification_type, NOTIFICATION_DEBIT_INSUFFICIENT_FUNDS)
        self.assertFalse(classifications[0].is_transactional)

        batch = self.flow.run_full_pipeline([rejected], self.mapping, source="local_raw")
        self.assertEqual(batch.summary.skipped_non_transactional, 1)
        self.assertEqual(batch.summary.valid_transactions, 0)
        self.assertEqual(batch.parse_results[0].status, ParseStatus.SKIPPED_NON_TRANSACTIONAL)

    def test_credit_card_info_and_unknown_stay_separate(self) -> None:
        cc_info = _raw_email(
            email_id="cc_1",
            subject="Bienvenido",
            html_body="<p>TARJETAS DE CRÉDITO</p><p>Tu tarjeta de Crédito está lista</p><p>Resumen de tu solicitud</p>",
        )
        unknown = _raw_email(
            email_id="unk_1",
            html_body="<p>Comunicado general de mantenimiento programado.</p>",
        )
        batch = self.flow.run_full_pipeline([cc_info, unknown], self.mapping, source="local_raw")
        self.assertEqual(batch.parse_results[0].notification_type, NOTIFICATION_CREDIT_CARD_INFO)
        self.assertEqual(batch.parse_results[0].status, ParseStatus.SKIPPED_NON_TRANSACTIONAL)
        self.assertEqual(batch.parse_results[1].notification_type, NOTIFICATION_UNKNOWN)
        self.assertEqual(batch.parse_results[1].status, ParseStatus.UNSUPPORTED_TYPE)
        self.assertEqual(batch.summary.skipped_non_transactional, 1)
        self.assertEqual(batch.summary.unsupported_type, 1)

    def test_otp_code_is_never_leaked_in_classification_or_exports_and_original_intact(self) -> None:
        secret_otp = "847291"
        otp_msg = _raw_email(
            email_id="otp_1",
            subject="Banca Electrónica - Información Código de Seguridad",
            html_body=f"<p>Información código de seguridad</p><p>El código de seguridad para realizar tu transacción es: {secret_otp}</p>",
            snippet=f"El código de seguridad para realizar tu transacción es: {secret_otp}",
        )
        emails, classifications = self.flow.process_raw_messages([otp_msg], self.mapping)
        # Correo original intacto
        self.assertIn(secret_otp, emails[0].raw_html)
        # Clasificacion redacta snippet y no expone OTP
        self.assertEqual(classifications[0].notification_type, NOTIFICATION_SECURITY_OTP)
        self.assertFalse(classifications[0].is_transactional)
        self.assertNotIn(secret_otp, json.dumps(classifications[0].to_dict()))

        batch = self.flow.run_full_pipeline([otp_msg], self.mapping, source="local_raw")
        self.assertNotIn(secret_otp, json.dumps(batch.to_dict()))

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            cls_txt, cls_json = self.flow.export_results(
                mapping=self.mapping,
                classifications=classifications,
                output_dir=tmp_dir,
            )
            fin_json, fin_csv, fin_txt = self.flow.export_financial_results(batch, output_dir=tmp_dir)
            for exported_file in (cls_txt, cls_json, fin_json, fin_csv, fin_txt):
                content = exported_file.read_text(encoding="utf-8")
                self.assertNotIn(secret_otp, content, f"OTP filtrado en {exported_file.name}")

    def test_batch_with_valid_and_non_transactional_only_is_success(self) -> None:
        tx_msg = _raw_email(email_id="tx_ok_1", html_body=_valid_transfer_sent_html(amount="15.25", doc="777111"))
        rej_msg = _raw_email(
            email_id="rej_ok_2",
            html_body="<p>TARJETAS DE DÉBITO</p><p>Fondos insuficientes</p><p>No se pudo procesar el pago.</p>",
        )
        otp_msg = _raw_email(
            email_id="otp_ok_3",
            subject="Banca Electrónica - Información Código de Seguridad",
            html_body="<p>Información código de seguridad</p><p>El código de seguridad para realizar tu transacción es: 999888</p>",
        )
        batch = self.flow.run_full_pipeline([tx_msg, rej_msg, otp_msg], self.mapping, source="local_raw")
        s = batch.summary
        self.assertEqual(s.status, BatchStatus.SUCCESS)
        self.assertEqual(s.valid_transactions, 1)
        self.assertEqual(s.skipped_non_transactional, 2)
        self.assertEqual(s.unsupported_type, 0)
        self.assertEqual(s.parse_errors, 0)
        self.assertEqual(s.processing_errors, 0)
        self.assertEqual(s.totals_by_currency_direction["USD"]["OUTFLOW"], Decimal("15.25"))


if __name__ == "__main__":
    print("=" * 74)
    print("   FASE 4.7.2 - PRUEBAS UNITARIAS DE CLASIFICACION AMPLIADA Y OTP")
    print("=" * 74)
    unittest.main(verbosity=2)
