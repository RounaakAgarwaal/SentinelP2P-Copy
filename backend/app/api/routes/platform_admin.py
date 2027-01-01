from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from pymongo.errors import PyMongoError

from app.services.auth import authenticated_principal
from src.persistence.mongodb import MongoUnavailableError, get_database

router = APIRouter(prefix="/platform", tags=["platform administration"])


class CompanyStatusUpdate(BaseModel):
    active: bool
    reason: str = Field(min_length=3, max_length=500)


def _admin(request: Request):
    principal = authenticated_principal(request)
    if principal["role"] != "platform_admin":
        raise HTTPException(status_code=403, detail="Platform administrator access required")
    try:
        return principal, get_database()
    except (MongoUnavailableError, PyMongoError) as exc:
        raise HTTPException(status_code=503, detail="Platform database is unavailable") from exc


@router.get("/companies")
def companies(request: Request) -> dict:
    principal, db = _admin(request)
    orgs = list(db.organizations.find({}, {"_id": 0}).sort("created_at", -1))
    result = []
    for organization in orgs:
        organization_id = organization["organization_id"]
        counts = {
            dataset: db.tenant_records.count_documents({
                "organization_id": organization_id,
                "dataset": dataset,
            })
            for dataset in ("invoices", "vendors", "employees", "purchase_orders", "contracts")
        }
        result.append({
            "organization_id": organization_id,
            "name": organization.get("name", "Unnamed company"),
            "active": bool(organization.get("active", False)),
            "synthetic": bool(organization.get("synthetic", False)),
            "created_at": organization.get("created_at"),
            "record_counts": counts,
            "total_records": sum(counts.values()),
        })
    db.audit_logs.insert_one({
        "actor_user_id": principal["username"],
        "action": "platform.company_directory.viewed",
        "created_at": datetime.now(timezone.utc),
    })
    return {"companies": result, "total": len(result)}


@router.get("/companies/{organization_id}/records")
def company_records(
    organization_id: str,
    request: Request,
    dataset: str = Query(pattern="^(invoices|vendors|employees|purchase_orders|contracts)$"),
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
) -> dict:
    principal, db = _admin(request)
    organization = db.organizations.find_one({"organization_id": organization_id}, {"_id": 0})
    if not organization:
        raise HTTPException(status_code=404, detail="Company not found")
    query = {"organization_id": organization_id, "dataset": dataset}
    records = list(
        db.tenant_records.find(query, {"_id": 0, "row": 1, "import_key": 1})
        .sort("import_key", 1)
        .skip(offset)
        .limit(limit)
    )
    db.audit_logs.insert_one({
        "actor_user_id": principal["username"],
        "action": "platform.company_records.viewed",
        "organization_id": organization_id,
        "dataset": dataset,
        "record_count": len(records),
        "created_at": datetime.now(timezone.utc),
    })
    return {
        "organization_id": organization_id,
        "company_name": organization.get("name", "Unnamed company"),
        "dataset": dataset,
        "records": [record["row"] for record in records],
        "limit": limit,
        "offset": offset,
        "total": db.tenant_records.count_documents(query),
    }


@router.put("/companies/{organization_id}/status")
def update_company_status(
    organization_id: str,
    payload: CompanyStatusUpdate,
    request: Request,
) -> dict:
    principal, db = _admin(request)
    organization = db.organizations.find_one({"organization_id": organization_id})
    if not organization:
        raise HTTPException(status_code=404, detail="Company not found")
    if bool(organization.get("active", False)) == payload.active:
        return {
            "organization_id": organization_id,
            "active": payload.active,
            "changed": False,
        }

    now = datetime.now(timezone.utc)
    db.organizations.update_one(
        {"organization_id": organization_id},
        {"$set": {
            "active": payload.active,
            "status_updated_at": now,
            "status_updated_by": principal["username"],
        }},
    )
    db.audit_logs.insert_one({
        "actor_user_id": principal["username"],
        "action": "platform.company.activated" if payload.active else "platform.company.deactivated",
        "organization_id": organization_id,
        "reason": payload.reason.strip(),
        "created_at": now,
    })
    return {
        "organization_id": organization_id,
        "active": payload.active,
        "changed": True,
    }


@router.get("/audit-logs")
def platform_audit_logs(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> dict:
    _, db = _admin(request)
    query = {"action": {"$regex": "^platform\\."}}
    rows = list(
        db.audit_logs.find(query, {"_id": 0})
        .sort("created_at", -1)
        .skip(offset)
        .limit(limit)
    )
    total = db.audit_logs.count_documents(query)
    return {"items": rows, "total": total, "limit": limit, "offset": offset}
