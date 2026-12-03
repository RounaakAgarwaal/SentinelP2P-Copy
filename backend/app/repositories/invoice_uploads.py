"""MongoDB persistence for private staged invoice upload metadata and extracted pages."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pymongo.errors import DuplicateKeyError

from src.persistence.mongodb import get_database


class UploadAlreadyProcessing(RuntimeError):
    """Raised when another request already owns extraction for an upload."""


class StructuredUploadAlreadyProcessing(RuntimeError):
    """Raised when another request already owns structured extraction for an upload."""


class InvoiceUploadRepository:
    """Store upload metadata/pages in the shared configured MongoDB database."""

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = Path(database_path)

    def _db(self) -> Any:
        return get_database(self.database_path)

    def initialize(self) -> None:
        self._db()

    @staticmethod
    def _public_record(row: dict[str, Any] | None) -> dict[str, Any] | None:
        if row is None:
            return None
        record = dict(row)
        record.pop("_id", None)
        record.pop("generated_filename", None)
        return record

    def get_by_id(self, upload_id: str) -> dict[str, Any] | None:
        return self._public_record(self._db().invoice_uploads.find_one({"upload_id": upload_id}))

    def get_by_checksum(self, checksum: str) -> dict[str, Any] | None:
        return self._public_record(self._db().invoice_uploads.find_one({"sha256": checksum}))

    def get_storage_filename(self, upload_id: str) -> str | None:
        record = self._db().invoice_uploads.find_one({"upload_id": upload_id}, {"generated_filename": 1})
        return str(record["generated_filename"]) if record and record.get("generated_filename") else None

    def insert_or_get_existing(self, record: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        self.initialize()
        document = dict(record)
        document["_id"] = document["upload_id"]
        try:
            self._db().invoice_uploads.insert_one(document)
            return self._public_record(document), True  # type: ignore[return-value]
        except DuplicateKeyError:
            existing = self._db().invoice_uploads.find_one({"sha256": record["sha256"]})
            if existing is None:
                raise
            return self._public_record(existing), False  # type: ignore[return-value]

    def begin_extraction(self, upload_id: str, updated_at: str) -> dict[str, Any] | None:
        self.initialize()
        db = self._db()
        current = db.invoice_uploads.find_one({"upload_id": upload_id})
        if current is None:
            return None
        if current.get("extraction_status") == "processing":
            raise UploadAlreadyProcessing(upload_id)
        updated = db.invoice_uploads.find_one_and_update(
            {"upload_id": upload_id, "extraction_status": {"$ne": "processing"}},
            {"$set": {"extraction_status": "processing", "extraction_updated_at": updated_at, "extraction_error": None}},
            return_document=True,
        )
        if updated is None:
            raise UploadAlreadyProcessing(upload_id)
        db.invoice_upload_pages.delete_many({"upload_id": upload_id})
        return self._public_record(updated)

    def finish_extraction(self, upload_id: str, *, status: str, pages: list[dict[str, Any]],
                          updated_at: str, error_code: str | None = None) -> dict[str, Any] | None:
        if status not in {"completed", "requires_ocr", "failed"}:
            raise ValueError("Invalid terminal extraction status")
        db = self._db()
        if db.invoice_uploads.find_one({"upload_id": upload_id}, {"_id": 1}) is None:
            return None
        db.invoice_upload_pages.delete_many({"upload_id": upload_id})
        if pages:
            db.invoice_upload_pages.insert_many([
                {"_id": f"{upload_id}:{int(page['page_number'])}", "upload_id": upload_id,
                 "page_id": f"{upload_id}:{int(page['page_number'])}",
                 "page_number": int(page["page_number"]), "extracted_text": str(page["text"])}
                for page in pages
            ])
        db.invoice_uploads.update_one({"upload_id": upload_id}, {"$set": {
            "extraction_status": status, "extraction_updated_at": updated_at, "extraction_error": error_code,
        }})
        return self.get_extraction(upload_id)

    def get_extraction(self, upload_id: str) -> dict[str, Any] | None:
        db = self._db()
        upload = db.invoice_uploads.find_one({"upload_id": upload_id})
        if upload is None:
            return None
        page_rows = db.invoice_upload_pages.find({"upload_id": upload_id}).sort("page_number", 1)
        return {"upload_id": upload_id, "file_type": upload["file_type"],
                "extraction_status": upload["extraction_status"],
                "updated_at": upload.get("extraction_updated_at"), "error_code": upload.get("extraction_error"),
                "pages": [{"page_number": int(page["page_number"]), "text": str(page["extracted_text"])} for page in page_rows]}

    def begin_structured_extraction(self, upload_id: str, timestamp: str) -> dict[str, Any] | None:
        db = self._db()
        upload = db.invoice_uploads.find_one({"upload_id": upload_id})
        if upload is None:
            return None
        pages = db.invoice_upload_pages.find({"upload_id": upload_id}).sort("page_number", 1)
        result: dict[str, Any] = {
            "upload_id": str(upload["upload_id"]), "file_type": str(upload["file_type"]),
            "phase2_status": str(upload["extraction_status"]),
            "structured_extraction_status": str(upload.get("structured_extraction_status", "not_started")),
            "structured_extraction_at": upload.get("structured_extraction_at"),
            "structured_extraction_model": upload.get("structured_extraction_model"),
            "structured_extraction_error": upload.get("structured_extraction_error"),
            "pages": [{"page_number": int(page["page_number"]), "text": str(page["extracted_text"])} for page in pages],
        }
        if upload.get("extraction_status") != "completed":
            return result
        if upload.get("structured_extraction_status") == "processing":
            raise StructuredUploadAlreadyProcessing(upload_id)
        if upload.get("structured_extraction_status") == "completed" and upload.get("structured_extraction_json"):
            try:
                result["structured_result"] = json.loads(upload["structured_extraction_json"])
            except (TypeError, json.JSONDecodeError):
                result["structured_result"] = None
                result["structured_extraction_status"] = "failed"
                result["structured_extraction_error"] = "stored_result_invalid"
            else:
                result["already_completed"] = True
                return result
        claimed = db.invoice_uploads.find_one_and_update(
            {"upload_id": upload_id, "structured_extraction_status": {"$ne": "processing"}},
            {"$set": {"structured_extraction_status": "processing", "structured_extraction_json": None,
                      "structured_extraction_at": timestamp, "structured_extraction_model": None,
                      "structured_extraction_error": None}}, return_document=True)
        if claimed is None:
            raise StructuredUploadAlreadyProcessing(upload_id)
        result.update(structured_extraction_status="processing", already_completed=False)
        return result

    def finish_structured_extraction(self, upload_id: str, *, status: str, timestamp: str,
                                     model: str | None, result_json: str | None = None,
                                     error_code: str | None = None) -> bool:
        if status not in {"completed", "failed"}:
            raise ValueError("Invalid terminal structured extraction status")
        result = self._db().invoice_uploads.update_one(
            {"upload_id": upload_id, "structured_extraction_status": "processing"},
            {"$set": {"structured_extraction_status": status, "structured_extraction_json": result_json,
                      "structured_extraction_at": timestamp, "structured_extraction_model": model,
                      "structured_extraction_error": error_code}})
        return result.modified_count == 1

    def get_structured_extraction(self, upload_id: str) -> dict[str, Any] | None:
        row = self._db().invoice_uploads.find_one({"upload_id": upload_id})
        if row is None:
            return None
        try:
            structured_result = json.loads(row["structured_extraction_json"]) if row.get("structured_extraction_json") else None
        except (TypeError, json.JSONDecodeError):
            structured_result = None
        return {"upload_id": str(row["upload_id"]), "file_type": str(row["file_type"]),
                "structured_extraction_status": str(row.get("structured_extraction_status", "not_started")),
                "structured_result": structured_result, "extracted_at": row.get("structured_extraction_at"),
                "model": row.get("structured_extraction_model"), "error_code": row.get("structured_extraction_error")}
