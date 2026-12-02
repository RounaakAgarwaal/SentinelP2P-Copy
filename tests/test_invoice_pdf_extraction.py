"""Tests for PDF embedded-text extraction using isolated upload storage."""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import types
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.repositories.invoice_uploads import InvoiceUploadRepository  # noqa: E402
from app.services.invoice_pdf_extraction import (  # noqa: E402
    InvoiceExtractionAlreadyProcessing,
    InvoicePdfExtractionService,
    InvoiceUploadNotFound,
)
from app.services.invoice_uploads import InvoiceUploadService  # noqa: E402


class FakePage:
    def __init__(self, text: str) -> None:
        self.text = text

    def extract_text(self) -> str:
        return self.text


class FakePdfReader:
    def __init__(self, path: str, strict: bool = True) -> None:
        content = Path(path).read_bytes()
        if b"CORRUPT" in content:
            raise ValueError("private parser diagnostic must not be returned")
        self.is_encrypted = b"ENCRYPTED" in content
        self.pages = [
            FakePage(line.removeprefix("PAGE:"))
            for line in content.decode("latin1").splitlines()
            if line.startswith("PAGE:")
        ]


class InvoicePdfExtractionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.data_dir = self.root / "data"
        self.upload_dir = self.data_dir / "invoice_uploads"
        self.database = self.data_dir / "investigations.sqlite3"
        self.repository = InvoiceUploadRepository(self.database)
        self.uploads = InvoiceUploadService(
            self.repository,
            data_dir=self.data_dir,
            upload_dir=self.upload_dir,
            max_upload_bytes=1024 * 1024,
        )
        self.extractor = InvoicePdfExtractionService(self.repository, upload_dir=self.upload_dir)
        self.pdf_module = types.ModuleType("pypdf")
        self.pdf_module.PdfReader = FakePdfReader

    def tearDown(self) -> None:
        self.temp.cleanup()

    def stage_pdf(self, content: bytes) -> str:
        with patch("app.services.invoice_uploads._validate_pdf"):
            record, _created = self.uploads.store("staged.pdf", "application/pdf", BytesIO(content))
        return record["upload_id"]

    def test_multi_page_embedded_text_is_extracted_and_persisted(self) -> None:
        upload_id = self.stage_pdf(b"%PDF-1.7\nPAGE:Invoice number: INV-42\nPAGE:Total: 125.00\n%%EOF")

        with patch.dict(sys.modules, {"pypdf": self.pdf_module}):
            result = self.extractor.extract(upload_id)

        self.assertEqual(result["extraction_status"], "completed")
        self.assertEqual(result["page_count"], 2)
        self.assertFalse(result["requires_ocr"])
        self.assertEqual(
            result["pages"],
            [
                {"page_number": 1, "text": "Invoice number: INV-42"},
                {"page_number": 2, "text": "Total: 125.00"},
            ],
        )
        persisted = self.extractor.get_result(upload_id)
        self.assertEqual(persisted["extraction_status"], "completed")
        self.assertEqual(persisted["pages"], result["pages"])
        self.assertEqual(self.repository.get_by_id(upload_id)["extraction_status"], "completed")

    def test_scanned_or_empty_text_pdf_requires_ocr_without_claiming_ocr_ran(self) -> None:
        upload_id = self.stage_pdf(b"%PDF-1.7\nPAGE:\nPAGE:   \n%%EOF")

        with patch.dict(sys.modules, {"pypdf": self.pdf_module}):
            result = self.extractor.extract(upload_id)

        self.assertEqual(result["extraction_status"], "requires_ocr")
        self.assertTrue(result["requires_ocr"])
        self.assertEqual(result["page_count"], 2)
        self.assertEqual([page["page_number"] for page in result["pages"]], [1, 2])
        self.assertTrue(all(page["text"] == "" or page["text"].isspace() for page in result["pages"]))
        self.assertIn("no OCR was performed", result["message"])

    def test_invalid_pdf_and_extraction_error_are_failed_without_parser_details(self) -> None:
        upload_id = self.stage_pdf(b"%PDF-1.7\nCORRUPT\n%%EOF")

        with patch.dict(sys.modules, {"pypdf": self.pdf_module}):
            result = self.extractor.extract(upload_id)

        self.assertEqual(result["extraction_status"], "failed")
        self.assertEqual(result["error_code"], "pdf_extraction_error")
        self.assertNotIn("private parser diagnostic", str(result))
        self.assertEqual(result["pages"], [])

    def test_missing_upload_returns_not_found(self) -> None:
        with self.assertRaises(InvoiceUploadNotFound):
            self.extractor.extract("missing-upload")
        self.assertIsNone(self.extractor.get_result("missing-upload"))

    def test_missing_staged_file_transitions_to_failed(self) -> None:
        upload_id = self.stage_pdf(b"%PDF-1.7\nPAGE:text\n%%EOF")
        filename = self.repository.get_storage_filename(upload_id)
        (self.upload_dir / filename).unlink()

        result = self.extractor.extract(upload_id)

        self.assertEqual(result["extraction_status"], "failed")
        self.assertEqual(result["error_code"], "staged_file_missing")
        self.assertEqual(result["pages"], [])

    def test_initial_processing_and_terminal_status_transitions(self) -> None:
        upload_id = self.stage_pdf(b"%PDF-1.7\nPAGE:text\n%%EOF")
        self.assertEqual(self.extractor.get_result(upload_id)["extraction_status"], "not_started")
        self.assertEqual(self.repository.begin_extraction(upload_id, "2026-01-01T00:00:00Z")["extraction_status"], "processing")
        with self.assertRaises(InvoiceExtractionAlreadyProcessing):
            self.extractor.extract(upload_id)
        with sqlite3.connect(self.database) as connection:
            self.assertEqual(
                connection.execute(
                    "SELECT extraction_status FROM invoice_uploads WHERE upload_id = ?", (upload_id,),
                ).fetchone()[0],
                "processing",
            )

    def test_existing_investigation_and_evidence_rows_survive_extraction_migration(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self.database) as connection:
            connection.executescript("""
                CREATE TABLE investigations (investigation_id TEXT PRIMARY KEY, status TEXT);
                CREATE TABLE evidence (evidence_id TEXT PRIMARY KEY, finding TEXT);
                INSERT INTO investigations VALUES ('CASE-1', 'open');
                INSERT INTO evidence VALUES ('EV-1', 'existing evidence');
            """)
        upload_id = self.stage_pdf(b"%PDF-1.7\nPAGE:invoice text\n%%EOF")

        with patch.dict(sys.modules, {"pypdf": self.pdf_module}):
            self.extractor.extract(upload_id)

        with sqlite3.connect(self.database) as connection:
            self.assertEqual(connection.execute("SELECT * FROM investigations").fetchall(), [("CASE-1", "open")])
            self.assertEqual(connection.execute("SELECT * FROM evidence").fetchall(), [("EV-1", "existing evidence")])
            columns = {row[1] for row in connection.execute("PRAGMA table_info(invoice_uploads)")}
            self.assertIn("extraction_updated_at", columns)
            self.assertIn("extraction_error", columns)


if __name__ == "__main__":
    unittest.main()
