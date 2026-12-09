"""Prueba 23 (Fase 4.7.4): Pruebas unitarias sinteticas de PAGO_TARJETA_DEBITO y RETIRO_CAJERO_DEBITO."""

import base64
import csv
from datetime import date, time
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
    NOTIFICATION_DEBIT_ATM_WITHDRAWAL,
    NOTIFICATION_DEBIT_CARD_PAYMENT,
    NOTIFICATION_DEBIT_INSUFFICIENT_FUNDS,
)
from models.bank import CLEANING_OK, CLEANING_PARTIAL_WARNING, CLEANING_UNSUPPORTED_TEMPLATE
from models.transaction import (
    CurrencySource,
    ParseStatus,
    TransactionDirection,
    TransactionType,
)
from services.bank_service import BankFlowService


def _build_debit_html(
    *,
    kind: str = "payment",  # "payment" | "withdrawal" | "rejected" | "unknown"
    amount: str | None = "$ 4.99",
    counterpart: str | None = "COMERCIO PRUEBA",
    tx_date: str | None = "27/11/2026",
    tx_time: str | None = "11:40",
    card_number: str | None = "************8197",
    extra_decorative: bool = False,
) -> str:
    if kind == "unknown":
        return "<html><body><p>TARJETAS DE DÉBITO</p><p>Pago exitoso</p><p>tu pago con tu Tarjeta de Débito</p></body></html>"

    if kind == "rejected":
        return (
            "<html><body><p>TARJETAS DE DÉBITO</p><p>Fondos insuficientes</p>"
            "<p>El día 27/11/2026 a la(s) 09:01 no se pudo procesar el pago con tu Tarjeta de Débito por falta de fondos.</p>"
            "<table><tr><td>Comercio</td><td>COMERCIO PRUEBA</td></tr>"
            "<tr><td>Fecha</td><td>27/11/2026</td></tr>"
            "<tr><td>Número de tarjeta</td><td>************8197</td></tr></table></body></html>"
        )

    deco = (
        "<table><tr><td><img src='promo.png'/></td><td>Banner visual</td></tr></table>"
        if extra_decorative
        else ""
    )

    time_fragment = f" a la(s) {tx_time}" if tx_time else ""
    if kind == "payment":
        title = "Pago exitoso"
        intro = f"El día 27/11/2026{time_fragment} tu pago con tu Tarjeta de Débito fué realizado exitosamente."
        cp_label = "Comercio"
    else:
        title = "Retiro realizado con éxito"
        intro = f"El día 05/12/2026{time_fragment} tu retiro en cajero automático con tu Tarjeta de Débito fué realizado exitosamente."
        cp_label = "Cajero"

    rows: list[str] = []
    for label, val in (
        ("Monto", amount),
        (cp_label, counterpart),
        ("Fecha", tx_date),
        ("Número de tarjeta", card_number),
    ):
        if val is not None:
            rows.append(f"<tr><td>{label}</td><td>{val}</td></tr>")

    return f"""<!DOCTYPE html><html><body>
    {deco}
    <table><tr><td>CLIENTE PRUEBA<br/>Tu CEDULA termina en: ******* 0000</td><td><img src="logo.png"/></td></tr></table>
    <p>TARJETAS DE DÉBITO</p>
    <p>{title}</p>
    <p>Hola CLIENTE,</p>
    <p>{intro}</p>
    <table>{''.join(rows)}</table>
    <p>Gracias por utilizar nuestros servicios.</p>
    </body></html>"""


def _raw_email(
    *,
    email_id: str,
    html_body: str,
    sender: str = "Banco Pichincha <banco@pichincha.com>",
    subject: str = "NOTIFICACION BANCO PICHINCHA",
) -> dict:
    msg = StdEmailMessage()
    msg["From"] = sender
    msg["To"] = "cliente@ejemplo.test"
    msg["Subject"] = subject
    msg["Date"] = "Fri, 27 Nov 2026 16:42:02 +0000"
    msg.set_content(html_body, subtype="html", charset="utf-8")
    return {
        "id": email_id,
        "threadId": "thread_dc_1",
        "labelIds": ["Label_TEST"],
        "internalDate": "1795797722000",
        "snippet": "Vista previa",
        "raw": base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii"),
    }


