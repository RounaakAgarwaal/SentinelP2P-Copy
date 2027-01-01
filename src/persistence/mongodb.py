"""Shared MongoDB connection and collection helpers."""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env", override=False)

DEFAULT_URI = "mongodb://127.0.0.1:27017"
DEFAULT_DATABASE = "sentinelp2p"
_client: Any | None = None
_client_lock = threading.Lock()


class MongoUnavailableError(RuntimeError):
    """MongoDB is not reachable or its driver is unavailable."""


def mongo_uri() -> str:
    return os.getenv("MONGODB_URI", DEFAULT_URI)


def mongo_database_name() -> str:
    return os.getenv("MONGODB_DATABASE", DEFAULT_DATABASE)


def get_mongo_client() -> Any:
    global _client
    if _client is None:
        with _client_lock:
            if _client is None:
                try:
                    from pymongo import MongoClient
                except ImportError as exc:
                    raise MongoUnavailableError("pymongo is not installed") from exc
                try:
                    _client = MongoClient(mongo_uri(), serverSelectionTimeoutMS=2500,
                                          connectTimeoutMS=2500, appname="SentinelP2P")
                except Exception as exc:
                    raise MongoUnavailableError("MongoDB client could not be initialized") from exc
    return _client


def ping_mongodb() -> bool:
    try:
        get_mongo_client().admin.command("ping")
        return True
    except Exception as exc:
        if isinstance(exc, MongoUnavailableError):
            raise
        raise MongoUnavailableError("MongoDB is unavailable") from exc


def database_name_for_hint(database_hint: str | Path | None = None) -> str:
    """Resolve every legacy path hint to the one configured Mongo database.

    ``db_path`` remains accepted by existing public service signatures so callers do
    not break, but it no longer selects or creates a second persistence database.
    """
    del database_hint
    return mongo_database_name()


def get_database(database_hint: str | Path | None = None) -> Any:
    try:
        db = get_mongo_client()[database_name_for_hint(database_hint)]
        ensure_indexes(db)
        return db
    except MongoUnavailableError:
        raise
    except Exception as exc:
        raise MongoUnavailableError("MongoDB database is unavailable") from exc


def ensure_indexes(db: Any) -> None:
    """Create stable-ID and common relationship/query indexes idempotently."""
    indexes = {
        "organizations": [("organization_id", True), ("name", False), ("active", False)],
        "users": [("user_id", True), ("business_email", True), ("organization_id", False), ("active", False)],
        "audit_logs": [("organization_id", False), ("actor_user_id", False), ("created_at", False)],
        "financial_policies": [("organization_id", False), ("version", False), ("active", False)],
        "tenant_records": [("organization_id", False), ("dataset", False), ("import_key", True)],
        "tenant_imports": [("organization_id", False), ("dataset", False), ("created_at", False)],
        "investigations": [("investigation_id", True), ("vendor_id", False), ("invoice_id", False), ("status", False), ("created_at", False)],
        "evidence": [("evidence_id", True), ("investigation_id", False), ("created_at", False)],
        "invoice_uploads": [("upload_id", True), ("sha256", True), ("generated_filename", True), ("uploaded_at", False), ("extraction_status", False)],
        "invoice_upload_pages": [("page_id", True), ("upload_id", False), ("page_number", False)],
    }
    for collection, fields in indexes.items():
        for field, unique in fields:
            db[collection].create_index(field, unique=unique, name=f"idx_{field}_{'u' if unique else 'q'}")
    db.password_reset_tokens.create_index(
        "token_hash",
        unique=True,
        name="idx_password_reset_token_hash_u",
    )
    db.password_reset_tokens.create_index(
        "expires_at",
        expireAfterSeconds=0,
        name="idx_password_reset_expiry_ttl",
    )


def reset_mongo_client_for_tests() -> None:
    global _client
    if _client is not None:
        try:
            _client.close()
        except Exception:
            pass
    _client = None
