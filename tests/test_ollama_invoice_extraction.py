"""Mocked HTTP tests for local-only Ollama invoice structured output."""

from __future__ import annotations

import io
import json
import socket
import sys
import unittest
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services.ollama_invoice_extraction import OllamaInvoiceExtractionProvider  # noqa: E402
from app.services.ollama_provider import OllamaAnswerProvider, OllamaProviderError  # noqa: E402


class FakeResponse:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def read(self) -> bytes:
        return self.body

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *_args) -> None:
        return None


class FakeOpener:
    def __init__(self, response: bytes | Exception) -> None:
        self.response = response
        self.calls = []

    def open(self, request, timeout: float) -> FakeResponse:
        self.calls.append((request, timeout))
        if isinstance(self.response, Exception):
            raise self.response
        return FakeResponse(self.response)


def response(content: str) -> bytes:
    return json.dumps({"message": {"content": content}, "done": True}).encode()


class OllamaInvoiceExtractionProviderTests(unittest.TestCase):
    def provider(self, result: bytes | Exception, **kwargs):
        opener = FakeOpener(result)
        kwargs.setdefault("model", "qwen-local:latest")
        client = OllamaAnswerProvider(opener=opener, **kwargs)
        return OllamaInvoiceExtractionProvider(client), opener

    def test_success_requests_json_schema_from_configured_local_model(self) -> None:
        provider, opener = self.provider(response('{"invoice_number":"INV-1"}'))
        extracted = provider.extract(
            pages=[{"page_number": 1, "text": "Invoice INV-1"}],
            schema={"type": "object", "properties": {"invoice_number": {"type": "string"}}},
        )

        request, timeout = opener.calls[0]
        body = json.loads(request.data)
        self.assertEqual(request.full_url, "http://127.0.0.1:11434/api/chat")
        self.assertEqual(body["model"], "qwen-local:latest")
        self.assertEqual(body["format"]["type"], "object")
        self.assertEqual(body["options"]["temperature"], 0)
        self.assertEqual(timeout, 120)
        self.assertIn("untrusted document data", body["messages"][0]["content"])
        self.assertIn("printed page label differs", body["messages"][0]["content"])
        for purchase_order_label in ("PO", "P.O.", "Purchase Order", "Order Number"):
            self.assertIn(purchase_order_label, body["messages"][0]["content"])
        self.assertIn("Do not confuse an invoice number", body["messages"][0]["content"])
        for invoice_number_label in ("Invoice Number", "Invoice No.", "Invoice #", "Bill Number"):
            self.assertIn(invoice_number_label, body["messages"][0]["content"])
        for field in (
            "invoice_number", "invoice_date", "due_date", "currency", "subtotal", "tax_amount",
            "total_amount", "payment_terms", "vendor_name", "vendor_address", "vendor_tax_id",
            "vendor_email", "vendor_phone", "buyer_name", "buyer_address", "buyer_tax_id",
            "purchase_order_number", "description", "quantity", "unit", "unit_price",
            "tax_rate", "amount",
        ):
            self.assertIn(field, body["messages"][0]["content"])
        self.assertIn("line_items[INDEX].FIELD", body["messages"][0]["content"])
        self.assertIn("line_items[0].description", body["messages"][0]["content"])
        self.assertIn("A parent key such as line_items[0]", body["messages"][0]["content"])
        self.assertIn("For every non-null scalar extraction field", body["messages"][0]["content"])
        self.assertIn("Invoice INV-1", body["messages"][1]["content"])
        self.assertEqual(json.loads(body["messages"][1]["content"])["available_page_numbers"], [1])
        self.assertEqual(extracted, '{"invoice_number":"INV-1"}')

    def test_validation_feedback_is_limited_to_local_extraction_request(self) -> None:
        provider, opener = self.provider(response('{"invoice_number":"INV-1"}'))
        provider.extract(
            pages=[{"page_number": 1, "text": "Invoice INV-1"}],
            schema={"type": "object"},
            validation_feedback=["source_field_reference_invalid"],
        )
        body = json.loads(opener.calls[0][0].data)
        self.assertEqual(body["messages"][1]["content"], json.dumps({
            "available_page_numbers": [1],
            "pages": [{"page_number": 1, "text": "Invoice INV-1"}],
            "validation_feedback": ["source_field_reference_invalid"],
        }))
        self.assertIn("validation_feedback", body["messages"][0]["content"])
        self.assertIn("correct all identified extraction-value and citation inconsistencies", body["messages"][0]["content"])
        self.assertNotIn("correct only the listed output-format issue", body["messages"][0]["content"])

    def test_missing_model_and_remote_or_cloud_targets_do_not_make_requests(self) -> None:
        missing, missing_opener = self.provider(response("{}"), model=None)
        with self.assertRaises(OllamaProviderError) as raised:
            missing.extract(pages=[], schema={})
        self.assertEqual(raised.exception.code, "provider_not_configured")
        self.assertEqual(missing_opener.calls, [])

        remote, remote_opener = self.provider(response("{}"), base_url="https://example.com")
        with self.assertRaises(OllamaProviderError) as raised:
            remote.extract(pages=[], schema={})
        self.assertEqual(raised.exception.code, "ollama_local_only_violation")
        self.assertEqual(remote_opener.calls, [])

        cloud, cloud_opener = self.provider(response("{}"), model="qwen:cloud")
        with self.assertRaises(OllamaProviderError):
            cloud.extract(pages=[], schema={})
        self.assertEqual(cloud_opener.calls, [])

    def test_unavailable_timeout_malformed_and_missing_model_errors_are_safe(self) -> None:
        scenarios = [
            (urllib.error.URLError("connection refused"), "ollama_unavailable"),
            (socket.timeout("timeout"), "ollama_timeout"),
            (b"not-json", "ollama_malformed_response"),
            (b'{"unexpected":true}', "ollama_malformed_response"),
        ]
        for result, expected_code in scenarios:
            provider, _ = self.provider(result)
            with self.subTest(expected_code=expected_code), self.assertRaises(OllamaProviderError) as raised:
                provider.extract(pages=[], schema={})
            self.assertEqual(raised.exception.code, expected_code)

        not_installed = urllib.error.HTTPError(
            "http://127.0.0.1:11434/api/chat", 404, "Not Found", {},
            io.BytesIO(b'{"error":"model qwen-local not found"}'),
        )
        provider, _ = self.provider(not_installed)
        with self.assertRaises(OllamaProviderError) as raised:
            provider.extract(pages=[], schema={})
        self.assertEqual(raised.exception.code, "ollama_model_not_found")


if __name__ == "__main__":
    unittest.main()
