"""Secure intake and staging for invoice documents. Extraction is not performed here."""

from __future__ import annotations

import hashlib
import os
import tempfile
import uuid
import warnings
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, BinaryIO

from app.repositories.invoice_uploads import InvoiceUploadRepository


CHUNK_SIZE = 64 * 1024
MAX_IMAGE_PIXELS = 40_000_000
MIME_EXTENSIONS = {
    ".pdf": "application/pdf",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
}
CANONICAL_EXTENSIONS = {
    "application/pdf": ".pdf",
    "image/jpeg": ".jpg",
    "image/png": ".png",
}
CONTENT_TYPES = {
    "application/pdf": "application/pdf",
    "image/jpeg": "image/jpeg",
    "image/pjpeg": "image/jpeg",
    "image/png": "image/png",
}


class InvoiceUploadError(ValueError):
    status_code = 400


class InvoiceUploadTooLarge(InvoiceUploadError):
    status_code = 413


class InvoiceUploadDependencyUnavailable(RuntimeError):
    status_code = 503


class InvoiceUploadStorageError(RuntimeError):
    status_code = 500


def _safe_original_filename(value: str | None) -> tuple[str, str]:
    if not value:
        raise InvoiceUploadError("A PDF, JPG, or PNG filename is required.")
    # Browser paths can use either slash convention. Keep a display basename,
    # never a client-supplied path, and strip control characters.
    leaf = str(value).replace("\\", "/").rsplit("/", 1)[-1]
    leaf = "".join(char for char in leaf if char >= " " and char != "\x7f").strip()[:255]
    if not leaf:
        raise InvoiceUploadError("The uploaded filename is invalid.")
    extension = Path(leaf).suffix.casefold()
    if extension not in MIME_EXTENSIONS:
        raise InvoiceUploadError("Only PDF, JPG, and PNG invoice files are accepted.")
    return leaf, extension


def _detect_file_type(content: bytes) -> str:
    if content.startswith(b"%PDF-"):
        return "application/pdf"
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    raise InvoiceUploadError("The file signature is not a supported PDF, JPG, or PNG format.")


def _validate_pdf(content: bytes) -> None:
    if b"%%EOF" not in content[-2048:]:
        raise InvoiceUploadError("The PDF appears incomplete or corrupted.")
    try:
        from pypdf import PdfReader
    except ImportError as error:
        raise InvoiceUploadDependencyUnavailable("PDF validation is unavailable; install backend requirements.") from error
    try:
        reader = PdfReader(BytesIO(content), strict=True)
        if reader.is_encrypted:
            raise InvoiceUploadError("Password-protected PDFs are not accepted.")
        page_count = len(reader.pages)
        if page_count < 1:
            raise InvoiceUploadError("The PDF contains no pages.")
        if page_count > 250:
            raise InvoiceUploadError("The PDF exceeds the 250-page upload limit.")
        # Access each page object so malformed cross-reference/page trees fail
        # during upload validation, without extracting or persisting OCR text.
        for page in reader.pages:
            page.mediabox
    except InvoiceUploadError:
        raise
    except Exception as error:
        raise InvoiceUploadError("The PDF is invalid or corrupted.") from error


def _validate_image(content: bytes, expected_mime: str) -> None:
    try:
        from PIL import Image
    except ImportError as error:
        raise InvoiceUploadDependencyUnavailable("Image validation is unavailable; install backend requirements.") from error
    expected_format = "JPEG" if expected_mime == "image/jpeg" else "PNG"
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            image = Image.open(BytesIO(content))
            if image.format != expected_format:
                raise InvoiceUploadError("The image contents do not match the declared file type.")
            width, height = image.size
            if width < 1 or height < 1 or width * height > MAX_IMAGE_PIXELS:
                raise InvoiceUploadError("The image dimensions are invalid or exceed the upload safety limit.")
            image.verify()
            # Reopen and fully decode to catch truncation and damaged image data.
            with Image.open(BytesIO(content)) as decoded:
                decoded.load()
    except InvoiceUploadError:
        raise
    except Exception as error:
        raise InvoiceUploadError("The image is invalid or corrupted.") from error


