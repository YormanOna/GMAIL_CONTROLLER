"""Prueba 25 (Fase 4.7.5): Pruebas unitarias sinteticas de PAGO_SERVICIOS y PichinchaServicePaymentParser."""

import base64
import csv
from datetime import date, datetime, time, timezone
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
from banks.pichincha import NOTIFICATION_SERVICE_PAYMENT
from models.bank import CLEANING_OK, CLEANING_PARTIAL_WARNING, CLEANING_UNSUPPORTED_TEMPLATE
from models.transaction import (
    BankTransaction,
    CurrencySource,
    ParseStatus,
    TransactionDirection,
    TransactionType,
)
from services.bank_service import BankFlowService


def _build_service_payment_html(
    *,
    header_date_line: str | None = "Fecha: DOMINGO, 06 DE DICIEMBRE DE 2026 12:48",
    provider: str | None = "TIGO",
    counterpart: str | None = "0998850132",
    base_val: str | None = "USD 2.00",
    fee_val: str | None = "USD 0.00",
    total_val: str | None = "USD 2.00",
    account: str | None = "XXXXXX1100",
    extra_decorative: bool = False,
    unknown_structure: bool = False,
    duplicate_total: str | None = None,
) -> str:
    if unknown_structure:
        return "<html><body><p>Pago de servicios</p><p>El pago se realizó con éxito.</p></body></html>"

    deco = (
        "<table><tr><td><img src='banner.png'/></td><td>Banner informativo</td></tr></table>"
        if extra_decorative
        else ""
    )

    header_row = f"<tr><td>{header_date_line}</td></tr>" if header_date_line is not None else ""

    rows: list[str] = []
    for label, val in (
        ("Empresa:", provider),
        ("Contrapartida:", counterpart),
        ("Valor:", base_val),
        ("Comisión:", fee_val),
        ("Valor total:", total_val),
        ("Cuenta:", account),
    ):
        if val is not None:
            rows.append(f"<tr><td>{label}</td><td>{val}</td></tr>")
    if duplicate_total is not None:
        rows.append(f"<tr><td>Valor total:</td><td>{duplicate_total}</td></tr>")

    return f"""<!DOCTYPE html><html><body>
    {deco}
    <table>
      {header_row}
      <tr><td>Pago de servicios</td></tr>
      <tr><td>CLIENTE PRUEBA</td></tr>
      <tr><td>El pago se realizó con éxito.</td></tr>
      <tr><td>
        <table>
          <tr><td>Detalle</td></tr>
          {''.join(rows)}
        </table>
      </td></tr>
      <tr><td>Si no has solicitado este servicio, repórtalo al (02)2999 999.</td></tr>
    </table>
    <table><tr><td>Nota de descargo: La información contenida en este e-mail es confidencial.</td></tr></table>
    </body></html>"""


def _raw_email(
    *,
    email_id: str,
    html_body: str,
    sender: str = "banco@pichincha.com",
    subject: str = "NOTIFICACION BANCO PICHINCHA",
) -> dict:
    msg = StdEmailMessage()
    msg["From"] = sender
    msg["To"] = "cliente@ejemplo.test"
    msg["Subject"] = subject
    msg["Date"] = "Sun, 06 Dec 2026 17:48:47 +0000"
    msg.set_content(html_body, subtype="html", charset="utf-8")
    return {
        "id": email_id,
        "threadId": "thread_sp_1",
        "labelIds": ["Label_TEST"],
        "internalDate": "1796579327000",
        "snippet": "Vista previa",
        "raw": base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii"),
    }


