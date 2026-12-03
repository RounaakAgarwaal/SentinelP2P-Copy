"""Structured invoice extraction tests with an isolated SQLite database."""

from __future__ import annotations

import json
import importlib.util
import sqlite3
import sys
import tempfile
import types
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.repositories.invoice_uploads import InvoiceUploadRepository  # noqa: E402
from app.services.invoice_structured_extraction import (  # noqa: E402
    InvoiceStructuredExtractionService,
    StructuredInvoiceAlreadyProcessing,
    StructuredInvoiceExtractionFailure,
    StructuredInvoiceSourceNotReady,
    StructuredInvoiceUploadNotFound,
)
from app.services.invoice_uploads import InvoiceUploadService  # noqa: E402
from tests.mongo_test_support import use_mongo_test_database
from app.services.ollama_provider import OllamaProviderError  # noqa: E402


class FakeValidatedInvoice:
    def __init__(self, value: dict) -> None:
        self.value = value
        self.source_page_references = value.get("source_page_references", {})
        self.line_items = value.get("line_items", [])

    def model_dump(self, mode: str = "python") -> dict:
        return self.value


class FakeInvoiceSchema:
    invalid = False
    validation_error = False

    @classmethod
    def model_json_schema(cls) -> dict:
        return {"type": "object", "additionalProperties": False}

    @classmethod
    def model_validate(cls, value: dict) -> FakeValidatedInvoice:
        if cls.validation_error:
            class FakeValidationError(ValueError):
                def errors(self) -> list[dict]:
                    return [{
                        "loc": ("vendor_name",),
                        "type": "string_type",
                        "input": "SENSITIVE VENDOR NAME",
                    }]

            raise FakeValidationError("invalid value: SENSITIVE VENDOR NAME")
        if cls.invalid or not isinstance(value, dict):
            raise ValueError("invalid schema response")
        if "extra_unvalidated_field" in value:
            raise ValueError("extra field")
        return FakeValidatedInvoice(value)


