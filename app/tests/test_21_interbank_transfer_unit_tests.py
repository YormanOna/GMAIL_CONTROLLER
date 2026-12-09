"""Prueba 21 (Fase 4.7.3): Pruebas unitarias sinteticas de PichinchaKeyValueTableCleaner y PichinchaInterbankTransferParser."""

import base64
import csv
from datetime import date, datetime, timezone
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
from banks.pichincha import NOTIFICATION_INTERBANK_TRANSFER, PichinchaBankModule
from models.bank import (
    CLEANING_OK,
    CLEANING_PARTIAL_WARNING,
    CLEANING_UNSUPPORTED_TEMPLATE,
)
from models.transaction import (
    CurrencySource,
    ParseStatus,
    TransactionDirection,
    TransactionType,
)
from services.bank_service import BankFlowService


def _build_interbank_html(
    *,
    origin: str | None = "******0001",
    dest_bank: str | None = "DE UNA",
    dest_account: str | None = "******7293",
    tx_date: str | None = "05/12/2026",
    beneficiary: str | None = "BENEFICIARIO PRUEBA",
    beneficiary_id: str | None = "0999999999",
    amount: str | None = "USD 2.15",
    description: str | None = "",
    document: str | None = "33786177",
    extra_decorative: bool = False,
    duplicate_amount: str | None = None,
    unknown_structure: bool = False,
) -> str:
    if unknown_structure:
        return "<html><body><p>TRANSFERENCIA</p><p>Pago realizado correctamente</p><p>Cuenta acreditada: ******7293</p></body></html>"

    deco = (
        "<table><tr><td><img src='banner.png'/></td><td>Banner decorativo</td></tr></table>"
        if extra_decorative
        else ""
    )

    rows: list[str] = []
    pairs = [
        ("Cuenta de origen:", origin),
        ("Banco destino:", dest_bank),
        ("Cuenta acreditada:", dest_account),
        ("Fecha:", tx_date),
        ("Nombre del beneficiario:", beneficiary),
        ("Identificación beneficiario:", beneficiary_id),
        ("Monto:", amount),
        ("Descripción:", description),
        ("Número de documento:", document),
    ]
    for label, val in pairs:
        if val is not None:
            rows.append(f"<tr><td>{label}</td><td>{val}</td></tr>")
    if duplicate_amount is not None:
        rows.append(f"<tr><td>MONTO:</td><td>{duplicate_amount}</td></tr>")

    return f"""<!DOCTYPE html><html><body>
    {deco}
    <table><tr><td>CLIENTE PRUEBA<br/>Tu cédula termina en: ******* 0000</td><td><img src="logo.png"/></td></tr></table>
    <p>TRANSFERENCIA</p>
    <p>Pago realizado correctamente</p>
    <p>Detalle</p>
    <table>{''.join(rows)}</table>
    <table><tr><td></td><td>Verifica que la dirección termine en @pichincha.com</td></tr></table>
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
    msg["Date"] = "Sat, 05 Dec 2026 16:00:00 +0000"
    msg.set_content(html_body, subtype="html", charset="utf-8")
    return {
        "id": email_id,
        "threadId": "thread_ib_1",
        "labelIds": ["Label_TEST"],
        "internalDate": "1796486400000",
        "snippet": "Vista previa",
        "raw": base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii"),
    }


class Phase473InterbankTransferTests(unittest.TestCase):
    def setUp(self) -> None:
        self.flow = BankFlowService(registry=create_default_registry())
        self.mapping = self.flow.associate_label(
            label_id="Label_473",
            label_name="PICHINCHA 473",
            bank_code="pichincha",
        )

    def test_valid_interbank_transfer_with_explicit_currency_destination_bank_and_privacy(self) -> None:
        raw = _raw_email(
            email_id="ib_ok_1",
            html_body=_build_interbank_html(
                amount="USD 2.15",
                description="",
                document="33786177",
                beneficiary_id="1799999999",
            ),
        )
        emails, classifications = self.flow.process_raw_messages([raw], self.mapping)
        clean_res = self.flow.clean_classified_emails(emails, classifications)[0]
        parse_res = self.flow.parse_cleaned_emails([clean_res], emails=emails)[0]

        # Limpiador excluye identificacion personal y conserva concepto vacio
        self.assertEqual(clean_res.status, CLEANING_OK)
        self.assertNotIn("1799999999", clean_res.specific_clean_content)
        self.assertNotIn("Identificación beneficiario", clean_res.sections["Detalle"])
        self.assertIn("Descripción", clean_res.sections["Detalle"])
        self.assertEqual(clean_res.sections["Detalle"]["Descripción"], "")

        # Parser produce BankTransaction exacto
        self.assertEqual(parse_res.status, ParseStatus.OK)
        tx = parse_res.transaction
        assert tx is not None
        self.assertEqual(tx.notification_type, NOTIFICATION_INTERBANK_TRANSFER)
        self.assertEqual(tx.transaction_type, TransactionType.TRANSFER)
        self.assertEqual(tx.direction, TransactionDirection.OUTFLOW)
        self.assertEqual(tx.amount, Decimal("2.15"))
        self.assertEqual(tx.currency, "USD")
        self.assertEqual(tx.currency_source, CurrencySource.EXTRACTED)
        self.assertEqual(tx.destination_bank, "DE UNA")
        self.assertEqual(tx.source_account, "******0001")
        self.assertEqual(tx.destination_account, "******7293")
        self.assertEqual(tx.beneficiary, "BENEFICIARIO PRUEBA")
        self.assertIsNone(tx.description)
        self.assertEqual(tx.reference, "33786177")
        self.assertEqual(tx.transaction_date, date(2026, 12, 5))
        self.assertIsNone(tx.transaction_time)

    def test_filled_concept_missing_reference_and_decorative_tables(self) -> None:
        raw = _raw_email(
            email_id="ib_ok_2",
            html_body=_build_interbank_html(
                amount="USD 8",
                description="Pago almuerzo",
                document=None,
                extra_decorative=True,
            ),
        )
        batch = self.flow.run_full_pipeline([raw], self.mapping, source="local_raw")
        self.assertEqual(batch.summary.valid_transactions, 1)
        tx = batch.transactions[0]
        self.assertEqual(tx.amount, Decimal("8"))
        self.assertEqual(tx.description, "Pago almuerzo")
        self.assertIsNone(tx.reference)  # nunca usa email_id ni inventa referencia
        self.assertIsNone(tx.transaction_time)

    def test_invalid_amount_invalid_currency_and_invalid_date(self) -> None:
        bad_cases = [
            {"amount": "XYZ 10.00"},   # moneda explicita invalida -> error controlado
            {"amount": "USD -5.00"},
            {"amount": "USD 0.00"},
            {"amount": "USD NaN"},
            {"tx_date": "31/02/2026"},
        ]
        for kwargs in bad_cases:
            with self.subTest(kwargs=kwargs):
                raw = _raw_email(email_id="ib_bad", html_body=_build_interbank_html(**kwargs))
                batch = self.flow.run_full_pipeline([raw], self.mapping, source="local_raw")
                self.assertEqual(batch.summary.valid_transactions, 0)
                self.assertEqual(batch.parse_results[0].status, ParseStatus.PARSE_ERROR)
                self.assertIsNone(batch.parse_results[0].transaction)

    def test_missing_required_fields_and_duplicate_contradictory_fields(self) -> None:
        missing_bank = _raw_email(email_id="ib_nobank", html_body=_build_interbank_html(dest_bank=None))
        dup_contradictory = _raw_email(
            email_id="ib_dup",
            html_body=_build_interbank_html(amount="USD 2.15", duplicate_amount="USD 99.00"),
        )
        emails, classes = self.flow.process_raw_messages([missing_bank, dup_contradictory], self.mapping)
        cleaned = self.flow.clean_classified_emails(emails, classes)

        self.assertEqual(cleaned[0].status, CLEANING_PARTIAL_WARNING)
        self.assertFalse(cleaned[0].ready_for_parsing)

        self.assertEqual(cleaned[1].status, CLEANING_PARTIAL_WARNING)
        self.assertFalse(cleaned[1].ready_for_parsing)
        # Conserva el primer valor sin sobrescribir silenciosamente
        self.assertEqual(cleaned[1].sections["Detalle"]["Monto"], "USD 2.15")
        self.assertTrue(any("contradictorio" in w.lower() for w in cleaned[1].warnings))

        parsed = self.flow.parse_cleaned_emails(cleaned, emails=emails)
        self.assertEqual(parsed[0].status, ParseStatus.SKIPPED_NOT_READY)
        self.assertEqual(parsed[1].status, ParseStatus.SKIPPED_NOT_READY)

    def test_unknown_html_structure_incompatible_and_immutability(self) -> None:
        unknown_html = _raw_email(email_id="ib_unk", html_body=_build_interbank_html(unknown_structure=True))
        incompatible = _raw_email(
            email_id="ib_incomp",
            sender="Otro <info@externo.test>",
            subject="Otro asunto",
            html_body="<p>Hola</p>",
        )
        emails, classes = self.flow.process_raw_messages([unknown_html, incompatible], self.mapping)
        orig_html_before = emails[0].raw_html
        orig_clean_before = emails[0].clean_content

        cleaned = self.flow.clean_classified_emails(emails, classes)
        self.assertEqual(cleaned[0].status, CLEANING_UNSUPPORTED_TEMPLATE)
        self.assertEqual(emails[0].raw_html, orig_html_before)
        self.assertEqual(emails[0].clean_content, orig_clean_before)

        batch = self.flow.run_full_pipeline([unknown_html, incompatible], self.mapping, source="local_raw")
        self.assertEqual(batch.summary.valid_transactions, 0)
        self.assertEqual(batch.parse_results[0].status, ParseStatus.SKIPPED_NOT_READY)
        self.assertEqual(batch.parse_results[1].status, ParseStatus.UNSUPPORTED_TYPE)

    def test_exports_include_destination_bank_without_personal_id(self) -> None:
        raw = _raw_email(
            email_id="ib_exp",
            html_body=_build_interbank_html(amount="USD 8", beneficiary_id="1712345678"),
        )
        batch = self.flow.run_full_pipeline([raw], self.mapping, source="local_raw", run_id="20261208_111111")
        with tempfile.TemporaryDirectory() as tmp:
            j_path, c_path, t_path = self.flow.export_financial_results(batch, output_dir=Path(tmp))
            j_text = j_path.read_text(encoding="utf-8")
            t_text = t_path.read_text(encoding="utf-8")
            self.assertNotIn("1712345678", j_text)
            self.assertNotIn("1712345678", t_text)
            j_data = json.loads(j_text)
            self.assertEqual(j_data["transactions"][0]["destination_bank"], "DE UNA")
            with c_path.open("r", encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(rows[0]["destination_bank"], "DE UNA")
            self.assertIn("banco_destino=DE UNA", t_text)


if __name__ == "__main__":
    print("=" * 76)
    print("   FASE 4.7.3 - PRUEBAS UNITARIAS DE TRANSFERENCIAS INTERBANCARIAS")
    print("=" * 76)
    unittest.main(verbosity=2)
