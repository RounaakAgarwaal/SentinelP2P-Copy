from datetime import datetime, timezone
from fastapi import APIRouter, HTTPException, Request
from pymongo.errors import PyMongoError

from app.services.auth import authenticated_principal
from src.persistence.mongodb import MongoUnavailableError, get_database

router = APIRouter(prefix="/tenant", tags=["tenant workspace"])


def _tenant(request: Request):
    principal = authenticated_principal(request)
    if principal["role"] == "platform_admin":
        raise HTTPException(status_code=403, detail="Platform administrator cannot use a company workspace")
    try:
        db = get_database()
    except (MongoUnavailableError, PyMongoError) as exc:
        raise HTTPException(status_code=503, detail="Tenant database is unavailable") from exc
    return principal["organization_id"], db


@router.get("/dashboard/summary")
def tenant_dashboard_summary(request: Request) -> dict:
    organization_id, db = _tenant(request)
    invoice_count = db.tenant_records.count_documents({"organization_id": organization_id, "dataset": "invoices"})
    vendor_count = db.tenant_records.count_documents({"organization_id": organization_id, "dataset": "vendors"})
    metric = lambda value, definition: {
        "value": value,
        "available": True,
        "unit": "count",
        "definition": definition,
        "reason": None,
    }
    return {
        "metrics": {
            "total_invoices": metric(invoice_count, "Imported invoices owned by this organization"),
            "flagged_invoices": metric(0, "Detected policy violations requiring investigation"),
            "flagged_invoice_share": {"value": None, "available": False, "unit": "ratio", "definition": "Flagged invoices divided by total invoices", "reason": "insufficient_data"},
            "total_vendors": metric(vendor_count, "Imported vendors owned by this organization"),
            "pending_audit_reviews": metric(0, "Investigation decisions awaiting review"),
            "audited_invoices": metric(0, "Invoices with a recorded human decision"),
        },
        "source_files_updated_at": None,
        "sources": {},
        "notes": ["New workspaces are empty until their organization imports data."],
    }


@router.get("/dashboard/risk-distribution")
def tenant_risk(request: Request) -> dict:
    _tenant(request)
    return {"available": False, "kind": "unavailable", "bins": [], "note": "No tenant risk data has been imported or evaluated.", "source": {"available": False, "reason": "not_configured"}}


@router.get("/dashboard/detections")
def tenant_detections(request: Request) -> dict:
    _tenant(request)
    unavailable = {"available": False, "reason": "not_configured", "invoice_count": None, "detail": "No tenant detections have been run."}
    return {"invoice_count": None, "rules": unavailable, "rule_counts": [], "gnn": unavailable, "rag": unavailable, "rag_status_counts": {}, "notes": ["Policy violations are leads for investigation, not fraud conclusions."]}


@router.get("/dashboard/recent-invoices")
def tenant_recent_invoices(request: Request) -> dict:
    organization_id, db = _tenant(request)
    records = list(db.tenant_records.find({"organization_id": organization_id, "dataset": "invoices"}, {"_id": 0}).limit(8))
    items = [{
        "invoice_id": str(record["row"].get("invoice_id", "")),
        "vendor_id": record["row"].get("vendor_id"),
        "vendor_name": None,
        "amount": float(record["row"]["amount"]) if str(record["row"].get("amount", "")).replace(".", "", 1).isdigit() else None,
        "invoice_date": record["row"].get("date"),
        "risk_score": None,
        "detection_sources": [],
        "review_status": "unavailable",
        "human_decision": None,
    } for record in records]
    return {"available": True, "items": items, "reason": None, "sources": {}, "note": "Organization-owned imported invoice records."}


@router.get("/dashboard/vendors")
def tenant_vendors(request: Request) -> dict:
    organization_id, db = _tenant(request)
    records = list(db.tenant_records.find({"organization_id": organization_id, "dataset": "vendors"}, {"_id": 0}).limit(8))
    items = [{
        "vendor_id": str(record["row"].get("vendor_id", "")),
        "vendor_name": record["row"].get("vendor_name"),
        "related_invoice_count": 0,
        "flagged_invoice_count": 0,
        "max_gnn_score": None,
        "risk_indicator": "not_evaluated",
        "investigation_status": None,
        "investigation_recorded": False,
    } for record in records]
    return {"available": True, "items": items, "reason": None, "sources": {}, "note": "Organization-owned imported vendor records."}