class InvoiceStructuredExtractionTests(unittest.TestCase):
    def setUp(self) -> None:
        use_mongo_test_database()
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.data_dir = self.root / "data"
        self.upload_dir = self.data_dir / "invoice_uploads"
        self.database = self.data_dir / "investigations.sqlite3"
        self.repository = InvoiceUploadRepository(self.database)
        self.upload_service = InvoiceUploadService(
            self.repository,
            data_dir=self.data_dir,
            upload_dir=self.upload_dir,
            max_upload_bytes=1024 * 1024,
        )
        self.provider = Mock()
        self.provider.model = "qwen-local"
        self.provider.extract.return_value = json.dumps({
            "invoice_number": "INV-SAMPLE-7",
            "invoice_date": "2026-03-04",
            "due_date": None,
            "currency": "EUR",
            "subtotal": "100.00",
            "tax_amount": "20.00",
            "total_amount": "120.00",
            "payment_terms": None,
            "vendor_name": "Example Supplier",
            "vendor_address": None,
            "vendor_tax_id": None,
            "vendor_email": None,
            "vendor_phone": None,
            "buyer_name": "Example Buyer",
            "buyer_address": None,
            "buyer_tax_id": None,
            "purchase_order_number": "PO-700",
            "line_items": [{
                "description": "Service",
                "quantity": "2",
                "unit": "hours",
                "unit_price": "50.00",
                "tax_rate": "20",
                "amount": "100.00",
            }],
            "confidence": "0.91",
            "uncertain_fields": [],
            "missing_fields": [
                "due_date", "payment_terms", "vendor_address", "vendor_tax_id",
                "vendor_email", "vendor_phone", "buyer_address", "buyer_tax_id",
            ],
            "warnings": [],
            "source_page_references": {
                "invoice_number": [1], "invoice_date": [1], "currency": [2],
                "subtotal": [2], "tax_amount": [2], "total_amount": [2],
                "vendor_name": [1], "buyer_name": [1], "purchase_order_number": [1],
                "line_items[0].description": [2], "line_items[0].quantity": [2],
                "line_items[0].unit": [2], "line_items[0].unit_price": [2],
                "line_items[0].tax_rate": [2], "line_items[0].amount": [2],
            },
        })
        self.service = InvoiceStructuredExtractionService(self.repository, provider=self.provider)
        self.schema_module = types.ModuleType("app.schemas.invoice_structured_extraction")
        self.schema_module.StructuredInvoiceData = FakeInvoiceSchema
        FakeInvoiceSchema.invalid = False
        FakeInvoiceSchema.validation_error = False

    def tearDown(self) -> None:
        self.temp.cleanup()

    def stage_pdf(self, *, pages: list[dict] | None = None, phase2_status: str = "completed") -> str:
        staged_pages = pages or [
            {"page_number": 1, "text": "Invoice INV-SAMPLE-7"},
            {"page_number": 2, "text": "total EUR 120.00"},
        ]
        with patch("app.services.invoice_uploads._validate_pdf"):
            upload, _ = self.upload_service.store(
                "uploaded.pdf", "application/pdf",
                BytesIO(b"%PDF-1.7\nsource\n" + json.dumps(staged_pages).encode() + b"\n%%EOF"),
            )
        self.repository.begin_extraction(upload["upload_id"], "2026-04-01T00:00:00+00:00")
        self.repository.finish_extraction(
            upload["upload_id"],
            status=phase2_status,
            pages=staged_pages,
            updated_at="2026-04-01T00:00:01+00:00",
        )
        return upload["upload_id"]

    def run_extraction(self, upload_id: str) -> dict:
        with patch.dict(sys.modules, {"app.schemas.invoice_structured_extraction": self.schema_module}):
            return self.service.extract(upload_id)

    def test_successful_extraction_preserves_fields_model_and_page_references(self) -> None:
        upload_id = self.stage_pdf(pages=[
            {"page_number": 1, "text": "Invoice INV-SAMPLE-7"},
            {"page_number": 2, "text": "Total EUR 120.00"},
        ])

        result = self.run_extraction(upload_id)

        self.assertEqual(result["structured_extraction_status"], "completed")
        self.assertEqual(result["model"], "qwen-local")
        self.assertEqual(result["structured_result"]["currency"], "EUR")
        self.assertEqual(result["structured_result"]["purchase_order_number"], "PO-700")
        self.assertIsNone(result["structured_result"]["due_date"])
        self.assertIn("invoice_date", result["structured_result"]["source_page_references"])
        self.assertEqual(result["structured_result"]["source_page_references"]["total_amount"], [2])
        self.assertEqual(
            result["structured_result"]["source_page_references"]["line_items[0].description"], [2],
        )
        self.provider.extract.assert_called_once()
        self.assertEqual(self.provider.extract.call_args.kwargs["pages"][1]["text"], "Total EUR 120.00")

    def test_malformed_json_and_invalid_schema_are_failed_without_fabrication(self) -> None:
        upload_id = self.stage_pdf()
        self.provider.extract.return_value = "{not-json"
        with self.assertLogs("app.services.invoice_structured_extraction", level="WARNING") as logs:
            with self.assertRaises(StructuredInvoiceExtractionFailure) as malformed:
                self.run_extraction(upload_id)
        self.assertEqual(malformed.exception.code, "malformed_model_json")
        self.assertEqual(self.provider.extract.call_count, 2)
        self.assertIn("complete JSON object", self.provider.extract.call_args.kwargs["validation_feedback"][0])
        self.assertIn("JSONDecodeError", "\n".join(logs.output))
        self.assertNotIn("not-json", "\n".join(logs.output))
        self.assertEqual(self.repository.get_structured_extraction(upload_id)["structured_extraction_status"], "failed")
        self.assertIsNone(self.repository.get_structured_extraction(upload_id)["structured_result"])

        FakeInvoiceSchema.invalid = True
        self.provider.extract.return_value = "{}"
        with self.assertRaises(StructuredInvoiceExtractionFailure) as invalid:
            self.run_extraction(upload_id)
        self.assertEqual(invalid.exception.code, "invalid_model_output")
        self.assertEqual(self.provider.extract.call_count, 4)

    def test_qwen_style_display_label_reference_retries_with_exact_field_key(self) -> None:
        upload_id = self.stage_pdf()
        output = json.loads(self.provider.extract.return_value)
        output["source_page_references"] = {"Invoice Number": [1]}
        valid_output = json.loads(self.provider.extract.return_value)
        self.provider.extract.side_effect = [json.dumps(output), json.dumps(valid_output)]

        with self.assertLogs("app.services.invoice_structured_extraction", level="WARNING") as logs:
            result = self.run_extraction(upload_id)

        self.assertEqual(result["structured_extraction_status"], "completed")
        self.assertEqual(self.provider.extract.call_count, 2)
        self.assertIsNone(self.provider.extract.call_args_list[0].kwargs["validation_feedback"])
        self.assertEqual(len(self.provider.extract.call_args_list[1].kwargs["validation_feedback"]), 1)
        feedback = self.provider.extract.call_args_list[1].kwargs["validation_feedback"][0]
        for allowed_name in (
            "invoice_number", "invoice_date", "due_date", "currency", "subtotal",
            "tax_amount", "total_amount", "payment_terms", "vendor_name", "vendor_address",
            "vendor_tax_id", "vendor_email", "vendor_phone", "buyer_name", "buyer_address",
            "buyer_tax_id", "purchase_order_number", "line_items[0].description", "unit_price",
        ):
            self.assertIn(allowed_name, feedback)
        self.assertIn("Do not use labels", feedback)
        self.assertIn("line_items[0]", feedback)
        self.assertIn("source_field_reference_invalid", "\n".join(logs.output))
        self.assertNotIn("Invoice Number", "\n".join(logs.output))

    def test_purchase_order_reference_is_extracted_from_p_o_label(self) -> None:
        upload_id = self.stage_pdf(pages=[{
            "page_number": 1,
            "text": "Invoice INV-2026-0142\nP.O. Number: PO-77310",
        }])
        output = {
            "invoice_number": None,
            "invoice_date": None,
            "due_date": None,
            "currency": None,
            "subtotal": None,
            "tax_amount": None,
            "total_amount": None,
            "payment_terms": None,
            "vendor_name": None,
            "vendor_address": None,
            "vendor_tax_id": None,
            "vendor_email": None,
            "vendor_phone": None,
            "buyer_name": None,
            "buyer_address": None,
            "buyer_tax_id": None,
            "purchase_order_number": "PO-77310",
            "line_items": [],
            "confidence": "0.98",
            "uncertain_fields": [],
            "missing_fields": [],
            "warnings": [],
            "source_page_references": {"purchase_order_number": [1]},
        }
        self.provider.extract.return_value = json.dumps(output)

        result = self.run_extraction(upload_id)

        self.assertEqual(result["structured_result"]["purchase_order_number"], "PO-77310")
        self.assertEqual(result["structured_result"]["source_page_references"], {"purchase_order_number": [1]})

    def test_labeled_invoice_number_null_with_citation_recovers_exact_value_without_retry(self) -> None:
        upload_id = self.stage_pdf(pages=[{
            "page_number": 1,
            "text": "Invoice Number: NS-TEST-2026-0087",
        }])
        first_attempt = json.loads(self.provider.extract.return_value)
        first_attempt["invoice_number"] = None
        first_attempt["missing_fields"].append("invoice_number")
        first_attempt["source_page_references"] = {
            key: [1] for key in first_attempt["source_page_references"]
        }
        # Reproduces the live mismatch: null value with an invoice-number page citation.
        self.assertEqual(first_attempt["source_page_references"]["invoice_number"], [1])
        self.provider.extract.return_value = json.dumps(first_attempt)

        result = self.run_extraction(upload_id)

        self.assertEqual(result["structured_result"]["invoice_number"], "NS-TEST-2026-0087")
        self.assertEqual(result["structured_result"]["source_page_references"]["invoice_number"], [1])
        self.assertEqual(self.provider.extract.call_count, 1)
        self.assertIsNone(self.provider.extract.call_args.kwargs["validation_feedback"])

    def test_null_invoice_number_is_recovered_from_each_supported_label(self) -> None:
        cases = (
            ("Invoice Number: INV-EXACT-101", "INV-EXACT-101"),
            ("Invoice No.: INV-EXACT-102", "INV-EXACT-102"),
            ("Invoice # INV-EXACT-103", "INV-EXACT-103"),
            ("Bill Number: INV-EXACT-104", "INV-EXACT-104"),
        )
        for page_text, expected in cases:
            with self.subTest(label=page_text.split(":", 1)[0]):
                upload_id = self.stage_pdf(pages=[{"page_number": 1, "text": page_text}])
                output = json.loads(self.provider.extract.return_value)
                output["invoice_number"] = None
                output["missing_fields"].append("invoice_number")
                output["source_page_references"] = {
                    key: [1] for key in output["source_page_references"]
                }
                self.provider.extract.reset_mock()
                self.provider.extract.return_value = json.dumps(output)

                result = self.run_extraction(upload_id)

                self.assertEqual(result["structured_result"]["invoice_number"], expected)
                self.assertEqual(
                    result["structured_result"]["source_page_references"]["invoice_number"], [1],
                )
                self.assertNotIn("invoice_number", result["structured_result"]["missing_fields"])
                self.assertEqual(self.provider.extract.call_count, 1)

    def test_invoice_number_fallback_uses_actual_matching_page_and_corrects_citation(self) -> None:
        upload_id = self.stage_pdf(pages=[
            {"page_number": 1, "text": "Cover page"},
            {"page_number": 3, "text": "Bill Number: BILL-EXACT-303"},
        ])
        output = json.loads(self.provider.extract.return_value)
        output["invoice_number"] = None
        output["missing_fields"].append("invoice_number")
        output["source_page_references"] = {
            key: [1] for key in output["source_page_references"]
        }
        self.provider.extract.return_value = json.dumps(output)

        result = self.run_extraction(upload_id)

        self.assertEqual(result["structured_result"]["invoice_number"], "BILL-EXACT-303")
        self.assertEqual(result["structured_result"]["source_page_references"]["invoice_number"], [3])
        self.assertNotIn("invoice_number", result["structured_result"]["missing_fields"])

    def test_invoice_number_fallback_rejects_dates_gst_phone_and_purchase_order_ids(self) -> None:
        incorrect_candidates = (
            "2026-03-04",
            "27ABCDE1234F1Z5",
            "9876543210",
            "PO-77310",
        )
        for candidate in incorrect_candidates:
            with self.subTest(candidate_type=candidate):
                upload_id = self.stage_pdf(pages=[{
                    "page_number": 1,
                    "text": f"Invoice Number: {candidate}",
                }])
                output = json.loads(self.provider.extract.return_value)
                output["invoice_number"] = None
                output["missing_fields"].append("invoice_number")
                output["source_page_references"] = {
                    key: [1] for key in output["source_page_references"]
                    if key != "invoice_number"
                }
                self.provider.extract.reset_mock()
                self.provider.extract.return_value = json.dumps(output)

                result = self.run_extraction(upload_id)

                self.assertIsNone(result["structured_result"]["invoice_number"])
                self.assertIn("invoice_number", result["structured_result"]["missing_fields"])
                self.assertNotIn("invoice_number", result["structured_result"]["source_page_references"])
                self.assertEqual(self.provider.extract.call_count, 1)

    def test_invoice_number_fallback_preserves_missing_when_label_is_absent_or_ambiguous(self) -> None:
        for page_text in (
            "Invoice INV-UNLABELED-55",
            "Invoice Number: INV-FIRST-1\nBill Number: INV-SECOND-2",
        ):
            with self.subTest(text=page_text):
                upload_id = self.stage_pdf(pages=[{"page_number": 1, "text": page_text}])
                output = json.loads(self.provider.extract.return_value)
                output["invoice_number"] = None
                output["missing_fields"].append("invoice_number")
                output["source_page_references"] = {
                    key: [1] for key in output["source_page_references"]
                    if key != "invoice_number"
                }
                self.provider.extract.reset_mock()
                self.provider.extract.return_value = json.dumps(output)

                result = self.run_extraction(upload_id)

                self.assertIsNone(result["structured_result"]["invoice_number"])
                self.assertIn("invoice_number", result["structured_result"]["missing_fields"])
                self.assertNotIn("invoice_number", result["structured_result"]["source_page_references"])

    def test_null_scalar_fields_recover_only_from_clear_labels_with_page_provenance(self) -> None:
        page_text = """Invoice Number: NS-SYNTH-2026-0087
Invoice Date: 2026-03-04
Due Date: 2026-04-03
Currency: USD
Subtotal: $1,200.00
Tax Amount: 96.00
Total Amount: $1,296.00
Payment Terms: Net 30 days
Vendor Name: Larkfield Stationers
Vendor Address: 14 Market Road, Pune
Vendor Tax ID: 27ABCDE1234F1Z5
Vendor Email: billing@larkfield.example
Buyer Name: Sentinel Buyer Ltd
Buyer Address: 8 Finance Street, Mumbai
Buyer Tax ID: 27XYZDE1234F1Z7
Purchase Order Number (P.O.): PO-SYNTH-90821"""
        upload_id = self.stage_pdf(pages=[{"page_number": 4, "text": page_text}])
        output = json.loads(self.provider.extract.return_value)
        recoverable = (
            "invoice_number", "invoice_date", "due_date", "currency", "subtotal",
            "tax_amount", "total_amount", "payment_terms", "vendor_name", "vendor_address",
            "vendor_tax_id", "vendor_email", "buyer_name", "buyer_address", "buyer_tax_id",
            "purchase_order_number",
        )
        for field in recoverable:
            output[field] = None
            output["missing_fields"].append(field)
            output["source_page_references"].pop(field, None)
        output["source_page_references"] = {
            key: [4] for key in output["source_page_references"]
        }
        self.provider.extract.return_value = json.dumps(output)

        result = self.run_extraction(upload_id)["structured_result"]

        expected = {
            "invoice_number": "NS-SYNTH-2026-0087",
            "invoice_date": "2026-03-04",
            "due_date": "2026-04-03",
            "currency": "USD",
            "subtotal": "1200.00",
            "tax_amount": "96.00",
            "total_amount": "1296.00",
            "payment_terms": "Net 30 days",
            "vendor_name": "Larkfield Stationers",
            "vendor_address": "14 Market Road, Pune",
            "vendor_tax_id": "27ABCDE1234F1Z5",
            "vendor_email": "billing@larkfield.example",
            "buyer_name": "Sentinel Buyer Ltd",
            "buyer_address": "8 Finance Street, Mumbai",
            "buyer_tax_id": "27XYZDE1234F1Z7",
            "purchase_order_number": "PO-SYNTH-90821",
        }
        for field, value in expected.items():
            with self.subTest(field=field):
                self.assertEqual(result[field], value)
                self.assertEqual(result["source_page_references"][field], [4])
                self.assertNotIn(field, result["missing_fields"])

    def test_labeled_pipe_table_recovers_unambiguous_line_items_and_page_references(self) -> None:
        upload_id = self.stage_pdf(pages=[{
            "page_number": 2,
            "text": """Description | Quantity | Unit Price | Amount
--- | --- | --- | ---
Printer paper | 2 | 12.50 | 25.00
Pens | 5 | 1.20 | 6.00""",
        }])
        output = json.loads(self.provider.extract.return_value)
        output["line_items"] = []
        output["missing_fields"].append("line_items")
        output["source_page_references"] = {
            key: [2] for key, pages in output["source_page_references"].items()
            if not key.startswith("line_items[")
        }
        self.provider.extract.return_value = json.dumps(output)

        result = self.run_extraction(upload_id)["structured_result"]

        self.assertEqual(len(result["line_items"]), 2)
        self.assertEqual(result["line_items"][0]["description"], "Printer paper")
        self.assertEqual(result["line_items"][0]["quantity"], "2")
        self.assertEqual(result["line_items"][0]["unit_price"], "12.50")
        self.assertEqual(result["line_items"][0]["amount"], "25.00")
        self.assertEqual(result["line_items"][1]["description"], "Pens")
        for index in range(2):
            for field in ("description", "quantity", "unit_price", "amount"):
                self.assertEqual(result["source_page_references"][f"line_items[{index}].{field}"], [2])
        self.assertNotIn("line_items", result["missing_fields"])

    def test_labeled_recovery_preserves_non_null_model_values(self) -> None:
        upload_id = self.stage_pdf(pages=[{
            "page_number": 3,
            "text": "Invoice Date: 2026-03-04\nVendor Name: Text Vendor",
        }])
        output = json.loads(self.provider.extract.return_value)
        output["invoice_date"] = None
        output["vendor_name"] = "Model Vendor"
        output["missing_fields"].append("invoice_date")
        output["source_page_references"] = {
            key: [3] for key in output["source_page_references"]
        }
        self.provider.extract.return_value = json.dumps(output)

        result = self.run_extraction(upload_id)["structured_result"]

        self.assertEqual(result["invoice_date"], "2026-03-04")
        self.assertEqual(result["vendor_name"], "Model Vendor")
        self.assertEqual(result["source_page_references"]["invoice_date"], [3])
        self.assertEqual(result["source_page_references"]["vendor_name"], [3])

    def test_missing_and_ambiguous_labeled_values_remain_null(self) -> None:
        cases = (
            ("No invoice data on this page", "due_date", "due_date: none"),
            ("Subtotal: 100.00\nSubtotal: 110.00", "subtotal", "subtotal"),
            ("Invoice Date: 03/04/2026", "invoice_date", "invoice_date"),
            (
                "Description | Quantity | Unit Price | Amount\nWidget | 2 | unclear | 20.00",
                "line_items", "line_items",
            ),
        )
        for page_text, field, missing_marker in cases:
            with self.subTest(field=field, text=page_text):
                upload_id = self.stage_pdf(pages=[{"page_number": 1, "text": page_text}])
                output = json.loads(self.provider.extract.return_value)
                if field == "line_items":
                    output[field] = []
                    output["missing_fields"].append(field)
                    output["source_page_references"] = {
                        key: [1] for key in output["source_page_references"]
                        if not key.startswith("line_items[")
                    }
                else:
                    output[field] = None
                    output["missing_fields"].append(field)
                    output["source_page_references"] = {
                        key: [1] for key in output["source_page_references"]
                    }
                    output["source_page_references"].pop(field, None)
                self.provider.extract.reset_mock()
                self.provider.extract.return_value = json.dumps(output)

                result = self.run_extraction(upload_id)["structured_result"]

                if field == "line_items":
                    self.assertEqual(result[field], [])
                else:
                    self.assertIsNone(result[field])
                self.assertIn(missing_marker.split(":", 1)[0], result["missing_fields"])

    def test_line_item_recovery_does_not_overwrite_non_null_model_values(self) -> None:
        upload_id = self.stage_pdf(pages=[{
            "page_number": 5,
            "text": "Description | Quantity | Unit Price | Amount\nSource description | 2 | 4.00 | 8.00",
        }])
        output = json.loads(self.provider.extract.return_value)
        output["line_items"] = [{
            "description": "Model description", "quantity": None, "unit": None,
            "unit_price": None, "tax_rate": None, "amount": None,
        }]
        output["source_page_references"] = {
            key: [5] for key in output["source_page_references"]
            if not key.startswith("line_items[")
        }
        output["source_page_references"]["line_items[0].description"] = [5]
        self.provider.extract.return_value = json.dumps(output)

        result = self.run_extraction(upload_id)["structured_result"]

        self.assertEqual(result["line_items"][0]["description"], "Model description")
        self.assertEqual(result["line_items"][0]["quantity"], "2")
        self.assertEqual(result["line_items"][0]["unit_price"], "4.00")
        self.assertEqual(result["line_items"][0]["amount"], "8.00")
        self.assertEqual(result["source_page_references"]["line_items[0].description"], [5])
        self.assertEqual(result["source_page_references"]["line_items[0].quantity"], [5])


    def test_invoice_number_null_with_citation_fails_after_single_retry(self) -> None:
        upload_id = self.stage_pdf(pages=[{
            "page_number": 1,
            "text": "Invoice Number: 2026-03-04",
        }])
        output = json.loads(self.provider.extract.return_value)
        output["invoice_number"] = None
        output["missing_fields"].append("invoice_number")
        output["source_page_references"] = {
            key: [1] for key in output["source_page_references"]
        }
        self.provider.extract.return_value = json.dumps(output)

        with self.assertRaises(StructuredInvoiceExtractionFailure) as raised:
            self.run_extraction(upload_id)

        self.assertEqual(raised.exception.code, "invalid_model_output")
        self.assertEqual(self.provider.extract.call_count, 2)
        self.assertEqual(
            self.provider.extract.call_args_list[1].kwargs["validation_feedback"][0],
            "Re-read the cited source page. A page citation is not a substitute for the "
            "invoice_number value. If a clearly printed identifier follows a label such as "
            "Invoice Number, Invoice No., Invoice #, or Bill Number, copy its exact value into "
            "invoice_number and retain its page citation. Only if the identifier is genuinely "
            "absent or unreadable, return invoice_number as null, include invoice_number in "
            "missing_fields, and remove its citation from source_page_references. Do not infer "
            "or fabricate an invoice number or citation."
        )
        self.assertIsNone(self.repository.get_structured_extraction(upload_id)["structured_result"])

    def test_non_null_values_without_references_retry_and_require_exact_keys(self) -> None:
        upload_id = self.stage_pdf()
        output_without_references = json.loads(self.provider.extract.return_value)
        output_without_references["source_page_references"] = {}
        output_with_references = json.loads(self.provider.extract.return_value)
        self.provider.extract.side_effect = [
            json.dumps(output_without_references), json.dumps(output_with_references),
        ]

        result = self.run_extraction(upload_id)

        self.assertEqual(result["structured_extraction_status"], "completed")
        self.assertEqual(self.provider.extract.call_count, 2)
        feedback = self.provider.extract.call_args_list[1].kwargs["validation_feedback"][0]
        self.assertIn("For each populated value", feedback)
        self.assertIn("invoice_number", feedback)
        self.assertIn("line_items[0].description", feedback)
        self.assertIn("Re-read all supplied PDF pages", feedback)
        self.assertIn("Invoice Number", feedback)
        self.assertIn("Invoice No.", feedback)
        self.assertIn("Invoice #", feedback)
        self.assertIn("Bill Number", feedback)
        self.assertIn("keep invoice_number null", feedback)
        self.assertIn("omit its citation", feedback)
        self.assertIn("Do not infer or fabricate", feedback)
        self.assertEqual(self.provider.extract.call_count, 2)

    def test_empty_reference_object_with_populated_fields_fails_after_one_retry(self) -> None:
        upload_id = self.stage_pdf()
        output = json.loads(self.provider.extract.return_value)
        output["source_page_references"] = {}
        self.provider.extract.return_value = json.dumps(output)

        with self.assertRaises(StructuredInvoiceExtractionFailure) as raised:
            self.run_extraction(upload_id)

        self.assertEqual(raised.exception.code, "invalid_model_output")
        self.assertEqual(raised.exception.status_code, 502)
        self.assertEqual(self.provider.extract.call_count, 2)
        feedback = self.provider.extract.call_args_list[1].kwargs["validation_feedback"][0]
        self.assertIn("purchase_order_number", feedback)
        self.assertIn("line_items[0].description", feedback)
        stored = self.repository.get_structured_extraction(upload_id)
        self.assertEqual(stored["structured_extraction_status"], "failed")
        self.assertIsNone(stored["structured_result"])

    def test_purchase_order_field_requires_its_own_page_reference(self) -> None:
        upload_id = self.stage_pdf(pages=[{
            "page_number": 1,
            "text": "Purchase Order Number (P.O.): PO-TEST-90821",
        }])
        output = json.loads(self.provider.extract.return_value)
        output["purchase_order_number"] = "PO-TEST-90821"
        output["source_page_references"] = {
            key: [1] for key in output["source_page_references"]
        }
        output["source_page_references"].pop("purchase_order_number")
        self.provider.extract.return_value = json.dumps(output)

        with self.assertRaises(StructuredInvoiceExtractionFailure) as raised:
            self.run_extraction(upload_id)

        self.assertEqual(raised.exception.code, "invalid_model_output")
        self.assertEqual(self.provider.extract.call_count, 2)
        self.assertIn(
            "purchase_order_number",
            self.provider.extract.call_args_list[1].kwargs["validation_feedback"][0],
        )
        self.assertIsNone(self.repository.get_structured_extraction(upload_id)["structured_result"])

    def test_missing_line_item_reference_is_rejected_after_one_retry(self) -> None:
        upload_id = self.stage_pdf()
        output = json.loads(self.provider.extract.return_value)
        output["source_page_references"].pop("line_items[0].description")
        self.provider.extract.return_value = json.dumps(output)

        with self.assertRaises(StructuredInvoiceExtractionFailure) as raised:
            self.run_extraction(upload_id)

        self.assertEqual(raised.exception.code, "invalid_model_output")
        self.assertEqual(self.provider.extract.call_count, 2)
        feedback = self.provider.extract.call_args_list[1].kwargs["validation_feedback"][0]
        self.assertIn("line_items[0].description", feedback)

    def test_line_item_parent_key_is_rejected_and_retry_requires_field_specific_paths(self) -> None:
        upload_id = self.stage_pdf()
        output = json.loads(self.provider.extract.return_value)
        refs = {
            key: [1]
            for key in output["source_page_references"]
            if not key.startswith("line_items[")
        }
        # Reproduce the line-level parent key shape reported by the live diagnostic.
        refs["line_items[0]"] = [1, 1, 1]
        output["source_page_references"] = refs
        self.provider.extract.return_value = json.dumps(output)

        with self.assertLogs("app.services.invoice_structured_extraction", level="WARNING") as logs:
            with self.assertRaises(StructuredInvoiceExtractionFailure) as raised:
                self.run_extraction(upload_id)

        self.assertEqual(raised.exception.code, "invalid_model_output")
        self.assertEqual(self.provider.extract.call_count, 2)
        feedback = self.provider.extract.call_args_list[1].kwargs["validation_feedback"][0]
        self.assertIn("line_items[0].description", feedback)
        self.assertIn("parent keys such as line_items[0]", feedback)
        self.assertIn("line_item_parent_key_missing_field", "\n".join(logs.output))
        self.assertNotIn("Invoice INV-SAMPLE-7", "\n".join(logs.output))
        self.assertEqual(
            self.repository.get_structured_extraction(upload_id)["structured_extraction_status"],
            "failed",
        )

    def test_empty_reference_page_list_is_not_treated_as_citation(self) -> None:
        upload_id = self.stage_pdf()
        output = json.loads(self.provider.extract.return_value)
        output["source_page_references"]["purchase_order_number"] = []
        self.provider.extract.return_value = json.dumps(output)

        with self.assertRaises(StructuredInvoiceExtractionFailure):
            self.run_extraction(upload_id)

        self.assertEqual(self.provider.extract.call_count, 2)
        self.assertIn(
            "purchase_order_number",
            self.provider.extract.call_args_list[1].kwargs["validation_feedback"][0],
        )

    def test_schema_invalid_output_gets_only_one_retry(self) -> None:
        upload_id = self.stage_pdf()
        FakeInvoiceSchema.invalid = True
        self.provider.extract.return_value = "{}"

        with self.assertRaises(StructuredInvoiceExtractionFailure):
            self.run_extraction(upload_id)

        self.assertEqual(self.provider.extract.call_count, 2)
        self.assertIn("supplied JSON schema exactly", self.provider.extract.call_args.kwargs["validation_feedback"][0])

    def test_validation_logs_safe_locations_and_types_without_model_values(self) -> None:
        upload_id = self.stage_pdf()
        FakeInvoiceSchema.validation_error = True

        with self.assertLogs("app.services.invoice_structured_extraction", level="WARNING") as logs:
            with self.assertRaises(StructuredInvoiceExtractionFailure):
                self.run_extraction(upload_id)

        output = "\n".join(logs.output)
        self.assertIn("FakeValidationError", output)
        self.assertIn("vendor_name", output)
        self.assertIn("string_type", output)
        self.assertNotIn("SENSITIVE VENDOR NAME", output)

    def test_provider_failures_are_persisted_as_safe_failure_codes(self) -> None:
        upload_id = self.stage_pdf()
        self.provider.extract.side_effect = OllamaProviderError(
            "ollama_timeout", "The local Ollama request timed out.",
        )

        with self.assertRaises(StructuredInvoiceExtractionFailure) as raised:
            self.run_extraction(upload_id)

        self.assertEqual(raised.exception.code, "ollama_timeout")
        self.assertEqual(raised.exception.status_code, 504)
        self.assertEqual(self.repository.get_structured_extraction(upload_id)["error_code"], "ollama_timeout")

    def test_missing_optional_values_are_preserved_as_null_and_source_text_is_unchanged(self) -> None:
        upload_id = self.stage_pdf()
        upload_metadata = self.repository.get_by_id(upload_id)
        stored_name = self.repository.get_storage_filename(upload_id)
        original_binary = (self.upload_dir / stored_name).read_bytes()
        before = self.repository.get_extraction(upload_id)

        result = self.run_extraction(upload_id)

        after = self.repository.get_extraction(upload_id)
        self.assertEqual(self.repository.get_by_id(upload_id)["sha256"], upload_metadata["sha256"])
        self.assertEqual((self.upload_dir / stored_name).read_bytes(), original_binary)
        self.assertEqual(result["structured_result"]["vendor_tax_id"], None)
        self.assertIn("vendor_tax_id", result["structured_result"]["missing_fields"])
        self.assertEqual(before["pages"], after["pages"])
        self.assertEqual(after["pages"][0]["text"], "Invoice INV-SAMPLE-7")
        self.assertEqual(after["pages"][1]["text"], "total EUR 120.00")

    def test_invalid_page_references_fail_closed(self) -> None:
        upload_id = self.stage_pdf(pages=[{"page_number": 1, "text": "SENSITIVE INVOICE BODY"}])
        output = json.loads(self.provider.extract.return_value)
        output["source_page_references"] = {"invoice_number": [2]}
        self.provider.extract.return_value = json.dumps(output)

        with self.assertLogs("app.services.invoice_structured_extraction", level="WARNING") as logs:
            with self.assertRaises(StructuredInvoiceExtractionFailure) as raised:
                self.run_extraction(upload_id)

        self.assertEqual(raised.exception.code, "invalid_model_output")
        output_log = "\n".join(logs.output)
        self.assertIn('"supplied_page_numbers":[1]', output_log)
        self.assertIn('"returned_page_numbers":[2]', output_log)
        self.assertIn('"reference_key_names":["invoice_number"]', output_log)
        self.assertIn('"item_types":["int"]', output_log)
        self.assertNotIn("SENSITIVE INVOICE BODY", output_log)

    def test_untrusted_reference_key_is_redacted_in_safe_diagnostics(self) -> None:
        upload_id = self.stage_pdf(pages=[{"page_number": 1, "text": "private invoice text"}])
        output = json.loads(self.provider.extract.return_value)
        output["source_page_references"] = {"Invoice Number": [1]}
        self.provider.extract.return_value = json.dumps(output)

        with self.assertLogs("app.services.invoice_structured_extraction", level="WARNING") as logs:
            with self.assertRaises(StructuredInvoiceExtractionFailure):
                self.run_extraction(upload_id)

        output_log = "\n".join(logs.output)
        self.assertIn('"reference_key_names":["<invalid_key>"]', output_log)
        self.assertIn('"contains_spaces"', output_log)
        self.assertIn('"resembles_known_field_name"', output_log)
        self.assertIn('"format_differs_from_exact_key"', output_log)
        self.assertNotIn("Invoice Number", output_log)
        self.assertNotIn("private invoice text", output_log)
        self.assertEqual(self.provider.extract.call_count, 2)
        self.assertIn(
            "Scalar keys must exactly match one of",
            self.provider.extract.call_args_list[1].kwargs["validation_feedback"][0],
        )

    def test_missing_upload_phase2_and_empty_text_are_handled_without_provider_calls(self) -> None:
        with self.assertRaises(StructuredInvoiceUploadNotFound):
            self.run_extraction("not-an-upload")
        not_ready = self.stage_pdf(phase2_status="failed")
        with self.assertRaises(StructuredInvoiceSourceNotReady):
            self.run_extraction(not_ready)
        scanned = self.stage_pdf(pages=[{"page_number": 1, "text": " \n\t"}])
        with self.assertRaises(StructuredInvoiceExtractionFailure) as empty:
            self.run_extraction(scanned)
        self.assertEqual(empty.exception.code, "empty_extracted_text")
        self.provider.extract.assert_not_called()

    def test_requires_ocr_phase2_is_not_sent_to_model(self) -> None:
        upload_id = self.stage_pdf(phase2_status="requires_ocr")
        with self.assertRaises(StructuredInvoiceSourceNotReady) as raised:
            self.run_extraction(upload_id)
        self.assertEqual(raised.exception.code, "phase2_requires_ocr")
        self.provider.extract.assert_not_called()

    def test_completed_duplicate_is_idempotent_and_survives_service_restart(self) -> None:
        upload_id = self.stage_pdf()
        first = self.run_extraction(upload_id)
        self.provider.extract.reset_mock()
        restarted = InvoiceStructuredExtractionService(self.repository, provider=self.provider)
        with patch.dict(sys.modules, {"app.schemas.invoice_structured_extraction": self.schema_module}):
            second = restarted.extract(upload_id)
            fetched = restarted.get_result(upload_id)

        self.provider.extract.assert_not_called()
        self.assertEqual(first["structured_result"], second["structured_result"])
        self.assertEqual(fetched["structured_extraction_status"], "completed")

    def test_incomplete_legacy_completed_result_is_not_returned_as_success_or_overwritten(self) -> None:
        upload_id = self.stage_pdf()
        first = self.run_extraction(upload_id)
        invalid_cached = dict(first["structured_result"])
        invalid_cached["source_page_references"] = {}
        from src.persistence.mongodb import get_database
        get_database(self.database).invoice_uploads.update_one(
            {"upload_id": upload_id}, {"$set": {"structured_extraction_json": json.dumps(invalid_cached)}})
        self.provider.extract.reset_mock()

        with self.assertRaises(StructuredInvoiceExtractionFailure) as raised:
            self.run_extraction(upload_id)

        self.assertEqual(raised.exception.code, "stored_result_invalid")
        self.assertEqual(raised.exception.status_code, 502)
        self.provider.extract.assert_not_called()
        persisted = self.repository.get_structured_extraction(upload_id)
        self.assertEqual(persisted["structured_extraction_status"], "completed")
        self.assertEqual(persisted["structured_result"]["source_page_references"], {})

        # The read endpoint also marks the cached response unusable without rewriting storage.
        with patch.dict(sys.modules, {"app.schemas.invoice_structured_extraction": self.schema_module}):
            response = self.service.get_result(upload_id)
        self.assertEqual(response["structured_extraction_status"], "failed")
        self.assertEqual(response["error_code"], "stored_result_invalid")
        self.assertIsNone(response["structured_result"])
        self.assertEqual(
            self.repository.get_structured_extraction(upload_id)["structured_extraction_status"],
            "completed",
        )

    def test_concurrent_extraction_is_rejected(self) -> None:
        upload_id = self.stage_pdf()
        from src.persistence.mongodb import get_database
        get_database(self.database).invoice_uploads.update_one(
            {"upload_id": upload_id}, {"$set": {"structured_extraction_status": "processing"}})
        with self.assertRaises(StructuredInvoiceAlreadyProcessing):
            self.run_extraction(upload_id)
        self.provider.extract.assert_not_called()

    def test_existing_investigation_evidence_and_phase2_text_survive_migration(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.database) as connection:
            connection.executescript("""
                CREATE TABLE investigations (investigation_id TEXT PRIMARY KEY, status TEXT);
                CREATE TABLE evidence (evidence_id TEXT PRIMARY KEY, finding TEXT);
                INSERT INTO investigations VALUES ('CASE-9', 'open');
                INSERT INTO evidence VALUES ('EV-9', 'existing');
            """)
        upload_id = self.stage_pdf()
        upload_metadata = self.repository.get_by_id(upload_id)
        stored_name = self.repository.get_storage_filename(upload_id)
        original_binary = (self.upload_dir / stored_name).read_bytes()
        before = self.repository.get_extraction(upload_id)

        self.run_extraction(upload_id)

        self.assertEqual(self.repository.get_extraction(upload_id)["pages"], before["pages"])
        self.assertEqual(self.repository.get_by_id(upload_id)["sha256"], upload_metadata["sha256"])
        self.assertEqual((self.upload_dir / stored_name).read_bytes(), original_binary)
        with sqlite3.connect(self.database) as connection:
            self.assertEqual(connection.execute("SELECT * FROM investigations").fetchall(), [("CASE-9", "open")])
            self.assertEqual(connection.execute("SELECT * FROM evidence").fetchall(), [("EV-9", "existing")])


