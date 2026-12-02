"""Pydantic-validated invoice field extraction backed by local Ollama."""

from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol

from app.repositories.invoice_uploads import (
    InvoiceUploadRepository,
    StructuredUploadAlreadyProcessing,
)
from app.services.ollama_invoice_extraction import OllamaInvoiceExtractionProvider
from app.services.ollama_provider import OllamaProviderError


logger = logging.getLogger(__name__)
MAX_OUTPUT_ATTEMPTS = 2
SCALAR_REFERENCE_FIELDS = (
    "invoice_number", "invoice_date", "due_date", "currency", "subtotal", "tax_amount",
    "total_amount", "payment_terms", "vendor_name", "vendor_address", "vendor_tax_id",
    "vendor_email", "vendor_phone", "buyer_name", "buyer_address", "buyer_tax_id",
    "purchase_order_number",
)
LINE_ITEM_REFERENCE_FIELDS = (
    "description", "quantity", "unit", "unit_price", "tax_rate", "amount",
)
_LABELED_INVOICE_NUMBER = re.compile(
    r"(?<![A-Za-z0-9])(?:(?:invoice[ \t]+(?:number|no\.?)|bill[ \t]+number)"
    r"(?:[ \t]*[:：][ \t]*|[ \t]+)|invoice[ \t]*#[ \t]*(?:[:：][ \t]*)?)"
    r"([A-Za-z0-9](?:[A-Za-z0-9._/-]*[A-Za-z0-9])?)",
    re.IGNORECASE | re.MULTILINE,
)
_DATE_LIKE_IDENTIFIER = re.compile(
    r"^(?:\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}[-/.]\d{1,2}[-/.]\d{2,4})$"
)
_GSTIN_LIKE_IDENTIFIER = re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z][A-Z0-9]Z[A-Z0-9]$", re.IGNORECASE)
_PAN_LIKE_IDENTIFIER = re.compile(r"^[A-Z]{5}\d{4}[A-Z]$", re.IGNORECASE)
_PHONE_LIKE_IDENTIFIER = re.compile(r"^[\d()./-]+$")
_PO_LIKE_IDENTIFIER = re.compile(r"^P\.?O\.?[-_/]?[A-Z0-9]", re.IGNORECASE)
_NON_IDENTIFIER_VALUES = {"na", "n/a", "none", "null", "unknown", "tbd", "-"}

# Recovery is intentionally limited to explicit, line-local labels. Values are
# parsed conservatively; ambiguous formats are left for human review.
_LABELED_FIELD_PATTERNS: dict[str, re.Pattern[str]] = {
    "invoice_date": re.compile(r"^\s*(?:invoice\s+date)\s*[:：]\s*(.*?)\s*$", re.I),
    "due_date": re.compile(r"^\s*(?:payment\s+due\s+date|due\s+date)\s*[:：]\s*(.*?)\s*$", re.I),
    "currency": re.compile(r"^\s*currency\s*[:：]\s*([A-Z]{3}|[$€£₹])\s*$", re.I),
    "subtotal": re.compile(r"^\s*(?:sub\s*total|subtotal|net\s+amount)\s*[:：]\s*(.*?)\s*$", re.I),
    "tax_amount": re.compile(r"^\s*(?:total\s+tax|tax\s+amount|gst\s+amount)\s*[:：]\s*(.*?)\s*$", re.I),
    "total_amount": re.compile(r"^\s*(?:invoice\s+total|grand\s+total|total\s+amount|amount\s+due)\s*[:：]\s*(.*?)\s*$", re.I),
    "payment_terms": re.compile(r"^\s*payment\s+terms\s*[:：]\s*(.*?)\s*$", re.I),
    "vendor_name": re.compile(r"^\s*(?:vendor|supplier|seller)\s+name\s*[:：]\s*(.*?)\s*$", re.I),
    "vendor_address": re.compile(r"^\s*(?:vendor|supplier|seller)\s+address\s*[:：]\s*(.*?)\s*$", re.I),
    "vendor_tax_id": re.compile(r"^\s*(?:vendor|supplier|seller)\s+(?:tax\s+id|gstin|vat\s+id)\s*[:：]\s*(.*?)\s*$", re.I),
    "vendor_email": re.compile(r"^\s*(?:vendor|supplier|seller)\s+email\s*[:：]\s*(.*?)\s*$", re.I),
    "buyer_name": re.compile(r"^\s*(?:buyer|customer)\s+name\s*[:：]\s*(.*?)\s*$", re.I),
    "buyer_address": re.compile(r"^\s*(?:buyer|customer)\s+address\s*[:：]\s*(.*?)\s*$", re.I),
    "buyer_tax_id": re.compile(r"^\s*(?:buyer|customer)\s+(?:tax\s+id|gstin|vat\s+id)\s*[:：]\s*(.*?)\s*$", re.I),
    "purchase_order_number": re.compile(
        r"^\s*(?:(?:purchase\s+order)(?:\s+number|\s+no\.?|\s*#)?(?:\s*\(\s*p\s*\.?\s*o\s*\.?\s*\))?|p\s*\.?\s*o\s*\.?\s*(?:number|no\.?|#)?|order\s+number)\s*[:：]\s*(.*?)\s*$", re.I
    ),
}
_LABELED_DATE_FORMATS = ("%Y-%m-%d", "%d %B %Y", "%d %b %Y", "%B %d, %Y", "%b %d, %Y")
_DECIMAL_VALUE = re.compile(r"^(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?$")
_TABLE_HEADER_ALIASES = {
    "description": {"description", "item", "product", "service"},
    "quantity": {"quantity", "qty"},
    "unit_price": {"unit price", "price per unit"},
    "amount": {"amount", "line total", "total"},
    "unit": {"unit", "uom"},
    "tax_rate": {"tax rate", "tax %", "gst rate"},
}