@router.get("/dashboard/activity")
def tenant_activity(request: Request) -> dict:
    organization_id, db = _tenant(request)
    investigations = list(db.investigations.find({"organization_id": organization_id}, {"_id": 0}).sort("created_at", -1).limit(10)) if "investigations" in db.list_collection_names() else []
    return {"investigations_available": True, "investigations": investigations, "investigations_reason": None, "decisions_available": True, "human_decisions": [], "decisions_reason": None, "note": "Organization-owned investigation activity."}


@router.get("/invoices")
def tenant_invoices(request: Request) -> dict:
    organization_id, db = _tenant(request)
    records = list(db.tenant_records.find({"organization_id": organization_id, "dataset": "invoices"}, {"_id": 0}).limit(100))
    items = []
    for record in records:
        row = record["row"]
        amount = float(row["amount"]) if str(row.get("amount", "")).replace(".", "", 1).isdigit() else None
        items.append({
            "invoice_id": str(row.get("invoice_id", "")),
            "vendor_id": row.get("vendor_id"),
            "vendor_name": None,
            "amount": amount,
            "date": row.get("date"),
            "overall_status": "not_evaluated",
            "risk_score": None,
            "gnn_prediction": None,
            "signals": [],
            "human_decision": None,
            "human_decision_time": None,
            "human_decision_status": "unavailable",
        })
    return {"available": True, "items": items, "total": len(items), "limit": 100, "offset": 0, "available_signals": [], "available_vendors": [], "sources": {}, "reason": None}


@router.get("/vendors")
def tenant_vendor_list(request: Request) -> dict:
    organization_id, db = _tenant(request)
    records = list(db.tenant_records.find({"organization_id": organization_id, "dataset": "vendors"}, {"_id": 0}).limit(100))
    items = [{
        "vendor_id": str(record["row"].get("vendor_id", "")),
        "vendor_name": record["row"].get("vendor_name"),
        "email": record["row"].get("email"),
        "phone": record["row"].get("phone"),
        "risk_indicators_available": False,
        "risk_indicators": [],
    } for record in records]
    return {"available": True, "items": items, "total": len(items), "limit": 100, "offset": 0, "available_categories": [], "available_signals": [], "sources": {}, "invoice_metrics_available": False, "reason": None}


@router.get("/network")
def tenant_network(request: Request) -> dict:
    organization_id, db = _tenant(request)
    nodes = []
    for dataset in ("vendors", "invoices", "purchase_orders", "contracts", "employees"):
        for record in db.tenant_records.find({"organization_id": organization_id, "dataset": dataset}, {"_id": 0}).limit(100):
            row = record["row"]
            entity_id = str(row.get({
                "vendors": "vendor_id",
                "invoices": "invoice_id",
                "purchase_orders": "po_id",
                "contracts": "contract_id",
                "employees": "employee_id",
            }[dataset], ""))
            if entity_id:
                nodes.append({"id": f"{dataset[:-1]}:{entity_id}", "entity_type": "purchase_order" if dataset == "purchase_orders" else dataset[:-1], "entity_id": entity_id, "label": entity_id, "properties": row})
    return {"available": bool(nodes), "nodes": nodes, "edges": [], "total_nodes": len(nodes), "total_edges": 0, "available_relationship_types": [], "sources": {}}


@router.post("/ai/chat")
def tenant_ai_chat(payload: dict, request: Request) -> dict:
    organization_id, db = _tenant(request)
    message = str(payload.get("message", "")).strip()
    if not message:
        raise HTTPException(status_code=422, detail="Message is required")
    evidence_count = db.tenant_records.count_documents({"organization_id": organization_id})
    if evidence_count == 0:
        return {
            "status": "retrieval_unavailable",
            "conversation_id": payload.get("conversation_id"),
            "answer": None,
            "error_code": "NO_TENANT_EVIDENCE",
            "message": "No organization-owned evidence is available for this workspace.",
            "retrieval_status": "no_match",
            "sources": [],
            "citations": [],
            "source_availability": {},
            "safety": {"financial_claims": "not_confirmed"},
        }
    return {
        "status": "provider_not_configured",
        "conversation_id": payload.get("conversation_id"),
        "answer": None,
        "error_code": "LLM_PROVIDER_UNAVAILABLE",
        "message": "Evidence exists, but no verified LLM provider is available for tenant answers.",
        "retrieval_status": "matched",
        "sources": [],
        "citations": [],
        "source_availability": {"tenant_records": evidence_count},
        "safety": {"financial_claims": "not_confirmed"},
    }
