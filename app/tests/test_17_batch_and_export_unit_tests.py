"""Prueba 17 (Fase 4.5 y 4.6): Pruebas unitarias sinteticas de lotes, resumen y exportaciones."""

import base64
import csv
from datetime import date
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

from banks import BankModule, BankRegistry, PichinchaBankModule, create_default_registry
from models.bank import (
    BankConfig,
    CLEANING_OK,
    NOTIFICATION_UNKNOWN,
    SpecificCleaningResult,
)
from models.email_message import EmailMessage
from models.transaction import (
    BankTransaction,
    BatchStatus,
    CurrencySource,
    ParseResult,
    ParseStatus,
    TransactionDirection,
    TransactionType,
)
from services.bank_service import BankFlowService


def _pichincha_html(
    *,
    amount: str = "15.00",
    concept: str = "",
    origin: str = "******0001",
    dest: str = "******0002",
    beneficiary: str = "CLIENTE PRUEBA",
    doc: str = "900001",
    tx_date: str = "08/12/2026",
) -> str:
    return f"""<!DOCTYPE html><html><body>
    <table><tr><td><span>CLIENTE PRUEBA</span><br/><span>Tu cédula termina en: ******* 9999</span></td><td><img src="logo.png"/></td></tr></table>
    <table><tr><td><img src="ok.png"/></td><td>¡Transferencia exitosa!</td></tr></table>
    <p>Hola, CLIENTE PRUEBA,<br/>Realizaste una transferencia.</p>
    <table><tr>
      <td><table><tr><td><strong>Detalle de la transacción</strong><br/>Monto:<br/>Concepto</td></tr></table></td>
      <td><table><tr><td><br/>{amount}<br/>{concept}</td></tr></table></td>
    </tr></table>
    <table><tr>
      <td><table><tr><td><strong>Cuenta de origen</strong><br/>Número de cuenta:</td></tr></table></td>
      <td><table><tr><td><br/>{origin}</td></tr></table></td>
    </tr></table>
    <table><tr>
      <td><table><tr><td><strong>Cuenta destino</strong><br/>Nombre:<br/>Número de cuenta:</td></tr></table></td>
      <td><table><tr><td><br/>{beneficiary}<br/>{dest}</td></tr></table></td>
    </tr></table>
    <table><tr>
      <td><table><tr><td>Documento:<br/>Fecha:</td></tr></table></td>
      <td><table><tr><td>{doc}<br/>{tx_date}</td></tr></table></td>
    </tr></table>
    </body></html>"""


def _raw_email(
    *,
    email_id: str,
    thread_id: str = "thread_1",
    sender: str = "Banco Pichincha <banco@pichincha.com>",
    subject: str = "NOTIFICACION BANCO PICHINCHA",
    html_body: str = "",
) -> dict:
    msg = StdEmailMessage()
    msg["From"] = sender
    msg["To"] = "usuario@ejemplo.test"
    msg["Subject"] = subject
    msg["Date"] = "Tue, 08 Dec 2026 15:00:00 +0000"
    msg.set_content(html_body, subtype="html", charset="utf-8")
    return {
        "id": email_id,
        "threadId": thread_id,
        "labelIds": ["Label_TEST"],
        "internalDate": "1796742000000",
        "snippet": "Vista previa",
        "raw": base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii"),
    }