class InvoiceUploadService:
    def __init__(
        self,
        repository: InvoiceUploadRepository,
        *,
        data_dir: str | Path,
        upload_dir: str | Path,
        max_upload_bytes: int = 20 * 1024 * 1024,
    ) -> None:
        self.repository = repository
        self.data_dir = Path(data_dir).resolve()
        configured_upload_dir = Path(upload_dir)
        if not configured_upload_dir.is_absolute():
            configured_upload_dir = self.data_dir / configured_upload_dir
        self.upload_dir = configured_upload_dir.resolve()
        if self.upload_dir == self.data_dir or self.data_dir not in self.upload_dir.parents:
            raise ValueError("Invoice upload storage must be a subdirectory of SENTINEL_DATA_DIR.")
        if max_upload_bytes < 1:
            raise ValueError("max_upload_bytes must be positive")
        self.max_upload_bytes = max_upload_bytes

    def _read_bounded(self, stream: BinaryIO) -> bytes:
        content = bytearray()
        while True:
            chunk = stream.read(min(CHUNK_SIZE, self.max_upload_bytes + 1 - len(content)))
            if not chunk:
                break
            content.extend(chunk)
            if len(content) > self.max_upload_bytes:
                raise InvoiceUploadTooLarge(f"The upload exceeds the {self.max_upload_bytes}-byte limit.")
        if not content:
            raise InvoiceUploadError("Empty invoice files are not accepted.")
        return bytes(content)

    def _ensure_private_directory(self) -> None:
        self.upload_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        if os.name != "nt":
            os.chmod(self.upload_dir, 0o700)
        # Re-resolve after directory creation to detect a symlink escape.
        resolved = self.upload_dir.resolve()
        if self.data_dir not in resolved.parents:
            raise InvoiceUploadStorageError("Invoice upload storage resolved outside SENTINEL_DATA_DIR.")

    def store(self, filename: str | None, content_type: str | None, stream: BinaryIO) -> tuple[dict[str, Any], bool]:
        original_filename, extension = _safe_original_filename(filename)
        content = self._read_bounded(stream)
        actual_mime = _detect_file_type(content)
        expected_mime = MIME_EXTENSIONS[extension]
        if actual_mime != expected_mime:
            raise InvoiceUploadError("The file extension does not match the file contents.")
        declared_mime = (content_type or "").split(";", 1)[0].strip().casefold()
        normalized_declared = CONTENT_TYPES.get(declared_mime)
        if declared_mime and declared_mime != "application/octet-stream" and normalized_declared != actual_mime:
            raise InvoiceUploadError("The declared MIME type does not match the file contents.")

        if actual_mime == "application/pdf":
            _validate_pdf(content)
        else:
            _validate_image(content, actual_mime)

        checksum = hashlib.sha256(content).hexdigest()
        existing = self.repository.get_by_checksum(checksum)
        if existing:
            # Existing records intentionally do not disclose their generated
            # filename. Verify the private file reference remains contained.
            generated = self.repository.get_storage_filename(existing["upload_id"])
            if not generated or Path(generated).name != generated:
                raise InvoiceUploadStorageError("Existing upload metadata has an invalid storage filename.")
            if not (self.upload_dir / generated).is_file():
                raise InvoiceUploadStorageError("Existing upload metadata has no corresponding stored file.")
            return existing, False

        self._ensure_private_directory()
        upload_id = uuid.uuid4().hex
        generated_filename = f"{upload_id}{CANONICAL_EXTENSIONS[actual_mime]}"
        uploaded_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        record = {
            "upload_id": upload_id,
            "original_filename": original_filename,
            "generated_filename": generated_filename,
            "file_type": actual_mime,
            "file_size": len(content),
            "sha256": checksum,
            "uploaded_at": uploaded_at,
            "processing_status": "staged",
            "extraction_status": "not_started",
        }

        temporary_path: Path | None = None
        final_path = self.upload_dir / generated_filename
        keep_final = False
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb", prefix=".staging-", dir=self.upload_dir, delete=False,
            ) as staged:
                temporary_path = Path(staged.name)
                if os.name != "nt":
                    os.chmod(temporary_path, 0o600)
                staged.write(content)
                staged.flush()
                os.fsync(staged.fileno())
            os.replace(temporary_path, final_path)
            temporary_path = None
            stored_record, created = self.repository.insert_or_get_existing(record)
            if not created:
                final_path.unlink(missing_ok=True)
                stored_filename = self.repository.get_storage_filename(stored_record["upload_id"])
                if not stored_filename or Path(stored_filename).name != stored_filename:
                    raise InvoiceUploadStorageError("Existing upload metadata has an invalid storage filename.")
                if not (self.upload_dir / stored_filename).is_file():
                    raise InvoiceUploadStorageError("Existing upload metadata has no corresponding stored file.")
            else:
                keep_final = True
            return stored_record, created
        except InvoiceUploadError:
            raise
        except Exception as error:
            raise InvoiceUploadStorageError("The upload could not be safely stored.") from error
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)
            # Remove this request's uncommitted file, without querying storage
            # again from cleanup (which could mask the original failure).
            if final_path.exists() and not keep_final:
                final_path.unlink(missing_ok=True)

