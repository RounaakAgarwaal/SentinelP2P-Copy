"""SQLite persistence for staged invoice upload metadata only."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any


class UploadAlreadyProcessing(RuntimeError):
    """Raised when another request already owns extraction for an upload."""


class StructuredUploadAlreadyProcessing(RuntimeError):
    """Raised when another request owns structured extraction for an upload."""


class InvoiceUploadRepository:
    """Use an additive table without initializing or altering investigation tables."""

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = Path(database_path)

    def _connect(self) -> sqlite3.Connection:
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.database_path, timeout=5.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 5000")
        return connection

    def initialize(self) -> None:
        with self._connect() as connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS invoice_uploads (
                    upload_id TEXT PRIMARY KEY,
                    original_filename TEXT NOT NULL,
                    generated_filename TEXT NOT NULL UNIQUE,
                    file_type TEXT NOT NULL CHECK (file_type IN ('application/pdf', 'image/jpeg', 'image/png')),
                    file_size INTEGER NOT NULL CHECK (file_size > 0),
                    sha256 TEXT NOT NULL UNIQUE,
                    uploaded_at TEXT NOT NULL,
                    processing_status TEXT NOT NULL,
                    extraction_status TEXT NOT NULL
                )
            """)
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_invoice_uploads_uploaded_at ON invoice_uploads(uploaded_at)"
            )
            # Additive migration for extraction lifecycle metadata. Existing
            # upload and investigation records are preserved as-is.
            columns = {
                str(row[1])
                for row in connection.execute("PRAGMA table_info(invoice_uploads)").fetchall()
            }
            if "extraction_updated_at" not in columns:
                connection.execute("ALTER TABLE invoice_uploads ADD COLUMN extraction_updated_at TEXT")
            if "extraction_error" not in columns:
                connection.execute("ALTER TABLE invoice_uploads ADD COLUMN extraction_error TEXT")
            structured_columns = {
                str(row[1])
                for row in connection.execute("PRAGMA table_info(invoice_uploads)").fetchall()
            }
            additions = {
                "structured_extraction_status": "TEXT NOT NULL DEFAULT 'not_started'",
                "structured_extraction_json": "TEXT",
                "structured_extraction_at": "TEXT",
                "structured_extraction_model": "TEXT",
                "structured_extraction_error": "TEXT",
            }
            for column, definition in additions.items():
                if column not in structured_columns:
                    connection.execute(
                        f"ALTER TABLE invoice_uploads ADD COLUMN {column} {definition}"
                    )
            connection.execute("""
                CREATE TABLE IF NOT EXISTS invoice_upload_pages (
                    upload_id TEXT NOT NULL,
                    page_number INTEGER NOT NULL CHECK (page_number > 0),
                    extracted_text TEXT NOT NULL,
                    PRIMARY KEY (upload_id, page_number),
                    FOREIGN KEY (upload_id) REFERENCES invoice_uploads(upload_id) ON DELETE CASCADE
                )
            """)

    @staticmethod
    def _public_record(row: sqlite3.Row | None) -> dict[str, Any] | None:
        if row is None:
            return None
        # The generated storage filename remains server-side and is never
        # returned as a download path or exposed through the static frontend.
        record = dict(row)
        record.pop("generated_filename", None)
        return record

    def get_by_id(self, upload_id: str) -> dict[str, Any] | None:
        self.initialize()
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM invoice_uploads WHERE upload_id = ?", (upload_id,),
            ).fetchone()
        return self._public_record(row)

    def get_by_checksum(self, checksum: str) -> dict[str, Any] | None:
        self.initialize()
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM invoice_uploads WHERE sha256 = ?", (checksum,),
            ).fetchone()
        return self._public_record(row)

    def get_storage_filename(self, upload_id: str) -> str | None:
        self.initialize()
        with self._connect() as connection:
            row = connection.execute(
                "SELECT generated_filename FROM invoice_uploads WHERE upload_id = ?", (upload_id,),
            ).fetchone()
        return str(row[0]) if row else None

    def insert_or_get_existing(self, record: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        """Atomically insert metadata, or return the already-staged identical file."""
        self.initialize()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute("""
                    INSERT INTO invoice_uploads (
                        upload_id, original_filename, generated_filename, file_type,
                        file_size, sha256, uploaded_at, processing_status, extraction_status
                    ) VALUES (
                        :upload_id, :original_filename, :generated_filename, :file_type,
                        :file_size, :sha256, :uploaded_at, :processing_status, :extraction_status
                    )
                """, record)
            except sqlite3.IntegrityError:
                existing = connection.execute(
                    "SELECT * FROM invoice_uploads WHERE sha256 = ?", (record["sha256"],),
                ).fetchone()
                if existing is None:
                    raise
                connection.rollback()
                return self._public_record(existing), False  # type: ignore[return-value]
            connection.commit()
            row = connection.execute(
                "SELECT * FROM invoice_uploads WHERE upload_id = ?", (record["upload_id"],),
            ).fetchone()
        return self._public_record(row), True  # type: ignore[return-value]

    def begin_extraction(self, upload_id: str, updated_at: str) -> dict[str, Any] | None:
        """Atomically claim an upload and discard stale results from a retry."""
        self.initialize()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM invoice_uploads WHERE upload_id = ?", (upload_id,),
            ).fetchone()
            if row is None:
                connection.rollback()
                return None
            if row["extraction_status"] == "processing":
                connection.rollback()
                raise UploadAlreadyProcessing(upload_id)
            connection.execute("DELETE FROM invoice_upload_pages WHERE upload_id = ?", (upload_id,))
            connection.execute(
                """UPDATE invoice_uploads
                   SET extraction_status = 'processing', extraction_updated_at = ?, extraction_error = NULL
                   WHERE upload_id = ?""",
                (updated_at, upload_id),
            )
            connection.commit()
            updated = connection.execute(
                "SELECT * FROM invoice_uploads WHERE upload_id = ?", (upload_id,),
            ).fetchone()
        return self._public_record(updated)

    def finish_extraction(
        self,
        upload_id: str,
        *,
        status: str,
        pages: list[dict[str, Any]],
        updated_at: str,
        error_code: str | None = None,
    ) -> dict[str, Any] | None:
        if status not in {"completed", "requires_ocr", "failed"}:
            raise ValueError("Invalid terminal extraction status")
        self.initialize()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            exists = connection.execute(
                "SELECT 1 FROM invoice_uploads WHERE upload_id = ?", (upload_id,),
            ).fetchone()
            if exists is None:
                connection.rollback()
                return None
            connection.execute("DELETE FROM invoice_upload_pages WHERE upload_id = ?", (upload_id,))
            connection.executemany(
                """INSERT INTO invoice_upload_pages (upload_id, page_number, extracted_text)
                   VALUES (?, ?, ?)""",
                [(upload_id, page["page_number"], page["text"]) for page in pages],
            )
            connection.execute(
                """UPDATE invoice_uploads
                   SET extraction_status = ?, extraction_updated_at = ?, extraction_error = ?
                   WHERE upload_id = ?""",
                (status, updated_at, error_code, upload_id),
            )
            connection.commit()
        return self.get_extraction(upload_id)

    def get_extraction(self, upload_id: str) -> dict[str, Any] | None:
        self.initialize()
        with self._connect() as connection:
            upload = connection.execute(
                """SELECT upload_id, file_type, extraction_status, extraction_updated_at, extraction_error
                   FROM invoice_uploads WHERE upload_id = ?""",
                (upload_id,),
            ).fetchone()
            if upload is None:
                return None
            page_rows = connection.execute(
                """SELECT page_number, extracted_text FROM invoice_upload_pages
                   WHERE upload_id = ? ORDER BY page_number""",
                (upload_id,),
            ).fetchall()
        return {
            "upload_id": str(upload["upload_id"]),
            "file_type": str(upload["file_type"]),
            "extraction_status": str(upload["extraction_status"]),
            "updated_at": upload["extraction_updated_at"],
            "error_code": upload["extraction_error"],
            "pages": [
                {"page_number": int(row["page_number"]), "text": str(row["extracted_text"])}
                for row in page_rows
            ],
        }

    def begin_structured_extraction(self, upload_id: str, timestamp: str) -> dict[str, Any] | None:
        """Claim an upload only after Phase 2 has completed; completed calls are idempotent."""
        self.initialize()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            upload = connection.execute(
                """SELECT upload_id, file_type, extraction_status,
                          structured_extraction_status, structured_extraction_json,
                          structured_extraction_at, structured_extraction_model,
                          structured_extraction_error
                   FROM invoice_uploads WHERE upload_id = ?""",
                (upload_id,),
            ).fetchone()
            if upload is None:
                connection.rollback()
                return None
            pages = connection.execute(
                """SELECT page_number, extracted_text FROM invoice_upload_pages
                   WHERE upload_id = ? ORDER BY page_number""",
                (upload_id,),
            ).fetchall()
            result: dict[str, Any] = {
                "upload_id": str(upload["upload_id"]),
                "file_type": str(upload["file_type"]),
                "phase2_status": str(upload["extraction_status"]),
                "structured_extraction_status": str(upload["structured_extraction_status"]),
                "structured_extraction_at": upload["structured_extraction_at"],
                "structured_extraction_model": upload["structured_extraction_model"],
                "structured_extraction_error": upload["structured_extraction_error"],
                "pages": [
                    {"page_number": int(page["page_number"]), "text": str(page["extracted_text"])}
                    for page in pages
                ],
            }
            if upload["extraction_status"] != "completed":
                connection.rollback()
                return result
            if upload["structured_extraction_status"] == "processing":
                connection.rollback()
                raise StructuredUploadAlreadyProcessing(upload_id)
            if upload["structured_extraction_status"] == "completed" and upload["structured_extraction_json"]:
                try:
                    result["structured_result"] = json.loads(upload["structured_extraction_json"])
                except (TypeError, json.JSONDecodeError):
                    result["structured_result"] = None
                    result["structured_extraction_status"] = "failed"
                    result["structured_extraction_error"] = "stored_result_invalid"
                else:
                    result["already_completed"] = True
                    connection.rollback()
                    return result
            connection.execute(
                """UPDATE invoice_uploads
                   SET structured_extraction_status = 'processing',
                       structured_extraction_json = NULL,
                       structured_extraction_at = ?,
                       structured_extraction_model = NULL,
                       structured_extraction_error = NULL
                   WHERE upload_id = ?""",
                (timestamp, upload_id),
            )
            connection.commit()
            result["structured_extraction_status"] = "processing"
            result["already_completed"] = False
        return result

    def finish_structured_extraction(
        self,
        upload_id: str,
        *,
        status: str,
        timestamp: str,
        model: str | None,
        result_json: str | None = None,
        error_code: str | None = None,
    ) -> bool:
        if status not in {"completed", "failed"}:
            raise ValueError("Invalid terminal structured extraction status")
        self.initialize()
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            cursor = connection.execute(
                """UPDATE invoice_uploads
                   SET structured_extraction_status = ?, structured_extraction_json = ?,
                       structured_extraction_at = ?, structured_extraction_model = ?,
                       structured_extraction_error = ?
                   WHERE upload_id = ? AND structured_extraction_status = 'processing'""",
                (status, result_json, timestamp, model, error_code, upload_id),
            )
            connection.commit()
            return cursor.rowcount == 1

    def get_structured_extraction(self, upload_id: str) -> dict[str, Any] | None:
        self.initialize()
        with self._connect() as connection:
            row = connection.execute(
                """SELECT upload_id, file_type, structured_extraction_status,
                          structured_extraction_json, structured_extraction_at,
                          structured_extraction_model, structured_extraction_error
                   FROM invoice_uploads WHERE upload_id = ?""",
                (upload_id,),
            ).fetchone()
        if row is None:
            return None
        try:
            structured_result = json.loads(row["structured_extraction_json"]) if row["structured_extraction_json"] else None
        except (TypeError, json.JSONDecodeError):
            structured_result = None
        return {
            "upload_id": str(row["upload_id"]),
            "file_type": str(row["file_type"]),
            "structured_extraction_status": str(row["structured_extraction_status"]),
            "structured_result": structured_result,
            "extracted_at": row["structured_extraction_at"],
            "model": row["structured_extraction_model"],
            "error_code": row["structured_extraction_error"],
        }