HAS_PYDANTIC = importlib.util.find_spec("pydantic") is not None


@unittest.skipUnless(HAS_PYDANTIC, "Pydantic is unavailable")
class InvoiceStructuredSchemaTests(unittest.TestCase):
    def test_schema_documents_exact_source_reference_key_format(self) -> None:
        from app.schemas.invoice_structured_extraction import StructuredInvoiceData

        schema = (
            StructuredInvoiceData.model_json_schema()
            if hasattr(StructuredInvoiceData, "model_json_schema")
            else StructuredInvoiceData.schema()
        )
        description = schema["properties"]["source_page_references"]["description"]
        self.assertIn("line_items[0].description", description)
        self.assertIn("line_items[0] is invalid", description)
        for allowed_name in (
            "invoice_number", "invoice_date", "due_date", "currency", "subtotal",
            "tax_amount", "total_amount", "payment_terms", "vendor_name", "vendor_address",
            "vendor_tax_id", "vendor_email", "vendor_phone", "buyer_name", "buyer_address",
            "buyer_tax_id", "purchase_order_number", "description", "quantity", "unit",
            "unit_price", "tax_rate", "amount",
        ):
            self.assertIn(allowed_name, description)
        self.assertIn("line_items[INDEX].FIELD", description)

    def test_invoice_number_schema_description_explains_labels_and_null_behavior(self) -> None:
        from app.schemas.invoice_structured_extraction import StructuredInvoiceData

        schema = (
            StructuredInvoiceData.model_json_schema()
            if hasattr(StructuredInvoiceData, "model_json_schema")
            else StructuredInvoiceData.schema()
        )
        description = schema["properties"]["invoice_number"]["description"]
        for label in ("Invoice Number", "Invoice No.", "Invoice #", "Bill Number"):
            self.assertIn(label, description)
        self.assertIn("return null", description)
        self.assertIn("cite its 1-based source page", description)
        self.assertIn("omit", description)
        self.assertIn("Never infer or fabricate", description)

    def test_missing_fields_are_null_and_arithmetic_disagreements_become_warnings(self) -> None:
        from app.schemas.invoice_structured_extraction import StructuredInvoiceData

        value = StructuredInvoiceData.model_validate({
            "subtotal": "100.00",
            "tax_amount": "5.00",
            "total_amount": "110.00",
            "line_items": [{"quantity": "2", "unit_price": "60", "amount": "100"}],
        })
        self.assertIsNone(value.invoice_number)
        self.assertIn("invoice_number", value.missing_fields)
        self.assertTrue(any("Line item 1" in warning for warning in value.warnings))
        self.assertTrue(any("Total differs" in warning for warning in value.warnings))

    def test_negative_financial_values_are_rejected(self) -> None:
        from pydantic import ValidationError
        from app.schemas.invoice_structured_extraction import StructuredInvoiceData

        with self.assertRaises(ValidationError):
            StructuredInvoiceData.model_validate({"total_amount": "-1.00"})

    def test_source_page_references_require_positive_json_integers(self) -> None:
        from pydantic import ValidationError
        from app.schemas.invoice_structured_extraction import StructuredInvoiceData

        valid = StructuredInvoiceData.model_validate({
            "source_page_references": {"invoice_number": [1]},
        })
        self.assertEqual(valid.source_page_references["invoice_number"], [1])
        for page_reference in (0, -1, True, "1", 1.0):
            with self.subTest(page_reference_type=type(page_reference).__name__, value=page_reference):
                with self.assertRaises(ValidationError):
                    StructuredInvoiceData.model_validate({
                        "source_page_references": {"invoice_number": [page_reference]},
                    })


