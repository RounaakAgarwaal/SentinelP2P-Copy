from __future__ import annotations

import csv
import io
import uuid
from datetime import datetime, timezone
from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from pymongo.errors import PyMongoError

from app.services.auth import authenticated_principal
from src.persistence.mongodb import MongoUnavailableError, get_database

router = APIRouter(prefix="/data", tags=["company data"])

TEMPLATES = {
    "employees": ["employee_id", "name", "email", "phone", "department"],
    "vendors": ["vendor_id", "vendor_name", "email", "phone", "onboarding_date"],
    "invoices": ["invoice_id", "vendor_id", "po_id", "amount", "date", "item_category"],
    "purchase_orders": ["po_id", "vendor_id", "created_by_employee_id", "approved_by_employee_id", "amount", "date", "item_category"],
    "contracts": ["contract_id", "vendor_id", "agreed_rate", "start_date", "end_date"],
}


def _company(request: Request):
    principal = authenticated_principal(request)
    if principal["role"] not in {"company_admin", "analyst", "viewer"}:
        raise HTTPException(status_code=403, detail="Invalid company role")
    if principal["role"] == "viewer":
        raise HTTPException(status_code=403, detail="Viewer role cannot import data")
    try:
        return principal, get_database()
    except (MongoUnavailableError, PyMongoError) as exc:
        raise HTTPException(status_code=503, detail="Data database is unavailable") from exc


@router.get("/templates/{dataset}")
def download_template(dataset: str) -> dict:
    if dataset not in TEMPLATES:
        raise HTTPException(status_code=404, detail="Unknown dataset")
    return {
        "dataset": dataset,
        "required_columns": TEMPLATES[dataset],
        "filename": f"{dataset}_template.csv",
        "csv": ",".join(TEMPLATES[dataset]) + "\n",
    }


@router.get("/history")
def import_history(request: Request) -> dict:
    principal, db = _company(request)
    rows = list(db.tenant_imports.find(
        {"organization_id": principal["organization_id"]},
        {"_id": 0},
    ).sort("created_at", -1).limit(100))
    return {"items": rows, "total": len(rows)}


@router.post("/import/{dataset}")
async def import_dataset(dataset: str, request: Request, file: UploadFile = File(...)) -> dict:
    if dataset not in TEMPLATES:
        raise HTTPException(status_code=404, detail="Unknown dataset")
    principal, db = _company(request)
    filename = (file.filename or "").lower()
    if not (filename.endswith(".csv") or filename.endswith(".xlsx")):
        raise HTTPException(status_code=422, detail="Only CSV and Excel (.xlsx) files are accepted")
    content = await file.read()
    if len(content) > 10 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="File exceeds the 10 MB upload limit")

    rows: list[dict[str, object]] = []
    errors: list[str] = []
    try:
        if filename.endswith(".csv"):
            text = content.decode("utf-8-sig")
            reader = csv.DictReader(io.StringIO(text))
            fieldnames = reader.fieldnames or []
            for line_number, row in enumerate(reader, start=2):
                if not any(str(value).strip() for value in row.values()):
                    continue
                rows.append({key: value for key, value in row.items() if key is not None})
        else:
            from openpyxl import load_workbook
            workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
            sheet = workbook.active
            worksheet_rows = sheet.iter_rows(values_only=True)
            first = next(worksheet_rows, None)
            fieldnames = [str(value).strip() if value is not None else "" for value in (first or [])]
            for line_number, values in enumerate(worksheet_rows, start=2):
                if not any(value is not None for value in values):
                    continue
                row = {fieldnames[index]: values[index] if index < len(values) else None for index in range(len(fieldnames))}
                rows.append(row)
    except UnicodeDecodeError:
        raise HTTPException(status_code=422, detail="CSV must be UTF-8 encoded")
    except Exception as exc:
        raise HTTPException(status_code=422, detail="The uploaded spreadsheet could not be parsed") from exc

    missing = [column for column in TEMPLATES[dataset] if column not in fieldnames]
    if missing:
        raise HTTPException(status_code=422, detail=f"Missing required columns: {', '.join(missing)}")

    organization_id = principal["organization_id"]
    accepted: list[dict[str, object]] = []
    seen: set[str] = set()
    required_key = TEMPLATES[dataset][0]
    for index, row in enumerate(rows, start=1):
        key_value = str(row.get(required_key, "")).strip()
        if not key_value:
            errors.append(f"Row {index}: missing {required_key}")
            continue
        import_key = f"{organization_id}:{dataset}:{key_value}"
        if import_key in seen:
            errors.append(f"Row {index}: duplicate {required_key} {key_value}")
            continue
        seen.add(import_key)
        accepted.append({"organization_id": organization_id, "dataset": dataset, "import_key": import_key, "row": row, "imported_at": datetime.now(timezone.utc)})

    imported = 0
    for record in accepted:
        result = db.tenant_records.update_one(
            {"organization_id": organization_id, "dataset": dataset, "import_key": record["import_key"]},
            {"$set": record},
            upsert=True,
        )
        imported += 1 if result is not None else 0

    import_id = f"imp-{uuid.uuid4().hex}"
    now = datetime.now(timezone.utc)
    history = {
        "import_id": import_id,
        "organization_id": organization_id,
        "dataset": dataset,
        "filename": filename,
        "total_rows": len(rows),
        "imported_rows": len(accepted),
        "error_count": len(errors),
        "errors": errors[:100],
        "created_by": principal["user_id"],
        "created_at": now,
    }
    db.tenant_imports.insert_one(history)
    db.audit_logs.insert_one({
        "organization_id": organization_id,
        "actor_user_id": principal["user_id"],
        "action": "tenant_data.imported",
        "dataset": dataset,
        "import_id": import_id,
        "created_at": now,
    })
    return {
        "import_id": import_id,
        "dataset": dataset,
        "preview": [record["row"] for record in accepted[:10]],
        "required_columns": TEMPLATES[dataset],
        "total_rows": len(rows),
        "imported_rows": len(accepted),
        "errors": errors[:100],
        "duplicates_detected": sum("duplicate" in error for error in errors),
    }
