"""API response schemas for private invoice upload staging."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class InvoiceUploadMetadataResponse(BaseModel):
    upload_id: str
    original_filename: str
    file_type: str
    file_size: int
    sha256: str
    uploaded_at: str
    processing_status: str
    extraction_status: str


class InvoiceUploadResponse(InvoiceUploadMetadataResponse):
    created: bool


class InvoiceUploadPageText(BaseModel):
    page_number: int
    text: str


class InvoiceUploadExtractionResponse(BaseModel):
    upload_id: str
    file_type: str
    extraction_status: Literal[
        "not_started", "processing", "completed", "requires_ocr", "failed",
    ]
    updated_at: str | None = None
    error_code: str | None = None
    page_count: int = 0
    pages: list[InvoiceUploadPageText] = Field(default_factory=list)
    requires_ocr: bool = False
    message: str | None = None
