"""Prueba 15 (Fase 4.3 y 4.4): Pruebas unitarias sinteticas de BankTransaction, ParseResult y PichinchaTransferParser."""

from copy import deepcopy
from datetime import date, datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
import sys
import unittest

APP_DIR = Path(__file__).resolve().parent.parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from banks import PichinchaBankModule, create_default_registry
from models.bank import (
    CLEANING_OK,
    CLEANING_PARTIAL_WARNING,
    NOTIFICATION_TRANSFER_SENT,
    SpecificCleaningResult,
)
from models.transaction import (
    BankTransaction,
    CurrencySource,
    ParseResult,
    ParseStatus,
    TransactionDirection,
    TransactionType,
)
from services.bank_service import BankFlowService


def _make_cleaning_result(
    *,
    email_id: str = "msg_sintetico_01",
    bank_code: str = "pichincha",
    bank_name: str = "Banco Pichincha",
    notification_type: str = NOTIFICATION_TRANSFER_SENT,
    status: str = CLEANING_OK,
    amount: str | None = "25.50",
    concept: str | None = "",
    origin_account: str | None = "******0001",
    dest_account: str | None = "******0002",
    beneficiary: str | None = "CLIENTE PRUEBA",
    reference: str | None = "123456789",
    tx_date: str | None = "08/12/2026",
) -> SpecificCleaningResult:
    detail: dict[str, str] = {}
    if amount is not None:
        detail["Monto"] = amount
    if concept is not None:
        detail["Concepto"] = concept

    origin: dict[str, str] = {}
    if origin_account is not None:
        origin["Número de cuenta"] = origin_account

    dest: dict[str, str] = {}
    if beneficiary is not None:
        dest["Nombre"] = beneficiary
    if dest_account is not None:
        dest["Número de cuenta"] = dest_account

    backup: dict[str, str] = {}
    if reference is not None:
        backup["Documento"] = reference
    if tx_date is not None:
        backup["Fecha"] = tx_date

    sections = {
        "Detalle de la transacción": detail,
        "Cuenta de origen": origin,
        "Cuenta destino": dest,
        "Datos de respaldo": backup,
    }
    return SpecificCleaningResult(
        email_id=email_id,
        label_id="Label_TEST_44",
        label_name="PRUEBA",
        bank_code=bank_code,
        bank_name=bank_name,
        notification_type=notification_type,
        status=status,
        template_name="pichincha_transferencia_enviada_v1",
        source_used="raw_html",
        specific_clean_content="Texto intermedio sintetico",
        sections=sections,
        warnings=("Advertencia previa",) if status == CLEANING_PARTIAL_WARNING else (),
        has_raw_html=True,
        raw_html_length=1000,
        generic_clean_length=300,
        specific_clean_length=150,
    )