class Phase475ServicePaymentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.flow = BankFlowService(registry=create_default_registry())
        self.mapping = self.flow.associate_label(
            label_id="Label_475",
            label_name="PICHINCHA 475",
            bank_code="pichincha",
        )

    def test_valid_service_payment_with_zero_fee_and_leading_zero_counterpart(self) -> None:
        raw = _raw_email(
            email_id="sp_ok_1",
            html_body=_build_service_payment_html(
                provider="TIGO",
                counterpart="0998850132",
                base_val="USD 2.00",
                fee_val="USD 0.00",
                total_val="USD 2.00",
                account="XXXXXX1100",
                extra_decorative=True,
            ),
        )
        emails, classes = self.flow.process_raw_messages([raw], self.mapping)
        cleaned = self.flow.clean_classified_emails(emails, classes)[0]

        self.assertEqual(cleaned.status, CLEANING_OK)
        sec = cleaned.sections["Detalle"]
        self.assertEqual(sec["Fecha"], "06 de diciembre de 2026")
        self.assertEqual(sec["Hora"], "12:48")
        self.assertEqual(sec["Contrapartida"], "0998850132")

        batch = self.flow.run_full_pipeline([raw], self.mapping, source="local_raw")
        self.assertEqual(batch.summary.valid_transactions, 1)
        tx = batch.transactions[0]
        self.assertEqual(tx.notification_type, NOTIFICATION_SERVICE_PAYMENT)
        self.assertEqual(tx.transaction_type, TransactionType.PAYMENT)
        self.assertEqual(tx.direction, TransactionDirection.OUTFLOW)
        self.assertEqual(tx.amount, Decimal("2.00"))
        self.assertEqual(tx.base_amount, Decimal("2.00"))
        self.assertEqual(tx.fee_amount, Decimal("0.00"))
        self.assertEqual(tx.currency, "USD")
        self.assertEqual(tx.currency_source, CurrencySource.EXTRACTED)
        self.assertEqual(tx.service_provider, "TIGO")
        self.assertEqual(tx.service_reference, "0998850132")
        self.assertIsNone(tx.reference)  # Nunca usa Contrapartida como reference
        self.assertEqual(tx.source_account, "XXXXXX1100")
        self.assertEqual(tx.transaction_date, date(2026, 12, 6))
        self.assertEqual(tx.transaction_time, time(12, 48))

    def test_positive_fee_spanish_accents_and_optional_counterpart_or_time(self) -> None:
        raw_with_fee = _raw_email(
            email_id="sp_fee",
            html_body=_build_service_payment_html(
                header_date_line="Fecha: MIÉRCOLES, 09 DE NOVIEMBRE DE 2026",
                provider="EMPRESA ELÉCTRICA",
                counterpart=None,
                base_val="USD 18.50",
                fee_val="USD 0.45",
                total_val="USD 18.95",
            ),
        )
        raw_empty_cp = _raw_email(
            email_id="sp_empty_cp",
            html_body=_build_service_payment_html(
                header_date_line="Fecha: 10 de diciembre de 2026 08:05",
                counterpart="",
                base_val="$ 10.00",
                fee_val="$ 0.50",
                total_val="$ 10.50",
            ),
        )
        batch = self.flow.run_full_pipeline([raw_with_fee, raw_empty_cp], self.mapping, source="local_raw")
        self.assertEqual(batch.summary.valid_transactions, 2)

        tx1, tx2 = batch.transactions
        self.assertEqual(tx1.amount, Decimal("18.95"))
        self.assertEqual(tx1.base_amount, Decimal("18.50"))
        self.assertEqual(tx1.fee_amount, Decimal("0.45"))
        self.assertIsNone(tx1.service_reference)
        self.assertIsNone(tx1.reference)
        self.assertEqual(tx1.transaction_date, date(2026, 11, 9))
        # Sin hora en cabecera -> None (nunca se sustituye con email_date)
        self.assertIsNone(tx1.transaction_time)

        self.assertEqual(tx2.currency_source, CurrencySource.BANK_CONFIG)
        self.assertIsNone(tx2.service_reference)
        self.assertEqual(tx2.transaction_date, date(2026, 12, 10))
        self.assertEqual(tx2.transaction_time, time(8, 5))

    def test_arithmetic_mismatch_currency_mismatch_and_invalid_values(self) -> None:
        bad_parse_cases = [
            # base + fee != total
            {"base_val": "USD 2.00", "fee_val": "USD 0.50", "total_val": "USD 2.00"},
            # monedas contradictorias
            {"base_val": "USD 2.00", "fee_val": "EUR 0.00", "total_val": "USD 2.00"},
            # moneda invalida
            {"base_val": "XYZ 2.00", "fee_val": "XYZ 0.00", "total_val": "XYZ 2.00"},
            # comision negativa
            {"base_val": "USD 2.00", "fee_val": "USD -0.50", "total_val": "USD 1.50"},
            # valor base cero
            {"base_val": "USD 0.00", "fee_val": "USD 1.00", "total_val": "USD 1.00"},
            # NaN / Infinity
            {"base_val": "USD NaN", "fee_val": "USD 0.00", "total_val": "USD 2.00"},
            {"total_val": "USD Infinity"},
            # fecha invalida en calendario
            {"header_date_line": "Fecha: 31 DE FEBRERO DE 2026 10:00"},
        ]
        for kwargs in bad_parse_cases:
            with self.subTest(kwargs=kwargs):
                raw = _raw_email(email_id="sp_bad", html_body=_build_service_payment_html(**kwargs))
                batch = self.flow.run_full_pipeline([raw], self.mapping, source="local_raw")
                self.assertEqual(batch.summary.valid_transactions, 0)
                self.assertEqual(batch.parse_results[0].status, ParseStatus.PARSE_ERROR)
                self.assertIsNone(batch.parse_results[0].transaction)

    def test_missing_required_fields_never_assumes_zero_fee_and_detects_duplicates(self) -> None:
        missing_cases = [
            {"fee_val": None},       # Nunca asumir comision 0.00 si falta
            {"base_val": None},
            {"total_val": None},
            {"provider": None},
            {"account": None},
            {"header_date_line": None},
            {"duplicate_total": "USD 99.00"},
        ]
        for kwargs in missing_cases:
            with self.subTest(missing=kwargs):
                raw = _raw_email(email_id="sp_miss", html_body=_build_service_payment_html(**kwargs))
                emails, classes = self.flow.process_raw_messages([raw], self.mapping)
                cleaned = self.flow.clean_classified_emails(emails, classes)[0]
                self.assertEqual(cleaned.status, CLEANING_PARTIAL_WARNING)
                self.assertFalse(cleaned.ready_for_parsing)
                parsed = self.flow.parse_cleaned_emails([cleaned], emails=emails)[0]
                self.assertEqual(parsed.status, ParseStatus.SKIPPED_NOT_READY)
                self.assertIsNone(parsed.transaction)

    def test_bank_transaction_decimal_invariants_for_service_fields(self) -> None:
        with self.assertRaises(TypeError):
            BankTransaction(
                email_id="m1",
                bank_code="pichincha",
                bank_name="Banco Pichincha",
                notification_type=NOTIFICATION_SERVICE_PAYMENT,
                transaction_type=TransactionType.PAYMENT,
                direction=TransactionDirection.OUTFLOW,
                amount=Decimal("2.00"),
                currency="USD",
                currency_source=CurrencySource.EXTRACTED,
                base_amount=2.0,  # type: ignore[arg-type]
            )
        with self.assertRaises(ValueError):
            BankTransaction(
                email_id="m2",
                bank_code="pichincha",
                bank_name="Banco Pichincha",
                notification_type=NOTIFICATION_SERVICE_PAYMENT,
                transaction_type=TransactionType.PAYMENT,
                direction=TransactionDirection.OUTFLOW,
                amount=Decimal("2.00"),
                currency="USD",
                currency_source=CurrencySource.EXTRACTED,
                fee_amount=Decimal("-0.01"),
            )

    def test_unknown_html_incompatible_immutability_and_exports(self) -> None:
        unk = _raw_email(email_id="sp_unk", html_body=_build_service_payment_html(unknown_structure=True))
        incomp = _raw_email(
            email_id="sp_incomp",
            sender="Otro <info@externo.test>",
            subject="Otro",
            html_body="<p>Hola</p>",
        )
        valid = _raw_email(email_id="sp_exp", html_body=_build_service_payment_html())

        emails, classes = self.flow.process_raw_messages([unk, incomp, valid], self.mapping)
        orig_valid_html = emails[2].raw_html
        cleaned = self.flow.clean_classified_emails(emails, classes)
        self.assertEqual(cleaned[0].status, CLEANING_UNSUPPORTED_TEMPLATE)
        self.assertEqual(emails[2].raw_html, orig_valid_html)

        batch = self.flow.run_full_pipeline([valid], self.mapping, source="local_raw", run_id="20261208_123000")
        with tempfile.TemporaryDirectory() as tmp:
            j_path, c_path, t_path = self.flow.export_financial_results(batch, output_dir=Path(tmp))
            j_data = json.loads(j_path.read_text(encoding="utf-8"))
            j_tx = j_data["transactions"][0]
            self.assertEqual(j_tx["service_provider"], "TIGO")
            self.assertEqual(j_tx["service_reference"], "0998850132")
            self.assertEqual(j_tx["base_amount"], "2.00")
            self.assertEqual(j_tx["fee_amount"], "0.00")
            self.assertIsNone(j_tx["reference"])

            with c_path.open("r", encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(rows[0]["service_reference"], "0998850132")
            self.assertEqual(rows[0]["base_amount"], "2.00")
            self.assertEqual(rows[0]["fee_amount"], "0.00")
            self.assertEqual(rows[0]["reference"], "")

            t_text = t_path.read_text(encoding="utf-8")
            self.assertIn("servicio=TIGO", t_text)
            self.assertIn("contrapartida=0998850132", t_text)


if __name__ == "__main__":
    print("=" * 76)
    print("   FASE 4.7.5 - PRUEBAS UNITARIAS DE PAGOS DE SERVICIOS")
    print("=" * 76)
    unittest.main(verbosity=2)