class _FictionalMultiCurrencyBank(BankModule):
    """Banco ficticio para probar extensibilidad y totales multimoneda/multidireccion."""

    _CFG = BankConfig(
        code="banco_euro",
        name="Banco Euro Demo",
        default_currency="EUR",
        sender_emails=("alertas@bancoeuro.test",),
        sender_domains=("bancoeuro.test",),
        subject_keywords=("ALERTA EURO",),
    )

    class _Cleaner:
        def clean(self, email: EmailMessage, classification) -> SpecificCleaningResult:
            # Formato simple de prueba: "MONTO|MONEDA|DIR|REF"
            parts = email.clean_content.strip().split("|")
            return SpecificCleaningResult(
                email_id=email.id,
                label_id=classification.label_id,
                label_name=classification.label_name,
                bank_code=classification.bank_code,
                bank_name=classification.bank_name,
                notification_type=classification.notification_type,
                status=CLEANING_OK,
                template_name="euro_v1",
                specific_clean_content=email.clean_content,
                sections={"Datos": {"Monto": parts[0], "Moneda": parts[1], "Dir": parts[2], "Ref": parts[3]}},
                has_raw_html=bool(email.raw_html),
                raw_html_length=len(email.raw_html),
                generic_clean_length=len(email.clean_content),
                specific_clean_length=len(email.clean_content),
            )

    class _Parser:
        name = "EuroDemoParser"

        def parse(self, cleaning: SpecificCleaningResult, *, bank_config: BankConfig, email_date=None) -> ParseResult:
            sec = cleaning.sections["Datos"]
            tx = BankTransaction(
                email_id=cleaning.email_id,
                bank_code=cleaning.bank_code,
                bank_name=cleaning.bank_name,
                notification_type=cleaning.notification_type,
                transaction_type=TransactionType.DEPOSIT if sec["Dir"] == "INFLOW" else TransactionType.TRANSFER,
                direction=TransactionDirection(sec["Dir"]),
                amount=Decimal(sec["Monto"]),
                currency=sec["Moneda"],
                currency_source=CurrencySource.EXTRACTED,
                reference=sec["Ref"],
                transaction_date=date(2026, 12, 8),
                email_date=email_date,
            )
            return ParseResult(
                status=ParseStatus.OK,
                email_id=cleaning.email_id,
                bank_code=cleaning.bank_code,
                bank_name=cleaning.bank_name,
                notification_type=cleaning.notification_type,
                parser_name=self.name,
                transaction=tx,
            )

    def __init__(self) -> None:
        self.specific_cleaners = {"MOVIMIENTO_DEMO": self._Cleaner()}
        self.transaction_parsers = {"MOVIMIENTO_DEMO": self._Parser()}

    @property
    def config(self) -> BankConfig:
        return self._CFG

    def _classify_valid_email(self, email: EmailMessage) -> tuple[str, bool, str]:
        if "|" in email.clean_content:
            return "MOVIMIENTO_DEMO", True, "Movimiento demo."
        return NOTIFICATION_UNKNOWN, False, "Desconocido."


