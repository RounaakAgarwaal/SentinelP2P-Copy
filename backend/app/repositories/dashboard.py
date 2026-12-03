"""Read-only adapters for existing SentinelP2P dashboard artifacts."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any
from pymongo.errors import PyMongoError
from src.persistence.mongodb import MongoUnavailableError, get_database


@dataclass(frozen=True)
class CsvTable:
    available: bool
    rows: list[dict[str, str | None]]
    columns: tuple[str, ...]
    reason: str | None = None
    missing_columns: tuple[str, ...] = ()
    modified_at: str | None = None


@dataclass(frozen=True)
class InvestigationData:
    available: bool
    rows: list[dict[str, Any]]
    reason: str | None = None


@lru_cache(maxsize=32)
def _read_csv_cached(path_string: str, modified_ns: int, file_size: int) -> tuple[tuple[str, ...], tuple[dict[str, str | None], ...]]:
    del modified_ns, file_size  # included in the cache key to invalidate on file replacement
    with Path(path_string).open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        columns = tuple(reader.fieldnames or ())
        rows = tuple({key: value for key, value in row.items() if key is not None} for row in reader)
    return columns, rows


class DashboardRepository:
    """Reads committed CSV artifacts and MongoDB investigation records."""

    def __init__(self, data_dir: str | Path, investigation_db: str | Path | None = None) -> None:
        self.data_dir = Path(data_dir)
        self.investigation_db = Path(investigation_db) if investigation_db is not None else None

    def csv_table(self, filename: str, *, required_columns: set[str] | None = None) -> CsvTable:
        path = self.data_dir / filename
        if not path.is_file():
            return CsvTable(False, [], (), reason="file_missing")
        try:
            stat = path.stat()
            columns, cached_rows = _read_csv_cached(str(path.resolve()), stat.st_mtime_ns, stat.st_size)
            missing = tuple(sorted((required_columns or set()) - set(columns)))
            modified_at = datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(timespec="seconds")
            if missing:
                return CsvTable(False, [], columns, reason="missing_required_columns", missing_columns=missing, modified_at=modified_at)
            # Hand out fresh row dicts so service aggregation cannot mutate cached source data.
            return CsvTable(True, [dict(row) for row in cached_rows], columns, modified_at=modified_at)
        except (OSError, csv.Error, UnicodeError):
            return CsvTable(False, [], (), reason="file_unreadable")

    def dashboard_table(self) -> CsvTable:
        return self.csv_table("dashboard_data.csv", required_columns={"invoice_id"})

    def vendors_table(self) -> CsvTable:
        return self.csv_table("vendors.csv", required_columns={"vendor_id", "vendor_name"})

    def purchase_orders_table(self) -> CsvTable:
        return self.csv_table("purchase_orders.csv", required_columns={"po_id", "vendor_id"})

    def audit_log_table(self) -> CsvTable:
        return self.csv_table("audit_log.csv", required_columns={"time", "invoice_id", "vendor_id", "decision"})

    def investigations(self, *, limit: int = 100) -> InvestigationData:
        try:
            rows = get_database(self.investigation_db).investigations.find(
                {}, {"_id": 0, "investigation_id": 1, "vendor_id": 1, "invoice_id": 1,
                     "status": 1, "created_at": 1, "completed_at": 1}
            ).sort("created_at", -1).limit(max(1, min(limit, 1000)))
            return InvestigationData(True, [dict(row) for row in rows])
        except (MongoUnavailableError, PyMongoError):
            return InvestigationData(False, [], "database_unavailable")

    def freshness(self, tables: list[CsvTable]) -> str | None:
        timestamps = [table.modified_at for table in tables if table.modified_at]
        if not timestamps:
            return None
        return max(timestamps)
