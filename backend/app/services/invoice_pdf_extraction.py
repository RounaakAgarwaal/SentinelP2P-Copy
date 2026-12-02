"""Embedded-text extraction for privately staged PDF invoices."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.repositories.invoice_uploads import InvoiceUploadRepository, UploadAlreadyProcessing


MAX_EXTRACTED_PDF_PAGES = 250


class InvoiceUploadNotFound(LookupError):
    pass


class InvoiceExtractionAlreadyProcessing(RuntimeError):
    pass


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _has_meaningful_text(text: str) -> bool:
    return any(char.isprintable() and not char.isspace() for char in text)


class InvoicePdfExtractionService:
    """Extract text only from a staged upload found by its opaque upload ID."""

    def __init__(
        self,
        repository: InvoiceUploadRepository,
        *,
        upload_dir: str | Path,
    ) -> None:
        self.repository = repository
        self.upload_dir = Path(upload_dir).resolve()

    def _stored_path(self, upload_id: str) -> Path | None:
        generated_filename = self.repository.get_storage_filename(upload_id)
        if not generated_filename or Path(generated_filename).name != generated_filename:
            return None
        candidate = (self.upload_dir / generated_filename).resolve()
        if candidate.parent != self.upload_dir or not candidate.is_file():
            return None
        return candidate

    def _finish_failure(self, upload_id: str, error_code: str) -> dict[str, Any]:
        result = self.repository.finish_extraction(
            upload_id,
            status="failed",
            pages=[],
            updated_at=_timestamp(),
            error_code=error_code,
        )
        if result is None:
            raise InvoiceUploadNotFound(upload_id)
        result["page_count"] = 0
        result["requires_ocr"] = False
        result["message"] = "PDF text extraction failed. The staged upload was not changed."
        return result

    def extract(self, upload_id: str) -> dict[str, Any]:
        try:
            upload = self.repository.begin_extraction(upload_id, _timestamp())
        except UploadAlreadyProcessing as error:
            raise InvoiceExtractionAlreadyProcessing(upload_id) from error
        if upload is None:
            raise InvoiceUploadNotFound(upload_id)

        if upload["file_type"] != "application/pdf":
            return self._finish_failure(upload_id, "unsupported_file_type")

        path = self._stored_path(upload_id)
        if path is None:
            return self._finish_failure(upload_id, "staged_file_missing")

        try:
            from pypdf import PdfReader

            reader = PdfReader(str(path), strict=True)
            if reader.is_encrypted:
                return self._finish_failure(upload_id, "encrypted_pdf")
            page_count = len(reader.pages)
            if page_count < 1:
                return self._finish_failure(upload_id, "pdf_has_no_pages")
            if page_count > MAX_EXTRACTED_PDF_PAGES:
                return self._finish_failure(upload_id, "pdf_page_limit_exceeded")

            pages: list[dict[str, Any]] = []
            for page_number, page in enumerate(reader.pages, start=1):
                text = page.extract_text() or ""
                if not isinstance(text, str):
                    raise TypeError("PDF text extraction returned an unexpected value")
                pages.append({"page_number": page_number, "text": text})
        except ImportError:
            return self._finish_failure(upload_id, "pypdf_unavailable")
        except Exception:
            # Do not log or return parser exception text; malformed PDFs can
            # include sensitive content in parser diagnostics.
            return self._finish_failure(upload_id, "pdf_extraction_error")

        has_text = any(_has_meaningful_text(page["text"]) for page in pages)
        status = "completed" if has_text else "requires_ocr"
        result = self.repository.finish_extraction(
            upload_id,
            status=status,
            pages=pages,
            updated_at=_timestamp(),
        )
        if result is None:
            raise InvoiceUploadNotFound(upload_id)
        result["page_count"] = len(pages)
        result["requires_ocr"] = status == "requires_ocr"
        result["message"] = (
            "Embedded PDF text was extracted."
            if has_text
            else "No meaningful embedded text was found. OCR is required; no OCR was performed."
        )
        return result

    def get_result(self, upload_id: str) -> dict[str, Any] | None:
        result = self.repository.get_extraction(upload_id)
        if result is None:
            return None
        result["page_count"] = len(result["pages"])
        result["requires_ocr"] = result["extraction_status"] == "requires_ocr"
        if result["extraction_status"] == "requires_ocr":
            result["message"] = "No meaningful embedded text was found. OCR is required; no OCR was performed."
        elif result["extraction_status"] == "completed":
            result["message"] = "Embedded PDF text was extracted."
        elif result["extraction_status"] == "failed":
            result["message"] = "PDF text extraction failed. The staged upload was not changed."
        else:
            result["message"] = None
        return result