class StructuredInvoiceProvider(Protocol):
    @property
    def model(self) -> str | None: ...

    def extract(
        self,
        *,
        pages: list[dict[str, Any]],
        schema: dict[str, Any],
        validation_feedback: list[str] | None = None,
    ) -> str: ...


class StructuredInvoiceUploadNotFound(LookupError):
    pass


class StructuredInvoiceAlreadyProcessing(RuntimeError):
    pass


class StructuredInvoiceSourceNotReady(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.public_message = message
        self.status_code = status_code


class StructuredInvoiceExtractionFailure(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.code = code
        self.public_message = message
        self.status_code = status_code


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _schema_model() -> Any:
    from app.schemas.invoice_structured_extraction import StructuredInvoiceData

    return StructuredInvoiceData


def _schema_json() -> dict[str, Any]:
    model = _schema_model()
    if hasattr(model, "model_json_schema"):
        return model.model_json_schema()
    return model.schema()


def _model_validate(value: Any) -> Any:
    model = _schema_model()
    if hasattr(model, "model_validate"):
        return model.model_validate(value)
    return model.parse_obj(value)


def _model_dump(value: Any) -> dict[str, Any]:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    # Pydantic v1 compatibility; JSON round-tripping converts date/Decimal values.
    return json.loads(value.json())


def _has_meaningful_text(text: str) -> bool:
    return any(character.isprintable() and not character.isspace() for character in text)


def _is_clear_invoice_identifier(value: str) -> bool:
    """Reject common non-invoice values that can appear beside extraction labels."""
    if value.casefold() in _NON_IDENTIFIER_VALUES:
        return False
    if (
        _DATE_LIKE_IDENTIFIER.fullmatch(value)
        or _GSTIN_LIKE_IDENTIFIER.fullmatch(value)
        or _PAN_LIKE_IDENTIFIER.fullmatch(value)
        or _PO_LIKE_IDENTIFIER.match(value)
    ):
        return False
    if _PHONE_LIKE_IDENTIFIER.fullmatch(value) and sum(character.isdigit() for character in value) >= 10:
        return False
    return True


def _labeled_invoice_number_from_pages(
    pages: list[dict[str, Any]],
) -> tuple[str, list[int]] | None:
    """Return one unambiguous, explicitly labeled invoice identifier and its source pages."""
    matches: dict[str, set[int]] = {}
    for page in pages:
        text = page.get("text")
        page_number = page.get("page_number")
        if not isinstance(text, str) or not isinstance(page_number, int) or isinstance(page_number, bool):
            continue
        for match in _LABELED_INVOICE_NUMBER.finditer(text):
            identifier = match.group(1)
            if _is_clear_invoice_identifier(identifier):
                matches.setdefault(identifier, set()).add(page_number)
    if len(matches) != 1:
        return None
    identifier, page_numbers = next(iter(matches.items()))
    return identifier, sorted(page_numbers)


def _recover_labeled_invoice_number(parsed: Any, pages: list[dict[str, Any]]) -> None:
    """Fill only a null model invoice number from a clear labeled source-text match."""
    if not isinstance(parsed, dict) or parsed.get("invoice_number") is not None:
        return
    recovered = _labeled_invoice_number_from_pages(pages)
    if recovered is None:
        return
    identifier, page_numbers = recovered
    references = parsed.get("source_page_references")
    if references is None:
        references = {}
        parsed["source_page_references"] = references
    if not isinstance(references, dict):
        return
    parsed["invoice_number"] = identifier
    references["invoice_number"] = page_numbers
    missing_fields = parsed.get("missing_fields")
    if isinstance(missing_fields, list):
        parsed["missing_fields"] = [field for field in missing_fields if field != "invoice_number"]


def _parse_labeled_date(value: str) -> str | None:
    candidate = value.strip()
    try:
        return date.fromisoformat(candidate).isoformat()
    except ValueError:
        pass
    for date_format in _LABELED_DATE_FORMATS:
        try:
            return datetime.strptime(candidate, date_format).date().isoformat()
        except ValueError:
            continue
    # Numeric day/month formats are accepted only when the day is unambiguous.
    match = re.fullmatch(r"(\d{1,2})[/-](\d{1,2})[/-](\d{4})", candidate)
    if match:
        first, second, year = map(int, match.groups())
        if first > 12 and second <= 12:
            try:
                return date(year, second, first).isoformat()
            except ValueError:
                return None
        if second > 12 and first <= 12:
            try:
                return date(year, first, second).isoformat()
            except ValueError:
                return None
    return None


def _parse_labeled_amount(value: str) -> str | None:
    candidate = value.strip()
    candidate = re.sub(r"^[\$€£₹]\s*", "", candidate)
    if not _DECIMAL_VALUE.fullmatch(candidate):
        return None
    try:
        return str(Decimal(candidate.replace(",", "")))
    except InvalidOperation:
        return None


def _parse_scalar_value(field_name: str, value: str) -> Any:
    candidate = value.strip()
    if not candidate or candidate.casefold() in _NON_IDENTIFIER_VALUES:
        return None
    if field_name in {"invoice_date", "due_date"}:
        return _parse_labeled_date(candidate)
    if field_name in {"subtotal", "tax_amount", "total_amount"}:
        return _parse_labeled_amount(candidate)
    if field_name == "currency":
        return candidate.upper() if len(candidate) == 3 else candidate
    return candidate


def _labeled_scalar_from_pages(
    field_name: str,
    pages: list[dict[str, Any]],
) -> tuple[Any, list[int]] | None:
    pattern = _LABELED_FIELD_PATTERNS[field_name]
    candidates: dict[str, tuple[Any, set[int]]] = {}
    for page in pages:
        text = page.get("text")
        page_number = page.get("page_number")
        if not isinstance(text, str) or not isinstance(page_number, int) or isinstance(page_number, bool):
            continue
        for line in text.splitlines():
            match = pattern.fullmatch(line)
            if not match:
                continue
            recovered = _parse_scalar_value(field_name, match.group(1))
            if recovered is None:
                continue
            identity = str(recovered)
            if identity not in candidates:
                candidates[identity] = (recovered, set())
            candidates[identity][1].add(page_number)
    if len(candidates) != 1:
        return None
    value, page_numbers = next(iter(candidates.values()))
    return value, sorted(page_numbers)


def _normalized_table_header(value: str) -> str:
    return " ".join(value.strip().casefold().replace("_", " ").split())


def _labeled_line_items_from_page(page: dict[str, Any]) -> list[dict[str, Any]] | None:
    """Parse only a pipe-delimited table with a unique required column mapping."""
    text = page.get("text")
    if not isinstance(text, str):
        return None
    lines = text.splitlines()
    parsed_tables: list[list[dict[str, Any]]] = []
    for header_index, line in enumerate(lines):
        if "|" not in line:
            continue
        headers = [_normalized_table_header(cell) for cell in line.strip().strip("|").split("|")]
        columns: dict[str, int] = {}
        ambiguous = False
        for index, header in enumerate(headers):
            matches = [field for field, aliases in _TABLE_HEADER_ALIASES.items() if header in aliases]
            if len(matches) > 1 or (matches and matches[0] in columns):
                ambiguous = True
                break
            if matches:
                columns[matches[0]] = index
        required = {"description", "quantity", "unit_price", "amount"}
        if ambiguous or not required.issubset(columns) or len(columns) != len(set(columns)):
            continue

        rows: list[dict[str, Any]] = []
        for row_line in lines[header_index + 1:]:
            if "|" not in row_line:
                if rows:
                    break
                continue
            cells = [cell.strip() for cell in row_line.strip().strip("|").split("|")]
            if cells and all(re.fullmatch(r":?-{3,}:?", cell) for cell in cells):
                continue
            if len(cells) != len(headers):
                return None
            item: dict[str, Any] = {}
            description = cells[columns["description"]]
            quantity = _parse_labeled_amount(cells[columns["quantity"]])
            unit_price = _parse_labeled_amount(cells[columns["unit_price"]])
            amount = _parse_labeled_amount(cells[columns["amount"]])
            if not description or quantity is None or unit_price is None or amount is None:
                return None
            item.update({
                "description": description,
                "quantity": quantity,
                "unit_price": unit_price,
                "amount": amount,
            })
            for optional_field in ("unit", "tax_rate"):
                if optional_field not in columns:
                    continue
                raw_value = cells[columns[optional_field]]
                if not raw_value:
                    continue
                if optional_field == "tax_rate":
                    parsed_rate = _parse_labeled_amount(raw_value.rstrip("% "))
                    if parsed_rate is None:
                        return None
                    item[optional_field] = parsed_rate
                else:
                    item[optional_field] = raw_value
            rows.append(item)
        if rows:
            parsed_tables.append(rows)
    return parsed_tables[0] if len(parsed_tables) == 1 else None


def _recover_labeled_line_items(parsed: dict[str, Any], pages: list[dict[str, Any]]) -> None:
    existing_items = parsed.get("line_items")
    if not isinstance(existing_items, list):
        return
    recovered_tables = [
        (page.get("page_number"), _labeled_line_items_from_page(page))
        for page in pages
    ]
    recovered_tables = [
        (number, items) for number, items in recovered_tables
        if isinstance(number, int) and not isinstance(number, bool) and items
    ]
    if len(recovered_tables) != 1:
        return
    page_number, table_items = recovered_tables[0]
    if existing_items and len(existing_items) != len(table_items):
        return
    if not existing_items:
        existing_items = [{} for _ in table_items]
        parsed["line_items"] = existing_items

    references = parsed.get("source_page_references")
    if references is None:
        references = {}
        parsed["source_page_references"] = references
    if not isinstance(references, dict):
        return
    for index, (existing, recovered) in enumerate(zip(existing_items, table_items)):
        if not isinstance(existing, dict):
            continue
        for field_name, value in recovered.items():
            if existing.get(field_name) is None:
                existing[field_name] = value
                references[f"line_items[{index}].{field_name}"] = [page_number]


def _recover_labeled_fields(parsed: Any, pages: list[dict[str, Any]]) -> None:
    """Recover null fields only from unique, explicitly labeled source text."""
    if not isinstance(parsed, dict):
        return
    _recover_labeled_invoice_number(parsed, pages)
    references = parsed.get("source_page_references")
    if references is None:
        references = {}
        parsed["source_page_references"] = references
    if not isinstance(references, dict):
        return

    for field_name in _LABELED_FIELD_PATTERNS:
        if parsed.get(field_name) is not None:
            continue
        recovered = _labeled_scalar_from_pages(field_name, pages)
        if recovered is None:
            continue
        value, page_numbers = recovered
        parsed[field_name] = value
        references[field_name] = page_numbers
        missing_fields = parsed.get("missing_fields")
        if isinstance(missing_fields, list):
            parsed["missing_fields"] = [field for field in missing_fields if field != field_name]

    _recover_labeled_line_items(parsed, pages)
    missing_fields = parsed.get("missing_fields")
    if isinstance(missing_fields, list) and parsed.get("line_items"):
        parsed["missing_fields"] = [field for field in missing_fields if field != "line_items"]


def _provider_http_status(code: str) -> int:
    if code == "ollama_timeout":
        return 504
    if code in {"ollama_malformed_response", "ollama_model_not_found"}:
        return 502
    return 503


class _InvalidStructuredOutput(ValueError):
    """A validation failure with a safe, non-document-derived category."""

    def __init__(self, category: str, location: str, safe_details: list[str] | None = None) -> None:
        super().__init__(category)
        self.category = category
        self.safe_location = location
        self.safe_details = safe_details or []


def _safe_diagnostic_location(location: Any) -> list[str | int]:
    """Keep schema field paths while redacting arbitrary model-provided keys."""
    allowed = {
        "invoice_number", "invoice_date", "due_date", "currency", "subtotal",
        "tax_amount", "total_amount", "payment_terms", "vendor_name",
        "vendor_address", "vendor_tax_id", "vendor_email", "vendor_phone",
        "buyer_name", "buyer_address", "buyer_tax_id", "purchase_order_number",
        "line_items", "description", "quantity", "unit", "unit_price", "tax_rate",
        "amount", "confidence", "uncertain_fields", "missing_fields", "warnings",
        "source_page_references",
    }
    result: list[str | int] = []
    for part in location if isinstance(location, (tuple, list)) else ():
        if isinstance(part, int):
            result.append(part)
        elif isinstance(part, str) and part in allowed:
            result.append(part)
        else:
            result.append("<unknown>")
    return result


def _validation_diagnostic(error: Exception) -> dict[str, Any]:
    """Extract exception class and safe Pydantic loc/type metadata, never values/messages."""
    errors: list[dict[str, Any]] = []
    if isinstance(error, _InvalidStructuredOutput):
        item = {"location": [error.safe_location], "type": error.category}
        if error.safe_details:
            item["expected_reference_keys"] = error.safe_details
        errors.append(item)
    else:
        get_errors = getattr(error, "errors", None)
        if callable(get_errors):
            try:
                raw_errors = get_errors()
            except Exception:
                raw_errors = []
            for item in raw_errors if isinstance(raw_errors, list) else []:
                if not isinstance(item, dict):
                    continue
                error_type = item.get("type")
                if not isinstance(error_type, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", error_type):
                    error_type = "validation_error"
                errors.append({
                    "location": _safe_diagnostic_location(item.get("loc", ())),
                    "type": error_type,
                })
    if not errors:
        errors.append({"location": [], "type": type(error).__name__})
    return {"exception_class": type(error).__name__, "validation_errors": errors}


def _safe_reference_key(key: Any) -> str:
    if isinstance(key, str) and key in SCALAR_REFERENCE_FIELDS:
        return key
    if isinstance(key, str):
        fields_pattern = "|".join(LINE_ITEM_REFERENCE_FIELDS)
        match = re.fullmatch(rf"line_items\[(\d+)\]\.({fields_pattern})", key)
        if match:
            return f"line_items[{match.group(1)}].{match.group(2)}"
    return "<invalid_key>"


def _invalid_reference_key_shape(key: Any) -> list[str]:
    """Classify key syntax without retaining or logging arbitrary model text."""
    if not isinstance(key, str):
        return ["non_string_key"]
    if _safe_reference_key(key) != "<invalid_key>":
        return []

    shape: list[str] = []
    if any(character.isspace() for character in key):
        shape.append("contains_spaces")
    if key != key.lower():
        shape.append("casing_mismatch")
    if re.fullmatch(r"line_items\[\d+\]", key):
        shape.append("line_item_parent_key_missing_field")
        return shape
    if re.fullmatch(r"line_items\[\d+\]\.[A-Za-z_]+", key):
        shape.append("line_item_field_not_allowlisted")
        return shape
    canonical_key = re.sub(r"[\W_]+", "", key, flags=re.UNICODE).casefold()
    known_keys = {
        re.sub(r"[\W_]+", "", field, flags=re.UNICODE).casefold(): field
        for field in SCALAR_REFERENCE_FIELDS
    }
    if canonical_key in known_keys:
        shape.extend(("resembles_known_field_name", "format_differs_from_exact_key"))
    elif key.startswith("line_items"):
        shape.append("unexpected_line_item_path_format")
    else:
        shape.append("unexpected_format")
    return shape


def _retry_feedback(category: str, safe_details: list[str] | None = None) -> str:
    if category == "source_field_reference_invalid":
        scalar_names = ", ".join(SCALAR_REFERENCE_FIELDS)
        line_names = ", ".join(LINE_ITEM_REFERENCE_FIELDS)
        return (
            "Correct source_page_references keys only. Scalar keys must exactly match one of: "
            f"{scalar_names}. For each populated line-item field, use one separate exact key "
            f"such as line_items[0].description; FIELD must be one of: {line_names}. "
            "Replace 0 with the zero-based index of an existing line item. Do not use labels, "
            "spaces, alternate casing, parent keys such as line_items[0], nested objects, or "
            "other keys. Omit unsupported references; do not invent citations."
        )
    if category == "source_reference_missing":
        expected = ", ".join(safe_details or [])
        return (
            "Re-read all supplied PDF pages and correct both extraction values and missing citations. "
            "For each populated value, add a source_page_references entry using its exact allowlisted "
            "key and a supplied page that supports it. Missing references are required for: "
            f"{expected or 'the populated fields'}. Reconsider invoice_number labels Invoice Number, "
            "Invoice No., Invoice #, and Bill Number: copy the exact identifier and cite its page "
            "only when clearly present; otherwise keep invoice_number null, list it in missing_fields, "
            "and omit its citation. Do not infer or fabricate values or pages, and preserve all "
            "existing strict page and line-item citation formats."
        )
    if category == "invoice_number_citation_without_value":
        return (
            "Re-read the cited source page. A page citation is not a substitute for the "
            "invoice_number value. If a clearly printed identifier follows a label such as "
            "Invoice Number, Invoice No., Invoice #, or Bill Number, copy its exact value into "
            "invoice_number and retain its page citation. Only if the identifier is genuinely "
            "absent or unreadable, return invoice_number as null, include invoice_number in "
            "missing_fields, and remove its citation from source_page_references. Do not infer "
            "or fabricate an invoice number or citation."
        )
    if category == "page_reference_invalid":
        return "Use only positive integer page numbers listed in available_page_numbers."
    if category == "line_item_reference_invalid":
        return "Use line_items[INDEX].<field> with an existing zero-based item and an allowed field name."
    if category == "page_reference_schema_invalid":
        return "Use source_page_references values that are arrays of positive JSON integers."
    if category == "malformed_json":
        return "Return one complete JSON object matching the supplied schema, with no surrounding text."
    return "Correct the output to match the supplied JSON schema exactly; do not add unsupported values."


def _model_field(value: Any, field_name: str) -> Any:
    if isinstance(value, dict):
        return value.get(field_name)
    if hasattr(value, field_name):
        return getattr(value, field_name)
    payload = getattr(value, "value", None)
    return payload.get(field_name) if isinstance(payload, dict) else None


def _validate_structured_result(parsed: Any, available_pages: set[int]) -> Any:
    """Apply the same schema and citation checks to fresh and persisted model output."""
    validated = _model_validate(parsed)
    references = validated.source_page_references
    referenced_pages = {
        page_number
        for page_numbers in references.values()
        for page_number in page_numbers
    }
    if not referenced_pages.issubset(available_pages):
        raise _InvalidStructuredOutput("page_reference_invalid", "source_page_references")

    fields_pattern = "|".join(LINE_ITEM_REFERENCE_FIELDS)
    for reference_key in references:
        if reference_key in SCALAR_REFERENCE_FIELDS:
            continue
        line_match = re.fullmatch(rf"line_items\[(\d+)\]\.({fields_pattern})", reference_key)
        if not line_match or int(line_match.group(1)) >= len(validated.line_items):
            raise _InvalidStructuredOutput("source_field_reference_invalid", "source_page_references")

    if _model_field(validated, "invoice_number") is None and "invoice_number" in references:
        raise _InvalidStructuredOutput(
            "invoice_number_citation_without_value",
            "source_page_references",
            safe_details=["invoice_number"],
        )

    required_reference_keys = [
        field_name
        for field_name in SCALAR_REFERENCE_FIELDS
        if _model_field(validated, field_name) is not None
    ]
    for item_index, line_item in enumerate(validated.line_items):
        required_reference_keys.extend(
            f"line_items[{item_index}].{field_name}"
            for field_name in LINE_ITEM_REFERENCE_FIELDS
            if _model_field(line_item, field_name) is not None
        )
    missing_reference_keys = [
        key for key in required_reference_keys
        if not references.get(key)
    ]
    if missing_reference_keys:
        raise _InvalidStructuredOutput(
            "source_reference_missing",
            "source_page_references",
            safe_details=missing_reference_keys,
        )
    return validated


def _safe_reference_diagnostic(
    parsed: Any,
    supplied_page_numbers: list[int],
) -> dict[str, Any]:
    """Summarize reference shape without logging arbitrary keys or model values."""
    references = parsed.get("source_page_references") if isinstance(parsed, dict) else None
    if not isinstance(references, dict):
        return {
            "supplied_page_numbers": supplied_page_numbers[:100],
            "returned_page_numbers": [],
            "reference_key_names": [],
            "reference_value_shapes": [{"type": type(references).__name__}],
        }

    returned_pages: list[int] = []
    key_names: list[str] = []
    invalid_key_shapes: list[dict[str, Any]] = []
    shapes: list[dict[str, Any]] = []
    for key, value in references.items():
        safe_key = _safe_reference_key(key)
        key_names.append(safe_key)
        key_shape = _invalid_reference_key_shape(key)
        if key_shape:
            invalid_key_shapes.append({"key": "<invalid_key>", "shape": key_shape})
        item_types: set[str] = set()
        if isinstance(value, list):
            for item in value:
                item_types.add(type(item).__name__)
                if isinstance(item, int) and not isinstance(item, bool):
                    returned_pages.append(item)
            shape = {"type": "list", "length": len(value), "item_types": sorted(item_types)}
        elif isinstance(value, dict):
            shape = {
                "type": "dict",
                "length": len(value),
                "value_types": sorted({type(item).__name__ for item in value.values()}),
            }
        elif isinstance(value, str):
            shape = {"type": "str", "length": len(value)}
        else:
            shape = {"type": type(value).__name__}
            if isinstance(value, int) and not isinstance(value, bool):
                returned_pages.append(value)
        shapes.append({"key": safe_key, **shape})

    return {
        "supplied_page_numbers": supplied_page_numbers[:100],
        "returned_page_numbers": returned_pages[:100],
        "reference_key_names": key_names[:100],
        "invalid_reference_key_shapes": invalid_key_shapes[:100],
        "reference_value_shapes": shapes[:100],
    }


def _has_source_reference_validation_error(error: Exception) -> bool:
    get_errors = getattr(error, "errors", None)
    if not callable(get_errors):
        return False
    try:
        errors = get_errors()
    except Exception:
        return False
    for item in errors if isinstance(errors, list) else []:
        location = item.get("loc", ()) if isinstance(item, dict) else ()
        if isinstance(location, (tuple, list)) and "source_page_references" in location:
            return True
    return False


class InvoiceStructuredExtractionService:
    def __init__(
        self,
        repository: InvoiceUploadRepository,
        *,
        provider: StructuredInvoiceProvider | None = None,
    ) -> None:
        self.repository = repository
        self.provider = provider or OllamaInvoiceExtractionProvider()

    def _fail(
        self,
        upload_id: str,
        *,
        code: str,
        message: str,
        status_code: int,
        model: str | None,
    ) -> None:
        self.repository.finish_structured_extraction(
            upload_id,
            status="failed",
            timestamp=_timestamp(),
            model=model,
            error_code=code,
        )
        raise StructuredInvoiceExtractionFailure(code, message, status_code)

    def extract(self, upload_id: str) -> dict[str, Any]:
        try:
            source = self.repository.begin_structured_extraction(upload_id, _timestamp())
        except StructuredUploadAlreadyProcessing as error:
            raise StructuredInvoiceAlreadyProcessing(upload_id) from error
        if source is None:
            raise StructuredInvoiceUploadNotFound(upload_id)
        if source["file_type"] != "application/pdf":
            raise StructuredInvoiceSourceNotReady(
                "unsupported_file_type",
                "Structured extraction is available only for staged PDF invoices.",
                status_code=415,
            )
        if source["phase2_status"] != "completed":
            if source["phase2_status"] == "requires_ocr":
                raise StructuredInvoiceSourceNotReady(
                    "phase2_requires_ocr",
                    "Phase 2 found no embedded PDF text; OCR is required before structured extraction.",
                )
            raise StructuredInvoiceSourceNotReady(
                "phase2_extraction_required",
                "Complete Phase 2 PDF text extraction before requesting structured extraction.",
            )

        pages = source["pages"]
        supplied_page_numbers = [int(page["page_number"]) for page in pages]
        available_pages = set(supplied_page_numbers)
        model = self.provider.model
        if not pages or not any(_has_meaningful_text(page["text"]) for page in pages):
            self._fail(
                upload_id,
                code="empty_extracted_text",
                message="Phase 2 contains no meaningful text to structure.",
                status_code=422,
                model=model,
            )

        if source.get("already_completed"):
            try:
                validated_cached = _validate_structured_result(
                    source.get("structured_result"), available_pages,
                )
            except Exception as error:
                diagnostic = _validation_diagnostic(error)
                if isinstance(error, _InvalidStructuredOutput) and error.safe_location == "source_page_references":
                    diagnostic["page_references"] = _safe_reference_diagnostic(
                        source.get("structured_result"), supplied_page_numbers,
                    )
                logger.warning(
                    "Previously persisted invoice extraction rejected by current validation "
                    "(category=%s, diagnostic=%s).",
                    error.category if isinstance(error, _InvalidStructuredOutput) else "schema_invalid",
                    json.dumps(diagnostic, separators=(",", ":")),
                )
                # Do not rewrite a completed database record or silently return it as valid.
                raise StructuredInvoiceExtractionFailure(
                    "stored_result_invalid",
                    "The previously stored extraction does not satisfy current source citation validation. "
                    "Upload a fresh invoice copy to run extraction again.",
                    status_code=502,
                ) from error
            return self._response(
                upload_id,
                status="completed",
                extracted_at=source.get("structured_extraction_at"),
                model=source.get("structured_extraction_model"),
                result=_model_dump(validated_cached),
                error_code=None,
                message="Previously validated extraction returned; Ollama was not called again.",
            )

        schema = _schema_json()
        validation_feedback: list[str] | None = None
        structured_data: dict[str, Any] | None = None
        final_output_code = "invalid_model_output"
        for attempt in range(MAX_OUTPUT_ATTEMPTS):
            try:
                raw = self.provider.extract(
                    pages=pages,
                    schema=schema,
                    validation_feedback=validation_feedback,
                )
            except OllamaProviderError as error:
                self._fail(
                    upload_id,
                    code=error.code,
                    message=error.public_message,
                    status_code=_provider_http_status(error.code),
                    model=model,
                )
            except Exception as error:
                logger.warning(
                    "Invoice extraction provider failed (exception_class=%s).",
                    type(error).__name__,
                )
                self._fail(
                    upload_id,
                    code="provider_error",
                    message="The configured local model could not complete invoice extraction.",
                    status_code=503,
                    model=model,
                )

            safe_details_for_retry: list[str] | None = None
            try:
                parsed = json.loads(raw)
            except (TypeError, json.JSONDecodeError) as error:
                final_output_code = "malformed_model_json"
                category = "malformed_json"
                diagnostic = _validation_diagnostic(error)
                logger.warning(
                    "Invoice model output rejected (attempt=%d/%d, category=%s, diagnostic=%s).",
                    attempt + 1, MAX_OUTPUT_ATTEMPTS, category, json.dumps(diagnostic, separators=(",", ":")),
                )
            else:
                try:
                    _recover_labeled_fields(parsed, pages)
                    validated = _validate_structured_result(parsed, available_pages)
                    structured_data = _model_dump(validated)
                    break
                except Exception as error:
                    final_output_code = "invalid_model_output"
                    category = (
                        error.category if isinstance(error, _InvalidStructuredOutput) else "schema_invalid"
                    )
                    diagnostic = _validation_diagnostic(error)
                    if isinstance(error, _InvalidStructuredOutput):
                        safe_details_for_retry = error.safe_details
                    if (
                        isinstance(error, _InvalidStructuredOutput)
                        and error.safe_location == "source_page_references"
                    ):
                        diagnostic["page_references"] = _safe_reference_diagnostic(parsed, supplied_page_numbers)
                    elif _has_source_reference_validation_error(error):
                        category = "page_reference_schema_invalid"
                        diagnostic["page_references"] = _safe_reference_diagnostic(parsed, supplied_page_numbers)
                    logger.warning(
                        "Invoice model output rejected (attempt=%d/%d, category=%s, diagnostic=%s).",
                        attempt + 1, MAX_OUTPUT_ATTEMPTS, category,
                        json.dumps(diagnostic, separators=(",", ":")),
                    )

            if attempt + 1 < MAX_OUTPUT_ATTEMPTS:
                validation_feedback = [_retry_feedback(category, safe_details_for_retry)]

        if structured_data is None:
            if final_output_code == "malformed_model_json":
                failure_message = "The local model returned malformed structured data."
            else:
                failure_message = "The local model response did not match the invoice extraction schema."
            self._fail(
                upload_id,
                code=final_output_code,
                message=failure_message,
                status_code=502,
                model=model,
            )

        serialized = json.dumps(structured_data, ensure_ascii=False, separators=(",", ":"))
        extracted_at = _timestamp()
        persisted = self.repository.finish_structured_extraction(
            upload_id,
            status="completed",
            timestamp=extracted_at,
            model=model,
            result_json=serialized,
        )
        if not persisted:
            raise StructuredInvoiceUploadNotFound(upload_id)
        return self._response(
            upload_id,
            status="completed",
            extracted_at=extracted_at,
            model=model,
            result=structured_data,
            error_code=None,
            message="Invoice fields were extracted from the persisted PDF text for human review.",
        )

    @staticmethod
    def _response(
        upload_id: str,
        *,
        status: str,
        extracted_at: str | None,
        model: str | None,
        result: dict[str, Any] | None,
        error_code: str | None,
        message: str | None,
    ) -> dict[str, Any]:
        return {
            "upload_id": upload_id,
            "structured_extraction_status": status,
            "extracted_at": extracted_at,
            "model": model,
            "structured_result": result,
            "error_code": error_code,
            "message": message,
        }

    def get_result(self, upload_id: str) -> dict[str, Any] | None:
        stored = self.repository.get_structured_extraction(upload_id)
        if stored is None:
            return None
        status = stored["structured_extraction_status"]
        result = stored["structured_result"]
        error_code = stored["error_code"]
        message = None
        if status == "completed" and result is None:
            status = "failed"
            error_code = "stored_result_invalid"
            message = "The stored structured extraction could not be validated."
        elif status == "completed":
            extraction = self.repository.get_extraction(upload_id)
            available_pages = {
                int(page["page_number"])
                for page in (extraction or {}).get("pages", [])
            }
            try:
                validated = _validate_structured_result(result, available_pages)
            except Exception as validation_error:
                diagnostic = _validation_diagnostic(validation_error)
                if (
                    isinstance(validation_error, _InvalidStructuredOutput)
                    and validation_error.safe_location == "source_page_references"
                ):
                    diagnostic["page_references"] = _safe_reference_diagnostic(
                        result, sorted(available_pages),
                    )
                logger.warning(
                    "Persisted invoice extraction result failed retrieval validation "
                    "(category=%s, diagnostic=%s).",
                    validation_error.category
                    if isinstance(validation_error, _InvalidStructuredOutput)
                    else "schema_invalid",
                    json.dumps(diagnostic, separators=(",", ":")),
                )
                status = "failed"
                result = None
                error_code = "stored_result_invalid"
                message = "The stored structured extraction does not satisfy current source citation validation."
            else:
                result = _model_dump(validated)
                message = "Previously validated invoice fields are available for human review."
        elif status == "failed":
            message = "Structured invoice extraction failed; review the error code before retrying."
        return self._response(
            upload_id,
            status=status,
            extracted_at=stored["extracted_at"],
            model=stored["model"],
            result=result if status == "completed" else None,
            error_code=error_code,
            message=message,
        )