class Phase43And44ParserTests(unittest.TestCase):
    def setUp(self) -> None:
        self.module = PichinchaBankModule()
        self.email_dt = datetime(2026, 12, 8, 10, 15, 30, tzinfo=timezone.utc)

    def test_valid_transfer_with_empty_concept_and_bank_config_currency(self) -> None:
        cleaning = _make_cleaning_result(amount="11.00", concept="")
        res = self.module.parse_notification(cleaning, email_date=self.email_dt)

        self.assertEqual(res.status, ParseStatus.OK)
        self.assertTrue(res.is_ok)
        self.assertEqual(res.parser_name, "PichinchaTransferParser")
        self.assertIsNotNone(res.transaction)
        tx = res.transaction
        assert tx is not None
        self.assertEqual(tx.email_id, "msg_sintetico_01")
        self.assertEqual(tx.bank_code, "pichincha")
        self.assertEqual(tx.bank_name, "Banco Pichincha")
        self.assertEqual(tx.transaction_type, TransactionType.TRANSFER)
        self.assertEqual(tx.direction, TransactionDirection.OUTFLOW)
        self.assertEqual(tx.amount, Decimal("11.00"))
        self.assertEqual(tx.currency, "USD")
        self.assertEqual(tx.currency_source, CurrencySource.BANK_CONFIG)
        self.assertEqual(tx.source_account, "******0001")
        self.assertEqual(tx.destination_account, "******0002")
        self.assertEqual(tx.beneficiary, "CLIENTE PRUEBA")
        self.assertIsNone(tx.description)
        self.assertEqual(tx.reference, "123456789")
        self.assertEqual(tx.transaction_date, date(2026, 12, 8))
        self.assertIsNone(tx.transaction_time)
        self.assertEqual(tx.email_date, self.email_dt)

    def test_valid_transfer_with_filled_concept_and_extracted_currency(self) -> None:
        cleaning = _make_cleaning_result(amount="USD 42.75", concept="Pago de internet")
        res = self.module.parse_notification(cleaning, email_date=self.email_dt)

        self.assertEqual(res.status, ParseStatus.OK)
        assert res.transaction is not None
        self.assertEqual(res.transaction.amount, Decimal("42.75"))
        self.assertEqual(res.transaction.currency, "USD")
        self.assertEqual(res.transaction.currency_source, CurrencySource.EXTRACTED)
        self.assertEqual(res.transaction.description, "Pago de internet")

    def test_invalid_zero_negative_nan_infinity_and_missing_amounts(self) -> None:
        bad_amounts = [None, "", "abc", "0", "0.00", "-5.00", "NaN", "Infinity", "-Infinity", "12.3.4"]
        for bad in bad_amounts:
            with self.subTest(amount=bad):
                cleaning = _make_cleaning_result(amount=bad)
                res = self.module.parse_notification(cleaning, email_date=self.email_dt)
                self.assertEqual(res.status, ParseStatus.PARSE_ERROR)
                self.assertIsNone(res.transaction)
                self.assertTrue(res.errors)

    def test_invalid_and_missing_dates(self) -> None:
        for bad_date in (None, "", "31/02/2026", "2026-12-08", "no-es-fecha"):
            with self.subTest(tx_date=bad_date):
                cleaning = _make_cleaning_result(tx_date=bad_date)
                res = self.module.parse_notification(cleaning, email_date=self.email_dt)
                self.assertEqual(res.status, ParseStatus.PARSE_ERROR)
                self.assertIsNone(res.transaction)

    def test_missing_required_template_fields(self) -> None:
        cases = [
            {"origin_account": None},
            {"origin_account": ""},
            {"dest_account": None},
            {"beneficiary": None},
            {"beneficiary": ""},
            {"reference": None},
            {"reference": ""},
        ]
        for kwargs in cases:
            with self.subTest(kwargs=kwargs):
                cleaning = _make_cleaning_result(**kwargs)
                res = self.module.parse_notification(cleaning, email_date=self.email_dt)
                self.assertEqual(res.status, ParseStatus.PARSE_ERROR)
                self.assertIsNone(res.transaction)

    def test_other_bank_incompatible_unsupported_type_and_partial_cleaning(self) -> None:
        other_bank = _make_cleaning_result(bank_code="otro_banco", bank_name="Otro Banco")
        res_other = self.module.parse_notification(other_bank, email_date=self.email_dt)
        self.assertEqual(res_other.status, ParseStatus.SKIPPED_INCOMPATIBLE)
        self.assertIsNone(res_other.transaction)

        unsupported_type = _make_cleaning_result(notification_type="CONSUMO_TARJETA")
        res_unsup = self.module.parse_notification(unsupported_type, email_date=self.email_dt)
        self.assertEqual(res_unsup.status, ParseStatus.UNSUPPORTED_TYPE)
        self.assertIsNone(res_unsup.transaction)

        partial = _make_cleaning_result(status=CLEANING_PARTIAL_WARNING)
        res_partial = self.module.parse_notification(partial, email_date=self.email_dt)
        self.assertEqual(res_partial.status, ParseStatus.SKIPPED_NOT_READY)
        self.assertIsNone(res_partial.transaction)

    def test_parse_result_integrity_invariants(self) -> None:
        valid_tx = BankTransaction(
            email_id="msg_1",
            bank_code="pichincha",
            bank_name="Banco Pichincha",
            notification_type=NOTIFICATION_TRANSFER_SENT,
            transaction_type=TransactionType.TRANSFER,
            direction=TransactionDirection.OUTFLOW,
            amount=Decimal("10.00"),
            currency="USD",
            currency_source=CurrencySource.BANK_CONFIG,
        )

        # OK sin transaccion -> error
        with self.assertRaises(ValueError):
            ParseResult(
                status=ParseStatus.OK,
                email_id="msg_1",
                bank_code="pichincha",
                bank_name="Banco Pichincha",
                notification_type=NOTIFICATION_TRANSFER_SENT,
                transaction=None,
            )

        # Fallido con transaccion -> error
        with self.assertRaises(ValueError):
            ParseResult(
                status=ParseStatus.PARSE_ERROR,
                email_id="msg_1",
                bank_code="pichincha",
                bank_name="Banco Pichincha",
                notification_type=NOTIFICATION_TRANSFER_SENT,
                transaction=valid_tx,
            )

        # Identificadores inconsistentes entre ParseResult y BankTransaction -> error
        with self.assertRaises(ValueError):
            ParseResult(
                status=ParseStatus.OK,
                email_id="msg_DIFERENTE",
                bank_code="pichincha",
                bank_name="Banco Pichincha",
                notification_type=NOTIFICATION_TRANSFER_SENT,
                transaction=valid_tx,
            )

        # BankTransaction rechaza float
        with self.assertRaises(TypeError):
            BankTransaction(
                email_id="msg_float",
                bank_code="pichincha",
                bank_name="Banco Pichincha",
                notification_type=NOTIFICATION_TRANSFER_SENT,
                transaction_type=TransactionType.TRANSFER,
                direction=TransactionDirection.OUTFLOW,
                amount=10.50,  # type: ignore[arg-type]
                currency="USD",
                currency_source=CurrencySource.BANK_CONFIG,
            )

    def test_decimal_precision_json_serialization_and_immutability(self) -> None:
        c1 = _make_cleaning_result(email_id="m1", amount="0.10", reference="REF001")
        c2 = _make_cleaning_result(email_id="m2", amount="0.20", reference="REF002")
        c1_snapshot = deepcopy(c1.sections)

        r1 = self.module.parse_notification(c1, email_date=self.email_dt)
        r2 = self.module.parse_notification(c2, email_date=self.email_dt)

        # Inmutabilidad de SpecificCleaningResult
        self.assertEqual(c1.sections, c1_snapshot)

        # Precision Decimal sin float
        assert r1.transaction is not None and r2.transaction is not None
        self.assertEqual(r1.transaction.amount + r2.transaction.amount, Decimal("0.30"))

        # Serializacion JSON conserva cadena exacta
        serialized = json.loads(json.dumps(r1.to_dict()))
        self.assertIsInstance(serialized["transaction"]["amount"], str)
        self.assertEqual(serialized["transaction"]["amount"], "0.10")

    def test_same_amount_and_date_different_references_both_preserved(self) -> None:
        flow = BankFlowService(registry=create_default_registry())
        c1 = _make_cleaning_result(email_id="same_1", amount="5.50", reference="REF_A", tx_date="07/12/2026")
        c2 = _make_cleaning_result(email_id="same_2", amount="5.50", reference="REF_B", tx_date="07/12/2026")
        results = flow.parse_cleaned_emails([c1, c2])

        self.assertEqual(len(results), 2)
        self.assertTrue(all(r.is_ok for r in results))
        self.assertEqual([r.email_id for r in results], ["same_1", "same_2"])
        self.assertEqual([r.transaction.reference for r in results if r.transaction], ["REF_A", "REF_B"])
        total = sum((r.transaction.amount for r in results if r.transaction), Decimal("0"))
        self.assertEqual(total, Decimal("11.00"))


if __name__ == "__main__":
    print("=" * 72)
    print("   FASE 4.3 Y 4.4 - PRUEBAS UNITARIAS SINTETICAS DE MODELO Y PARSER")
    print("=" * 72)
    unittest.main(verbosity=2)