class Phase474DebitCardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.flow = BankFlowService(registry=create_default_registry())
        self.mapping = self.flow.associate_label(
            label_id="Label_474",
            label_name="PICHINCHA 474",
            bank_code="pichincha",
        )

    def test_valid_debit_payment_and_atm_withdrawal_differentiated(self) -> None:
        pay_raw = _raw_email(
            email_id="dc_pay_1",
            html_body=_build_debit_html(
                kind="payment",
                amount="$ 4.99",
                counterpart="GOOGLE Google One",
                tx_date="27/11/2026",
                tx_time="11:40",
                card_number="************8197",
                extra_decorative=True,
            ),
        )
        atm_raw = _raw_email(
            email_id="dc_atm_1",
            html_body=_build_debit_html(
                kind="withdrawal",
                amount="$ 60.00",
                counterpart="LUIS SAA",
                tx_date="05/12/2026",
                tx_time="10:13",
                card_number="************8197",
            ),
        )

        batch = self.flow.run_full_pipeline([pay_raw, atm_raw], self.mapping, source="local_raw")
        self.assertEqual(batch.summary.valid_transactions, 2)
        self.assertEqual(batch.summary.totals_by_currency_direction["USD"]["OUTFLOW"], Decimal("64.99"))

        tx_pay, tx_atm = batch.transactions
        # Pago tarjeta debito
        self.assertEqual(tx_pay.notification_type, NOTIFICATION_DEBIT_CARD_PAYMENT)
        self.assertEqual(tx_pay.transaction_type, TransactionType.CARD_PAYMENT)
        self.assertEqual(tx_pay.direction, TransactionDirection.OUTFLOW)
        self.assertEqual(tx_pay.amount, Decimal("4.99"))
        self.assertEqual(tx_pay.currency, "USD")
        self.assertEqual(tx_pay.currency_source, CurrencySource.BANK_CONFIG)
        self.assertEqual(tx_pay.merchant, "GOOGLE Google One")
        self.assertIsNone(tx_pay.atm_location)
        self.assertEqual(tx_pay.card_number_masked, "************8197")
        self.assertIsNone(tx_pay.source_account)
        self.assertIsNone(tx_pay.reference)
        self.assertEqual(tx_pay.transaction_date, date(2026, 11, 27))
        self.assertEqual(tx_pay.transaction_time, time(11, 40))

        # Retiro cajero
        self.assertEqual(tx_atm.notification_type, NOTIFICATION_DEBIT_ATM_WITHDRAWAL)
        self.assertEqual(tx_atm.transaction_type, TransactionType.WITHDRAWAL)
        self.assertEqual(tx_atm.direction, TransactionDirection.OUTFLOW)
        self.assertEqual(tx_atm.amount, Decimal("60.00"))
        self.assertEqual(tx_atm.atm_location, "LUIS SAA")
        self.assertIsNone(tx_atm.merchant)
        self.assertEqual(tx_atm.card_number_masked, "************8197")
        self.assertIsNone(tx_atm.source_account)
        self.assertEqual(tx_atm.transaction_date, date(2026, 12, 5))
        self.assertEqual(tx_atm.transaction_time, time(10, 13))

    def test_missing_time_stays_none_and_explicit_iso_currency_extracted(self) -> None:
        raw = _raw_email(
            email_id="dc_notime",
            html_body=_build_debit_html(kind="payment", amount="USD 12.50", tx_time=None),
        )
        batch = self.flow.run_full_pipeline([raw], self.mapping, source="local_raw")
        tx = batch.transactions[0]
        self.assertEqual(tx.amount, Decimal("12.50"))
        self.assertEqual(tx.currency_source, CurrencySource.EXTRACTED)
        # Nunca copia la hora de email_date
        self.assertIsNone(tx.transaction_time)

    def test_card_privacy_masks_full_pan_and_preserves_original_email(self) -> None:
        full_pan = "4532123456788197"
        raw = _raw_email(
            email_id="dc_pan",
            html_body=_build_debit_html(kind="payment", card_number=full_pan),
        )
        emails, classes = self.flow.process_raw_messages([raw], self.mapping)
        orig_html = emails[0].raw_html
        cleaned = self.flow.clean_classified_emails(emails, classes)
        parsed = self.flow.parse_cleaned_emails(cleaned, emails=emails)

        # Inmutabilidad del correo original
        self.assertEqual(emails[0].raw_html, orig_html)
        # PAN completo nunca aparece en limpio especifico ni en BankTransaction
        self.assertNotIn(full_pan, cleaned[0].specific_clean_content)
        self.assertEqual(parsed[0].transaction.card_number_masked, "************8197")

        batch = self.flow.run_full_pipeline([raw], self.mapping, source="local_raw", run_id="20261208_120000")
        with tempfile.TemporaryDirectory() as tmp:
            j_path, c_path, t_path = self.flow.export_financial_results(batch, output_dir=Path(tmp))
            for fpath in (j_path, c_path, t_path):
                txt = fpath.read_text(encoding="utf-8")
                self.assertNotIn(full_pan, txt)
            with c_path.open("r", encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(rows[0]["card_number_masked"], "************8197")
            self.assertEqual(rows[0]["merchant"], "COMERCIO PRUEBA")
            self.assertEqual(rows[0]["transaction_time"], "11:40:00")

    def test_invalid_amounts_dates_times_and_missing_required_fields(self) -> None:
        bad_parse = [
            {"amount": "XYZ 10.00"},
            {"amount": "$ 0.00"},
            {"amount": "$ -5.00"},
            {"tx_date": "31/02/2026"},
            {"tx_time": "25:99"},
        ]
        for kwargs in bad_parse:
            with self.subTest(kwargs=kwargs):
                raw = _raw_email(email_id="dc_bad", html_body=_build_debit_html(kind="payment", **kwargs))
                batch = self.flow.run_full_pipeline([raw], self.mapping, source="local_raw")
                self.assertEqual(batch.summary.valid_transactions, 0)
                self.assertEqual(batch.parse_results[0].status, ParseStatus.PARSE_ERROR)

        # Campos obligatorios ausentes -> limpieza parcial -> SKIPPED_NOT_READY
        missing_cases = [{"counterpart": None}, {"card_number": None}, {"amount": None}]
        for kwargs in missing_cases:
            with self.subTest(missing=kwargs):
                raw = _raw_email(email_id="dc_miss", html_body=_build_debit_html(kind="withdrawal", **kwargs))
                emails, classes = self.flow.process_raw_messages([raw], self.mapping)
                cleaned = self.flow.clean_classified_emails(emails, classes)
                self.assertEqual(cleaned[0].status, CLEANING_PARTIAL_WARNING)
                parsed = self.flow.parse_cleaned_emails(cleaned, emails=emails)
                self.assertEqual(parsed[0].status, ParseStatus.SKIPPED_NOT_READY)

    def test_rejected_unknown_html_and_incompatible_emails(self) -> None:
        rejected = _raw_email(email_id="dc_rej", html_body=_build_debit_html(kind="rejected"))
        unk_html = _raw_email(email_id="dc_unk", html_body=_build_debit_html(kind="unknown"))
        incomp = _raw_email(
            email_id="dc_incomp",
            sender="Otro <info@externo.test>",
            subject="Promo",
            html_body="<p>Hola</p>",
        )
        batch = self.flow.run_full_pipeline([rejected, unk_html, incomp], self.mapping, source="local_raw")
        self.assertEqual(batch.summary.valid_transactions, 0)
        self.assertEqual(batch.parse_results[0].notification_type, NOTIFICATION_DEBIT_INSUFFICIENT_FUNDS)
        self.assertEqual(batch.parse_results[0].status, ParseStatus.SKIPPED_NON_TRANSACTIONAL)
        self.assertEqual(batch.parse_results[1].status, ParseStatus.SKIPPED_NOT_READY)
        self.assertEqual(batch.parse_results[2].status, ParseStatus.UNSUPPORTED_TYPE)


if __name__ == "__main__":
    print("=" * 76)
    print("   FASE 4.7.4 - PRUEBAS UNITARIAS DE TARJETA DE DEBITO Y CAJERO")
    print("=" * 76)
    unittest.main(verbosity=2)
