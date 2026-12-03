#!/usr/bin/env python3
"""Idempotently copy SentinelP2P persistence tables from SQLite to MongoDB.

SQLite is opened in read-only mode. The script never deletes from either store.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.persistence.mongodb import (  # noqa: E402
    DEFAULT_DATABASE,
    DEFAULT_URI,
    ensure_indexes,
    get_mongo_client,
)


TABLES = {
    "investigations": ("investigations", "investigation_id"),
    "evidence": ("evidence", "evidence_id"),
    "invoice_uploads": ("invoice_uploads", "upload_id"),
    "invoice_upload_pages": ("invoice_upload_pages", None),
}


def _read_only(path: Path) -> sqlite3.Connection:
    encoded_path = quote(path.resolve().as_posix(), safe="/:")
    return sqlite3.connect(f"file:{encoded_path}?mode=ro", uri=True, timeout=5)


def _document(table: str, row: dict[str, Any]) -> dict[str, Any]:
    item = dict(row)
    if table == "invoice_upload_pages":
        item["page_id"] = f"{item['upload_id']}:{int(item['page_number'])}"
        item["_id"] = item["page_id"]
    else:
        key = TABLES[table][1]
        item["_id"] = str(item[key])
    if table == "evidence" and item.get("matched_entity"):
        try:
            item["matched_entity"] = json.loads(item["matched_entity"])
        except (TypeError, json.JSONDecodeError):
            # Preserve malformed historical content verbatim; never silently erase it.
            pass
    return item


def migrate(sqlite_path: Path, uri: str, database_name: str) -> dict[str, dict[str, int]]:
    if not sqlite_path.is_file():
        raise FileNotFoundError(f"SQLite source does not exist: {sqlite_path}")
    client = get_mongo_client()
    owns_client = False
    # get_mongo_client uses environment config; respect explicit CLI settings here.
    if uri != os.getenv("MONGODB_URI", DEFAULT_URI):
        from pymongo import MongoClient
        client = MongoClient(uri, serverSelectionTimeoutMS=5000, appname="SentinelP2P-Migration")
        owns_client = True
    db = client[database_name]
    ensure_indexes(db)
    report: dict[str, dict[str, int]] = {}
    try:
        with _read_only(sqlite_path) as source:
            source.row_factory = sqlite3.Row
            for table, (collection_name, key) in TABLES.items():
                exists = source.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
                rows = [dict(row) for row in source.execute(f'SELECT * FROM "{table}"').fetchall()] if exists else []
                collection = db[collection_name]
                for row in rows:
                    doc = _document(table, row)
                    collection.update_one({"_id": doc["_id"]}, {"$set": doc}, upsert=True)
                source_count = len(rows)
                destination_count = collection.count_documents({})
                records_match = True
                for row in rows:
                    expected = _document(table, row)
                    actual = collection.find_one({"_id": expected["_id"]}) or {}
                    records_match = records_match and all(actual.get(key) == value for key, value in expected.items())
                report[table] = {"source": source_count, "destination": destination_count}
                if not records_match or destination_count < source_count:
                    raise RuntimeError(f"Migration validation failed for {table}")
    finally:
        if owns_client:
            client.close()
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sqlite", type=Path, default=Path(os.getenv(
        "SENTINEL_INVESTIGATION_DB", ROOT / "data" / "investigations.sqlite3",
    )))
    parser.add_argument("--mongo-uri", default=os.getenv("MONGODB_URI", DEFAULT_URI))
    parser.add_argument("--database", default=os.getenv("MONGODB_DATABASE", DEFAULT_DATABASE))
    args = parser.parse_args()
    try:
        report = migrate(args.sqlite, args.mongo_uri, args.database)
    except Exception as exc:
        print(f"Migration failed ({type(exc).__name__}); details omitted to avoid exposing connection information.",
              file=sys.stderr)
        return 1
    print(f"SQLite source: {args.sqlite.resolve()} (opened read-only)")
    print(f"MongoDB destination: {args.mongo_uri}/{args.database}")
    for table, counts in report.items():
        print(f"{table}: source={counts['source']} destination={counts['destination']}")
    print("Migration and ID validation completed. SQLite source was not modified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