class Phase45And46BatchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = create_default_registry()
        self.flow = BankFlowService(registry=self.registry)
        self.mapping = self.flow.associate_label(
            label_id="Label_4546",
            label_name="PICHINCHA DEMO",
            bank_code="pichincha",
        )

    def test_valid_batch_and_same_amount_thread_preserved(self) -> None:
        msgs = [
            _raw_email(email_id="m1", thread_id="same_t", html_body=_pichincha_html(amount="5.50", doc="R1")),
            _raw_email(email_id="m2", thread_id="same_t", html_body=_pichincha_html(amount="5.50", doc="R2")),
        ]
        result = self.flow.run_full_pipeline(msgs, self.mapping, source="local_raw")

        self.assertEqual(result.summary.status, BatchStatus.SUCCESS)
        self.assertEqual(result.summary.total_received, 2)
        self.assertEqual(result.summary.within_limit, 2)
        self.assertEqual(result.summary.unique_processed, 2)
        self.assertEqual(result.summary.valid_transactions, 2)
        self.assertEqual(result.summary.totals_by_currency_direction["USD"]["OUTFLOW"], Decimal("11.00"))

    def test_empty_batch(self) -> None:
        result = self.flow.run_full_pipeline([], self.mapping, source="local_raw")
        self.assertEqual(result.summary.status, BatchStatus.EMPTY)
        self.assertEqual(result.summary.unique_processed, 0)
        self.assertEqual(result.transactions, ())
        self.assertEqual(result.summary.totals_by_currency_direction, {})

    def test_duplicate_occurrences_three_times_and_limit_counts(self) -> None:
        m_dup = _raw_email(email_id="dup_1", html_body=_pichincha_html(amount="10.00", doc="D1"))
        m_ok = _raw_email(email_id="ok_2", html_body=_pichincha_html(amount="2.25", doc="D2"))
        m_extra = _raw_email(email_id="beyond_limit", html_body=_pichincha_html(amount="99.00", doc="D3"))

        # 5 recibidos, limite 4 -> 4 within_limit: dup_1 aparece 3 veces (2 duplicados) + ok_2 = 2 unicos
        result = self.flow.run_full_pipeline(
            [m_dup, m_dup, m_dup, m_ok, m_extra],
            self.mapping,
            source="local_raw",
            max_messages=4,
        )
        s = result.summary
        self.assertEqual(s.total_received, 5)
        self.assertEqual(s.within_limit, 4)
        self.assertEqual(s.duplicate_occurrences, 2)
        self.assertEqual(s.duplicate_email_ids, ("dup_1",))
        self.assertEqual(s.unique_processed, 2)
        self.assertEqual(s.valid_transactions, 2)
        self.assertEqual(s.totals_by_currency_direction["USD"]["OUTFLOW"], Decimal("12.25"))

    def test_mixed_batch_isolates_corrupted_unsupported_and_invalid_without_stopping(self) -> None:
        valid = _raw_email(email_id="ok_1", html_body=_pichincha_html(amount="7.50", doc="R10"))
        unsupported = _raw_email(
            email_id="unsup_1",
            html_body="<html><body><p>Actualización de condiciones.</p></body></html>",
        )
        unknown_tpl = _raw_email(
            email_id="unk_tpl",
            html_body="<html><body><p>¡Transferencia exitosa! Realizaste una transferencia.</p></body></html>",
        )
        corrupted = {"id": "corrupt_1", "raw": ""}  # fuerza ValueError en decoder

        result = self.flow.run_full_pipeline(
            [valid, unsupported, unknown_tpl, corrupted],
            self.mapping,
            source="local_raw",
        )
        s = result.summary
        self.assertEqual(s.status, BatchStatus.PARTIAL)
        self.assertEqual(s.unique_processed, 4)
        self.assertEqual(s.valid_transactions, 1)
        self.assertEqual(s.unsupported_type, 1)
        self.assertEqual(s.skipped_not_ready, 1)
        self.assertEqual(s.processing_errors, 1)
        self.assertEqual(result.processing_errors[0]["email_id"], "corrupt_1")
        self.assertEqual(s.totals_by_currency_direction["USD"]["OUTFLOW"], Decimal("7.50"))

    def test_multicurrency_and_multidirection_totals_with_fictional_bank(self) -> None:
        reg = BankRegistry()
        reg.register(PichinchaBankModule())
        reg.register(_FictionalMultiCurrencyBank())
        flow = BankFlowService(registry=reg)

        self.assertEqual(len(flow.list_available_banks()), 2)
        m = flow.associate_label(label_id="Label_EUR", label_name="EURO", bank_code="banco_euro")
        msgs = [
            _raw_email(email_id="e1", sender="alertas@bancoeuro.test", subject="ALERTA EURO", html_body="<p>10.10|EUR|OUTFLOW|E1</p>"),
            _raw_email(email_id="e2", sender="alertas@bancoeuro.test", subject="ALERTA EURO", html_body="<p>20.20|EUR|OUTFLOW|E2</p>"),
            _raw_email(email_id="e3", sender="alertas@bancoeuro.test", subject="ALERTA EURO", html_body="<p>50.00|EUR|INFLOW|E3</p>"),
            _raw_email(email_id="u1", sender="alertas@bancoeuro.test", subject="ALERTA EURO", html_body="<p>15.00|USD|OUTFLOW|U1</p>"),
        ]
        res = flow.run_full_pipeline(msgs, m, source="local_raw")
        totals = res.summary.totals_by_currency_direction
        self.assertEqual(totals["EUR"]["OUTFLOW"], Decimal("30.30"))
        self.assertEqual(totals["EUR"]["INFLOW"], Decimal("50.00"))
        self.assertEqual(totals["USD"]["OUTFLOW"], Decimal("15.00"))

    def test_exports_consistency_formula_protection_privacy_and_non_overwrite(self) -> None:
        # Concepto y beneficiario con prefijos peligrosos de formula CSV
        msg = _raw_email(
            email_id="csv_1",
            html_body=_pichincha_html(
                amount="12.34",
                concept="=SUM(A1:A10)",
                beneficiary="+HYPERLINK(\"http://x\")",
                doc="00123456",
            ),
        )
        m1 = self.flow.associate_label(label_id="Label_AAA", label_name="ETQ A", bank_code="pichincha")
        m2 = self.flow.associate_label(label_id="Label_BBB", label_name="ETQ B", bank_code="pichincha")
        res1 = self.flow.run_full_pipeline([msg], m1, source="local_raw", run_id="20261208_100000")
        res2 = self.flow.run_full_pipeline([msg], m2, source="local_raw", run_id="20261208_100001")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            j1, c1, t1 = self.flow.export_financial_results(res1, output_dir=tmp_dir)
            j2, c2, t2 = self.flow.export_financial_results(res2, output_dir=tmp_dir)

            # Mismo run_id agrupa JSON/CSV/TXT; etiquetas distintas no se sobrescriben
            self.assertEqual(j1.stem, c1.stem)
            self.assertEqual(j1.stem, t1.stem)
            self.assertNotEqual(j1, j2)

            # Validar JSON sin raw_html ni cedula
            j_text = j1.read_text(encoding="utf-8")
            self.assertNotIn("raw_html", j_text)
            self.assertNotIn("cédula", j_text.lower())
            j_data = json.loads(j_text)
            self.assertEqual(j_data["summary"]["totals_by_currency_direction"]["USD"]["OUTFLOW"], "12.34")
            self.assertEqual(j_data["transactions"][0]["amount"], "12.34")

            # Validar sanitizacion CSV anti-formula
            with c1.open("r", encoding="utf-8", newline="") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["amount"], "12.34")
            self.assertEqual(rows[0]["reference"], "00123456")
            self.assertTrue(rows[0]["description"].startswith("'="))
            self.assertTrue(rows[0]["beneficiary"].startswith("'+"))

            # Validar TXT legible
            t_text = t1.read_text(encoding="utf-8")
            self.assertIn("USD / OUTFLOW: 12.34", t_text)
            self.assertNotIn("cédula", t_text.lower())

    def test_local_raw_validation_rejects_mismatched_label_or_account(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            raw_file = Path(tmp) / "raw_demo.json"
            raw_file.write_text(
                json.dumps({
                    "format": "raw",
                    "account_email": "cuenta.a@ejemplo.test",
                    "label": {"id": "Label_REAL_1", "name": "ETIQUETA 1"},
                    "messages": [],
                }),
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                self.flow.load_local_raw_file(raw_file, expected_label_id="Label_OTRA")
            with self.assertRaises(ValueError):
                self.flow.load_local_raw_file(
                    raw_file,
                    expected_label_id="Label_REAL_1",
                    expected_account_email="otra@ejemplo.test",
                )
            meta, msgs = self.flow.load_local_raw_file(
                raw_file,
                expected_label_id="Label_REAL_1",
                expected_account_email="cuenta.a@ejemplo.test",
            )
            self.assertEqual(meta["label_id"], "Label_REAL_1")
            self.assertEqual(msgs, [])


if __name__ == "__main__":
    print("=" * 72)
    print("   FASE 4.5 Y 4.6 - PRUEBAS UNITARIAS DE LOTES Y EXPORTACIONES")
    print("=" * 72)
    unittest.main(verbosity=2)
