"""Isolated tests for private invoice upload staging."""

from __future__ import annotations

import hashlib
import importlib.util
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
from app.services.invoice_uploads import (  # noqa: E402
    InvoiceUploadError,
    InvoiceUploadService,
    InvoiceUploadStorageError,
    InvoiceUploadTooLarge,
)
from tests.mongo_test_support import use_mongo_test_database


PDF_CONTENT = b"%PDF-1.7\nsynthetic test content\n%%EOF\n"
PNG_CONTENT = b"\x89PNG\r\n\x1a\nsynthetic test content"
JPEG_CONTENT = b"\xff\xd8\xffsynthetic test content"


class InvoiceUploadServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        use_mongo_test_database()
        self.temp = tempfile.TemporaryDirectory()
        self.data_dir = Path(self.temp.name) / "data"
        self.upload_dir = self.data_dir / "invoice_uploads"
        self.database = self.data_dir / "investigations.sqlite3"
        self.repository = InvoiceUploadRepository(self.database)
        self.service = InvoiceUploadService(
            self.repository,
            data_dir=self.data_dir,
            upload_dir=self.upload_dir,
            max_upload_bytes=1024,
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def store_valid(self, name: str, mime: str, content: bytes):
        with patch("app.services.invoice_uploads._validate_pdf") as pdf_validator, patch(
            "app.services.invoice_uploads._validate_image"
        ) as image_validator:
            record = self.service.store(name, mime, BytesIO(content))
            return record, pdf_validator, image_validator

    def test_valid_pdf_is_staged_with_generated_name_checksum_and_metadata(self) -> None:
        (record, created), pdf_validator, _ = self.store_valid(
            "../../invoice.pdf", "application/pdf", PDF_CONTENT,
        )

        self.assertTrue(created)
        self.assertEqual(record["original_filename"], "invoice.pdf")
        self.assertNotIn("generated_filename", record)
        self.assertEqual(record["file_type"], "application/pdf")
        self.assertEqual(record["file_size"], len(PDF_CONTENT))
        self.assertEqual(record["sha256"], hashlib.sha256(PDF_CONTENT).hexdigest())
        self.assertEqual(record["processing_status"], "staged")
        self.assertEqual(record["extraction_status"], "not_started")
        pdf_validator.assert_called_once_with(PDF_CONTENT)
        stored_name = self.repository.get_storage_filename(record["upload_id"])
        self.assertTrue(stored_name.endswith(".pdf"))
        self.assertNotEqual(stored_name, "invoice.pdf")
        self.assertEqual((self.upload_dir / stored_name).read_bytes(), PDF_CONTENT)
        if sys.platform != "win32":
            self.assertEqual(self.upload_dir.stat().st_mode & 0o777, 0o700)
            self.assertEqual((self.upload_dir / stored_name).stat().st_mode & 0o777, 0o600)

    def test_jpg_and_png_signatures_are_accepted(self) -> None:
        for name, mime, content, extension in (
            ("photo.jpg", "image/jpeg", JPEG_CONTENT, ".jpg"),
            ("scan.png", "image/png", PNG_CONTENT, ".png"),
        ):
            (record, created), _, validator = self.store_valid(name, mime, content)
            self.assertTrue(created)
            self.assertEqual(record["file_type"], mime)
            self.assertTrue(self.repository.get_storage_filename(record["upload_id"]).endswith(extension))
            validator.assert_called()

    def test_invalid_extension_signature_and_declared_mime_are_rejected(self) -> None:
        with self.assertRaises(InvoiceUploadError):
            self.service.store("invoice.txt", "text/plain", BytesIO(PDF_CONTENT))
        with self.assertRaises(InvoiceUploadError):
            self.service.store("invoice.pdf", "application/pdf", BytesIO(b"not a PDF"))
        with self.assertRaises(InvoiceUploadError):
            self.service.store("invoice.pdf", "image/png", BytesIO(PDF_CONTENT))
        self.assertFalse(self.upload_dir.exists())

    def test_empty_and_oversized_files_are_rejected(self) -> None:
        with self.assertRaisesRegex(InvoiceUploadError, "Empty"):
            self.service.store("invoice.pdf", "application/pdf", BytesIO(b""))
        with self.assertRaises(InvoiceUploadTooLarge):
            self.service.store("invoice.pdf", "application/pdf", BytesIO(PDF_CONTENT + b"x" * 2048))
        self.assertFalse(self.upload_dir.exists())

    def test_corrupted_document_validator_failure_leaves_no_file_or_metadata(self) -> None:
        with patch("app.services.invoice_uploads._validate_pdf", side_effect=InvoiceUploadError("corrupt")):
            with self.assertRaisesRegex(InvoiceUploadError, "corrupt"):
                self.service.store("broken.pdf", "application/pdf", BytesIO(PDF_CONTENT))
        self.assertIsNone(self.repository.get_by_checksum(hashlib.sha256(PDF_CONTENT).hexdigest()))
        self.assertFalse(self.upload_dir.exists())

    def test_duplicate_upload_returns_existing_record_without_duplicate_file(self) -> None:
        (first, first_created), _, _ = self.store_valid("first.pdf", "application/pdf", PDF_CONTENT)
        (second, second_created), _, _ = self.store_valid("renamed.pdf", "application/pdf", PDF_CONTENT)

        self.assertTrue(first_created)
        self.assertFalse(second_created)
        self.assertEqual(first["upload_id"], second["upload_id"])
        self.assertEqual(second["original_filename"], "first.pdf")
        self.assertEqual(len(list(self.upload_dir.iterdir())), 1)

    def test_metadata_persists_and_existing_investigation_records_are_untouched(self) -> None:
        self.data_dir.mkdir(parents=True)
        with sqlite3.connect(self.database) as connection:
            connection.executescript("""
                CREATE TABLE investigations (investigation_id TEXT PRIMARY KEY, vendor_id TEXT);
                CREATE TABLE evidence (evidence_id TEXT PRIMARY KEY, investigation_id TEXT);
                INSERT INTO investigations VALUES ('CASE-1', 'V-1');
                INSERT INTO evidence VALUES ('E-1', 'CASE-1');
            """)
        (record, _), _, _ = self.store_valid("invoice.pdf", "application/pdf", PDF_CONTENT)

        persisted = self.repository.get_by_id(record["upload_id"])
        self.assertEqual(persisted["sha256"], record["sha256"])
        with sqlite3.connect(self.database) as connection:
            self.assertEqual(connection.execute("SELECT * FROM investigations").fetchall(), [("CASE-1", "V-1")])
            self.assertEqual(connection.execute("SELECT * FROM evidence").fetchall(), [("E-1", "CASE-1")])
        from src.persistence.mongodb import get_database
        self.assertEqual(get_database(self.database).invoice_uploads.count_documents({}), 1)

    def test_upload_directory_must_be_under_data_directory(self) -> None:
        with self.assertRaises(ValueError):
            InvoiceUploadService(
                self.repository,
                data_dir=self.data_dir,
                upload_dir=Path(self.temp.name) / "outside",
            )


HAS_API_TEST_DEPENDENCIES = all(
    importlib.util.find_spec(name) is not None
    for name in ("fastapi", "multipart", "httpx", "pydantic", "dotenv")
)
HAS_PYPDF = importlib.util.find_spec("pypdf") is not None
HAS_PIL = importlib.util.find_spec("PIL") is not None


@unittest.skipUnless(HAS_PYPDF, "pypdf is unavailable")
class PdfParserValidationTests(unittest.TestCase):
    def test_valid_pdf_is_accepted_and_corrupt_pdf_is_rejected(self) -> None:
        use_mongo_test_database()
        from pypdf import PdfWriter

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            output = BytesIO()
            writer = PdfWriter()
            writer.add_blank_page(width=72, height=72)
            writer.write(output)
            service = InvoiceUploadService(
                InvoiceUploadRepository(root / "data" / "investigations.sqlite3"),
                data_dir=root / "data",
                upload_dir=root / "data" / "invoice_uploads",
            )
            record, created = service.store("valid.pdf", "application/pdf", BytesIO(output.getvalue()))
            self.assertTrue(created)
            self.assertEqual(record["file_type"], "application/pdf")
            with self.assertRaises(InvoiceUploadError):
                service.store("broken.pdf", "application/pdf", BytesIO(b"%PDF-1.7\n%%EOF"))


@unittest.skipUnless(HAS_PIL, "Pillow is unavailable")
class ImageParserValidationTests(unittest.TestCase):
    def test_valid_jpg_png_are_accepted_and_corrupt_image_is_rejected(self) -> None:
        use_mongo_test_database()
        from PIL import Image

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            service = InvoiceUploadService(
                InvoiceUploadRepository(root / "data" / "investigations.sqlite3"),
                data_dir=root / "data",
                upload_dir=root / "data" / "invoice_uploads",
            )
            for image_format, extension, mime in (
                ("JPEG", ".jpg", "image/jpeg"),
                ("PNG", ".png", "image/png"),
            ):
                output = BytesIO()
                Image.new("RGB", (2, 2), color="white").save(output, format=image_format)
                record, created = service.store(f"valid{extension}", mime, BytesIO(output.getvalue()))
                self.assertTrue(created)
                self.assertEqual(record["file_type"], mime)
            with self.assertRaises(InvoiceUploadError):
                service.store("broken.png", "image/png", BytesIO(PNG_CONTENT))


@unittest.skipUnless(HAS_API_TEST_DEPENDENCIES, "FastAPI upload test dependencies are unavailable")
class InvoiceUploadEndpointTests(unittest.TestCase):
    def test_upload_and_extraction_endpoints_return_structured_responses(self) -> None:
        use_mongo_test_database()
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from app.api.routes import invoices
        from app.services.invoice_pdf_extraction import InvoicePdfExtractionService

        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        service = InvoiceUploadService(
            InvoiceUploadRepository(root / "data" / "investigations.sqlite3"),
            data_dir=root / "data",
            upload_dir=root / "data" / "invoice_uploads",
        )
        extraction_service = InvoicePdfExtractionService(
            service.repository,
            upload_dir=root / "data" / "invoice_uploads",
        )
        app = FastAPI()
        app.include_router(invoices.router, prefix="/api")
        fake_pypdf = types.ModuleType("pypdf")

        class Page:
            def extract_text(self) -> str:
                return "Invoice text"

        class Reader:
            is_encrypted = False
            pages = [Page()]

            def __init__(self, _path: str, strict: bool = True) -> None:
                pass

        fake_pypdf.PdfReader = Reader
        with patch.object(invoices, "_upload_service", return_value=service), patch(
            "app.services.invoice_uploads._validate_pdf"
        ), patch.object(invoices, "_pdf_extraction_service", return_value=extraction_service), patch.dict(
            sys.modules, {"pypdf": fake_pypdf},
        ):
            with TestClient(app) as client:
                response = client.post(
                    "/api/invoices/uploads",
                    files={"file": ("sample.pdf", PDF_CONTENT, "application/pdf")},
                )
                self.assertEqual(response.status_code, 201)
                uploaded = response.json()
                self.assertTrue(uploaded["created"])
                self.assertEqual(uploaded["processing_status"], "staged")
                self.assertNotIn("generated_filename", uploaded)
                metadata = client.get(f"/api/invoices/uploads/{uploaded['upload_id']}")
                self.assertEqual(metadata.status_code, 200)
                self.assertEqual(metadata.json()["sha256"], uploaded["sha256"])
                extraction = client.post(f"/api/invoices/uploads/{uploaded['upload_id']}/extract")
                self.assertEqual(extraction.status_code, 200)
                self.assertEqual(extraction.json()["extraction_status"], "completed")
                result = client.get(f"/api/invoices/uploads/{uploaded['upload_id']}/extraction")
                self.assertEqual(result.status_code, 200)
                self.assertEqual(result.json()["pages"][0]["text"], "Invoice text")
                missing = client.get("/api/invoices/uploads/unknown")
                self.assertEqual(missing.status_code, 404)


if __name__ == "__main__":
    unittest.main()