HAS_API_TEST_DEPENDENCIES = all(
    importlib.util.find_spec(name) is not None
    for name in ("fastapi", "multipart", "httpx", "pydantic", "dotenv", "langgraph")
)


@unittest.skipUnless(HAS_API_TEST_DEPENDENCIES, "FastAPI structured extraction test dependencies are unavailable")
class InvoiceStructuredExtractionApiTests(unittest.TestCase):
    def test_structured_extract_and_get_routes_return_persisted_data(self) -> None:
        use_mongo_test_database()
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.api.routes import invoices

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            repository = InvoiceUploadRepository(root / "data" / "investigations.sqlite3")
            uploads = InvoiceUploadService(
                repository,
                data_dir=root / "data",
                upload_dir=root / "data" / "invoice_uploads",
            )
            with patch("app.services.invoice_uploads._validate_pdf"):
                upload, _ = uploads.store(
                    "invoice.pdf", "application/pdf", BytesIO(b"%PDF-1.7\nsource\n%%EOF"),
                )
            repository.begin_extraction(upload["upload_id"], "2026-04-01T00:00:00+00:00")
            repository.finish_extraction(
                upload["upload_id"],
                status="completed",
                pages=[{"page_number": 1, "text": "Invoice INV-API-1; total USD 50.00"}],
                updated_at="2026-04-01T00:00:01+00:00",
            )
            provider = Mock()
            provider.model = "qwen-local"
            provider.extract.return_value = json.dumps({
                "invoice_number": "INV-API-1", "currency": "USD", "total_amount": "50.00",
                "source_page_references": {
                    "invoice_number": [1], "currency": [1], "total_amount": [1],
                },
            })
            extraction = InvoiceStructuredExtractionService(repository, provider=provider)
            app = FastAPI()
            app.include_router(invoices.router, prefix="/api")
            with patch.object(invoices, "_structured_extraction_service", return_value=extraction):
                with TestClient(app) as client:
                    response = client.post(f"/api/invoices/uploads/{upload['upload_id']}/structured-extract")
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.json()["structured_extraction_status"], "completed")
                    self.assertEqual(response.json()["structured_result"]["invoice_number"], "INV-API-1")
                    fetched = client.get(
                        f"/api/invoices/uploads/{upload['upload_id']}/structured-extraction",
                    )
                    self.assertEqual(fetched.status_code, 200)
                    self.assertEqual(fetched.json()["structured_result"]["currency"], "USD")


if __name__ == "__main__":
    unittest.main()
