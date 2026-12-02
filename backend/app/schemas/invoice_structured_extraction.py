"""Validated fields extracted from a staged invoice PDF."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, Field, conint, root_validator, validator


PDFPageNumber = conint(strict=True, gt=0)


class InvoiceExtractionModel(BaseModel):
    class Config:
        extra = "forbid"


class InvoiceLineItem(InvoiceExtractionModel):
    description: str | None = None
    quantity: Decimal | None = Field(default=None, ge=0)
    unit: str | None = None
    unit_price: Decimal | None = Field(default=None, ge=0)
    tax_rate: Decimal | None = Field(default=None, ge=0)
    amount: Decimal | None = Field(default=None, ge=0)


class StructuredInvoiceData(InvoiceExtractionModel):
    invoice_number: str | None = Field(
        default=None,
        description=(
            "Exact invoice identifier printed on the source document. Check labels including "
            "Invoice Number, Invoice No., Invoice #, and Bill Number. Copy the value exactly "
            "only when it is clearly present, and cite its 1-based source page. If no clear "
            "value is present, return null, include invoice_number in missing_fields, and omit "
            "the invoice_number source_page_references entry. Never infer or fabricate an identifier."
        ),
    )
    invoice_date: date | None = None
    due_date: date | None = None
    currency: str | None = None
    subtotal: Decimal | None = Field(default=None, ge=0)
    tax_amount: Decimal | None = Field(default=None, ge=0)
    total_amount: Decimal | None = Field(default=None, ge=0)
    payment_terms: str | None = None

    vendor_name: str | None = None
    vendor_address: str | None = None
    vendor_tax_id: str | None = None
    vendor_email: str | None = None
    vendor_phone: str | None = None

    buyer_name: str | None = None
    buyer_address: str | None = None
    buyer_tax_id: str | None = None

    purchase_order_number: str | None = None
    line_items: list[InvoiceLineItem] = Field(default_factory=list)

    confidence: Decimal | None = Field(default=None, ge=0, le=1)
    uncertain_fields: list[str] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    source_page_references: dict[str, list[PDFPageNumber]] = Field(
        default_factory=dict,
        description=(
            "Evidence page references. Allowed scalar keys are exactly: invoice_number, "
            "invoice_date, due_date, currency, subtotal, tax_amount, total_amount, "
            "payment_terms, vendor_name, vendor_address, vendor_tax_id, vendor_email, "
            "vendor_phone, buyer_name, buyer_address, buyer_tax_id, purchase_order_number. "
            "The only line-item key format is one separate line_items[INDEX].FIELD key per "
            "populated field, for example line_items[0].description. A parent key such as "
            "line_items[0] is invalid. INDEX is the zero-based "
            "existing item index and FIELD exactly one of description, quantity, unit, "
            "unit_price, tax_rate, amount. Page values are 1-based positive integers from "
            "the supplied PDF pages. Every non-null extracted source field must have a "
            "supporting reference. No aliases or display labels are valid."
        ),
    )

    @validator("*", pre=True)
    def trim_nonempty_strings(cls, value: Any) -> Any:
        if isinstance(value, str):
            trimmed = value.strip()
            return trimmed or None
        return value

    @root_validator(skip_on_failure=True)
    def complete_missing_fields_and_check_arithmetic(cls, values: dict[str, Any]) -> dict[str, Any]:
        expected_fields = (
            "invoice_number", "invoice_date", "due_date", "currency", "subtotal",
            "tax_amount", "total_amount", "payment_terms", "vendor_name",
            "vendor_address", "vendor_tax_id", "vendor_email", "vendor_phone",
            "buyer_name", "buyer_address", "buyer_tax_id", "purchase_order_number",
        )
        missing = set(values.get("missing_fields") or [])
        for field in expected_fields:
            if values.get(field) is None:
                missing.add(field)
            else:
                missing.discard(field)
        if not values.get("line_items"):
            missing.add("line_items")
        else:
            missing.discard("line_items")
        known_fields = set(expected_fields) | {"line_items"}
        values["missing_fields"] = sorted(missing & known_fields)

        warnings = list(values.get("warnings") or [])
        for index, item in enumerate(values.get("line_items") or []):
            if item.quantity is not None and item.unit_price is not None and item.amount is not None:
                if item.quantity * item.unit_price != item.amount:
                    warnings.append(
                        f"Line item {index + 1} amount differs from quantity multiplied by unit price; "
                        "taxes, discounts, or rounding may explain the difference."
                    )
        line_items = values.get("line_items") or []
        subtotal = values.get("subtotal")
        if subtotal is not None and line_items and all(item.amount is not None for item in line_items):
            line_total = sum((item.amount for item in line_items if item.amount is not None), Decimal("0"))
            if line_total != subtotal:
                warnings.append("Subtotal differs from the sum of extracted line item amounts.")
        total_amount = values.get("total_amount")
        tax_amount = values.get("tax_amount")
        if total_amount is not None and subtotal is not None and tax_amount is not None:
            if subtotal + tax_amount != total_amount:
                warnings.append("Total differs from subtotal plus tax; other charges, discounts, or rounding may apply.")
        values["warnings"] = list(dict.fromkeys(warnings))
        return values


class StructuredInvoiceExtractionResponse(InvoiceExtractionModel):
    upload_id: str
    structured_extraction_status: Literal["not_started", "processing", "completed", "failed"]
    extracted_at: str | None = None
    model: str | None = None
    structured_result: StructuredInvoiceData | None = None
    error_code: str | None = None
    message: str | None = None
