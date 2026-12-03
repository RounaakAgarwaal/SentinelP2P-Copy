"""MongoDB persistence for investigations and their evidence records."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.persistence.mongodb import get_database


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def initialize_database(db_path: str | Path) -> None:
    """Ensure indexes for the configured Mongo database (legacy arg kept compatible)."""
    get_database(db_path)


def _public(record: dict[str, Any] | None) -> dict[str, Any] | None:
    if record is None:
        return None
    result = dict(record)
    result.pop("_id", None)
    if "evidence_id" in result:
        result.setdefault("source_url", None)
        result.setdefault("retrieved_at", None)
    return result


def create_investigation(db_path: str | Path, vendor_id: str, invoice_id: str | None = None,
                         status: str = "open") -> dict[str, Any]:
    if not vendor_id or not vendor_id.strip():
        raise ValueError("vendor_id must be a non-empty string")
    db = get_database(db_path)
    record = {"investigation_id": str(uuid.uuid4()), "vendor_id": vendor_id.strip(),
              "invoice_id": invoice_id.strip() if invoice_id and invoice_id.strip() else None,
              "status": status, "created_at": _now(), "completed_at": None}
    record["_id"] = record["investigation_id"]
    db.investigations.insert_one(record)
    return _public(record)  # type: ignore[return-value]


def get_investigation(db_path: str | Path, investigation_id: str) -> dict[str, Any] | None:
    return _public(get_database(db_path).investigations.find_one({"investigation_id": investigation_id}))


def list_investigations(db_path: str | Path, vendor_id: str | None = None) -> list[dict[str, Any]]:
    query = {"vendor_id": vendor_id} if vendor_id is not None else {}
    rows = get_database(db_path).investigations.find(query).sort("created_at", 1)
    return [_public(row) for row in rows]  # type: ignore[misc]


def update_investigation(db_path: str | Path, investigation_id: str, *, status: str | None = None,
                         invoice_id: str | None = None, completed_at: str | None = None) -> dict[str, Any] | None:
    updates: dict[str, Any] = {}
    if status is not None:
        updates["status"] = status
        updates["completed_at"] = (completed_at or _now()) if status.lower() in {"completed", "failed", "cancelled"} else completed_at
    elif completed_at is not None:
        updates["completed_at"] = completed_at
    if invoice_id is not None:
        updates["invoice_id"] = invoice_id.strip() or None
    if updates:
        get_database(db_path).investigations.update_one({"investigation_id": investigation_id}, {"$set": updates})
    return get_investigation(db_path, investigation_id)


def delete_investigation(db_path: str | Path, investigation_id: str) -> bool:
    db = get_database(db_path)
    result = db.investigations.delete_one({"investigation_id": investigation_id})
    if result.deleted_count:
        db.evidence.delete_many({"investigation_id": investigation_id})
    return result.deleted_count > 0


def create_evidence(db_path: str | Path, *, investigation_id: str, check_type: str, finding: str,
                    matched_entity: dict[str, Any] | None, verification_status: str, source_type: str,
                    created_at: str | None = None, source_url: str | None = None,
                    retrieved_at: str | None = None) -> dict[str, Any]:
    db = get_database(db_path)
    if db.investigations.find_one({"investigation_id": investigation_id}, {"_id": 1}) is None:
        raise ValueError("investigation_id does not exist")
    record = {"evidence_id": str(uuid.uuid4()), "investigation_id": investigation_id,
              "check_type": check_type, "finding": finding, "matched_entity": matched_entity,
              "verification_status": verification_status, "source_type": source_type,
              "created_at": created_at or _now(), "source_url": source_url, "retrieved_at": retrieved_at}
    record["_id"] = record["evidence_id"]
    db.evidence.insert_one(record)
    return _public(record)  # type: ignore[return-value]


def get_evidence(db_path: str | Path, evidence_id: str) -> dict[str, Any] | None:
    return _public(get_database(db_path).evidence.find_one({"evidence_id": evidence_id}))


def list_evidence(db_path: str | Path, investigation_id: str) -> list[dict[str, Any]]:
    rows = get_database(db_path).evidence.find({"investigation_id": investigation_id}).sort([("created_at", 1), ("evidence_id", 1)])
    return [_public(row) for row in rows]  # type: ignore[misc]


def delete_evidence(db_path: str | Path, evidence_id: str) -> bool:
    return get_database(db_path).evidence.delete_one({"evidence_id": evidence_id}).deleted_count > 0
