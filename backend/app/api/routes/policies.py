from datetime import datetime, timezone
from fastapi import APIRouter, HTTPException, Request
from pymongo.errors import PyMongoError

from app.schemas.policies import PolicyTestRequest, PolicyUpdateRequest
from app.services.auth import authenticated_principal
from src.persistence.mongodb import MongoUnavailableError, get_database

router = APIRouter(prefix="/policies", tags=["financial policies"])

TEMPLATES = [
    {"rule_id": "maximum_transaction_amount", "name": "Maximum transaction amount", "severity": "high", "threshold": None},
    {"rule_id": "purchase_order_approval_limit", "name": "Purchase order approval limit", "severity": "high", "threshold": None},
    {"rule_id": "duplicate_invoice_detection", "name": "Duplicate invoice detection", "severity": "high", "threshold": None},
    {"rule_id": "split_purchase_order_detection", "name": "Split purchase order detection", "severity": "high", "threshold": None},
    {"rule_id": "new_vendor_monitoring_period", "name": "New vendor monitoring period", "severity": "medium", "period_days": None},
    {"rule_id": "new_vendor_high_value_threshold", "name": "New vendor high-value threshold", "severity": "high", "threshold": None},
    {"rule_id": "contract_rate_mismatch_tolerance", "name": "Contract rate mismatch tolerance", "severity": "medium", "tolerance": None},
    {"rule_id": "same_creator_approver_detection", "name": "Same creator and approver detection", "severity": "high", "enabled": True},
    {"rule_id": "vendor_employee_email_matching", "name": "Vendor and employee email matching", "severity": "medium", "enabled": True},
    {"rule_id": "shell_vendor_detection", "name": "Shell vendor detection", "severity": "critical", "enabled": True},
    {"rule_id": "invoice_po_category_mismatch", "name": "Invoice and purchase order category mismatch", "severity": "medium", "enabled": True},
    {"rule_id": "weekend_transaction_rules", "name": "Weekend transaction rules", "severity": "low", "enabled": False},
    {"rule_id": "purchase_order_mandatory_requirements", "name": "Purchase order mandatory requirements", "severity": "high", "enabled": True},
]


def _principal_and_db(request: Request):
    principal = authenticated_principal(request)
    if principal["role"] not in {"company_admin", "analyst", "viewer"}:
        raise HTTPException(status_code=403, detail="Policy access requires a company role")
    try:
        db = get_database()
    except (MongoUnavailableError, PyMongoError) as exc:
        raise HTTPException(status_code=503, detail="Policy database is unavailable") from exc
    return principal, db


@router.get("")
def list_policies(request: Request) -> dict:
    principal, db = _principal_and_db(request)
    organization_id = principal["organization_id"]
    active = db.financial_policies.find_one(
        {"organization_id": organization_id, "active": True},
        {"_id": 0},
        sort=[("version", -1)],
    )
    if active:
        rules = active["rules"]
        version = active["version"]
    else:
        rules = [
            {**template, "enabled": template.get("enabled", False), "rule_id": template["rule_id"]}
            for template in TEMPLATES
        ]
        version = 0
    return {
        "organization_id": organization_id,
        "version": version,
        "rules": rules,
        "status": "configured" if version else "not_configured",
    }


@router.put("")
def update_policies(payload: PolicyUpdateRequest, request: Request) -> dict:
    principal, db = _principal_and_db(request)
    if principal["role"] != "company_admin":
        raise HTTPException(status_code=403, detail="Only company administrators may change policies")
    organization_id = principal["organization_id"]
    allowed = {template["rule_id"] for template in TEMPLATES}
    ids = [rule.rule_id for rule in payload.rules]
    if len(ids) != len(set(ids)) or any(rule_id not in allowed for rule_id in ids):
        raise HTTPException(status_code=422, detail="Policy contains an unknown or duplicate rule")
    current = db.financial_policies.find_one(
        {"organization_id": organization_id},
        sort=[("version", -1)],
    )
    version = int(current["version"]) + 1 if current else 1
    now = datetime.now(timezone.utc)
    rules_by_id = {
        rule.rule_id: rule.model_dump()
        for rule in payload.rules
    }
    rules = []
    for template in TEMPLATES:
        if template["rule_id"] in rules_by_id:
            rules.append({**template, **rules_by_id[template["rule_id"]]})
        else:
            rules.append({**template, "enabled": False})
    db.financial_policies.update_many(
        {"organization_id": organization_id, "active": True},
        {"$set": {"active": False}},
    )
    db.financial_policies.insert_one({
        "organization_id": organization_id,
        "version": version,
        "active": True,
        "rules": rules,
        "change_reason": payload.change_reason,
        "created_by": principal["user_id"],
        "created_at": now,
    })
    db.audit_logs.insert_one({
        "organization_id": organization_id,
        "actor_user_id": principal["user_id"],
        "action": "financial_policy.updated",
        "policy_version": version,
        "created_at": now,
    })
    return {"organization_id": organization_id, "version": version, "rules": rules, "status": "configured"}


@router.post("/test")
def test_policy(payload: PolicyTestRequest, request: Request) -> dict:
    principal, db = _principal_and_db(request)
    organization_id = principal["organization_id"]
    active = db.financial_policies.find_one(
        {"organization_id": organization_id, "active": True},
        {"_id": 0},
    )
    if not active:
        return {"status": "not_configured", "rule_id": payload.rule_id, "organization_id": organization_id}
    rule = next((item for item in active["rules"] if item["rule_id"] == payload.rule_id), None)
    if not rule:
        return {"status": "not_configured", "rule_id": payload.rule_id, "organization_id": organization_id}
    if not rule.get("enabled"):
        return {"status": "disabled", "rule_id": payload.rule_id, "organization_id": organization_id}
    threshold = rule.get("threshold")
    tolerance = rule.get("tolerance")
    expected = threshold if threshold is not None else tolerance
    if expected is None:
        return {"status": "not_configured", "rule_id": payload.rule_id, "organization_id": organization_id}
    violated = payload.actual_value > expected
    return {
        "organization_id": organization_id,
        "rule_id": payload.rule_id,
        "rule_version": active["version"],
        "rule_name": rule["name"],
        "actual_value": payload.actual_value,
        "expected_threshold": expected,
        "risk_severity": rule["severity"],
        "status": "violated" if violated else "passed",
        "explanation": f"Actual value {payload.actual_value} is {'above' if violated else 'not above'} the configured threshold {expected}.",
        "detection_timestamp": datetime.now(timezone.utc).isoformat(),
    }
