"""Seed a clearly synthetic, linked company dataset without changing source CSVs."""

from __future__ import annotations

import argparse
import csv
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from pymongo import ReplaceOne

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.persistence.mongodb import get_database


ORGANIZATION_ID = "org-demo-abc"
COMPANY_NAME = "ABC Demo Company (Synthetic)"
BATCH_SIZE = 2000


def _read_invoice_samples() -> tuple[list[float], list[str]]:
    with (ROOT / "data" / "invoices.csv").open(newline="", encoding="utf-8-sig") as handle:
        rows = list(csv.DictReader(handle))
    amounts = []
    categories = []
    for row in rows:
        try:
            amounts.append(max(1.0, float(row["amount"])))
        except (KeyError, TypeError, ValueError):
            continue
        category = str(row.get("item_category") or "").strip()
        if category and category not in categories:
            categories.append(category)
    if not amounts:
        raise RuntimeError("The existing invoices.csv has no usable amount values")
    return amounts, categories or ["General"]


def _write_dataset(db: Any, dataset: str, rows: list[dict[str, Any]]) -> None:
    collection = db.tenant_records
    for start in range(0, len(rows), BATCH_SIZE):
        batch = rows[start:start + BATCH_SIZE]
        operations = [
            ReplaceOne(
                {"organization_id": ORGANIZATION_ID, "dataset": dataset, "import_key": row["import_key"]},
                row,
                upsert=True,
            )
            for row in batch
        ]
        collection.bulk_write(operations, ordered=False)
        print(f"{dataset}: {min(start + len(batch), len(rows)):,}/{len(rows):,}")


def seed(invoice_count: int) -> dict[str, int]:
    if invoice_count < 1:
        raise ValueError("invoice_count must be positive")

    db = get_database()
    existing = db.organizations.find_one({"organization_id": ORGANIZATION_ID})
    if existing and not existing.get("synthetic"):
        raise RuntimeError("Refusing to overwrite an existing non-synthetic organization")
    now = datetime.now(timezone.utc)
    db.organizations.update_one(
        {"organization_id": ORGANIZATION_ID},
        {"$set": {
            "organization_id": ORGANIZATION_ID,
            "name": COMPANY_NAME,
            "active": True,
            "synthetic": True,
            "created_at": existing.get("created_at", now) if existing else now,
        }},
        upsert=True,
    )

    rng = random.Random(20261210)
    amounts, categories = _read_invoice_samples()
    employee_count = max(100, min(2000, invoice_count // 100))
    vendor_count = max(50, min(5000, invoice_count // 50))
    date_start = datetime(2024, 1, 1)

    employees = []
    for index in range(employee_count):
        employee_id = f"ABC-EMP-{index + 1:06d}"
        employees.append({
            "employee_id": employee_id,
            "name": f"Synthetic Employee {index + 1:06d}",
            "email": f"employee{index + 1:06d}@abc-demo.example.invalid",
            "phone": f"555-{index % 10000:04d}",
            "department": ("Finance", "Procurement", "Operations", "Technology")[index % 4],
            "role": ("Analyst", "Buyer", "Approver", "Manager")[index % 4],
            "join_date": (date_start + timedelta(days=index % 900)).date().isoformat(),
        })
    _write_dataset(db, "employees", [
        {"organization_id": ORGANIZATION_ID, "dataset": "employees",
         "import_key": f"{ORGANIZATION_ID}:employees:{row['employee_id']}",
         "row": row, "synthetic": True, "imported_at": now}
        for row in employees
    ])

    vendors = []
    for index in range(vendor_count):
        vendor_id = f"ABC-VEN-{index + 1:06d}"
        vendors.append({
            "vendor_id": vendor_id,
            "vendor_name": f"ABC Synthetic Supplier {index + 1:06d}",
            "email": f"vendor{index + 1:06d}@supplier-demo.example.invalid",
            "phone": f"555-{index % 10000:04d}",
            "address": f"Synthetic District {index % 100 + 1}, Example City",
            "bank_account": f"SYNTHETIC-NOT-REAL-{index + 1:06d}",
            "registration_number": f"DEMO-REG-{index + 1:06d}",
            "vendor_category": categories[index % len(categories)],
            "onboarding_date": (date_start + timedelta(days=index % 700)).date().isoformat(),
            "has_contract": True,
            "created_by_employee_id": employees[index % employee_count]["employee_id"],
        })
    _write_dataset(db, "vendors", [
        {"organization_id": ORGANIZATION_ID, "dataset": "vendors",
         "import_key": f"{ORGANIZATION_ID}:vendors:{row['vendor_id']}",
         "row": row, "synthetic": True, "imported_at": now}
        for row in vendors
    ])

    contracts = []
    for index, vendor in enumerate(vendors):
        contract_id = f"ABC-CON-{index + 1:06d}"
        rate = round(amounts[index % len(amounts)] * rng.uniform(0.9, 1.15), 2)
        contracts.append({
            "contract_id": contract_id,
            "vendor_id": vendor["vendor_id"],
            "contract_text": f"Synthetic sample contract {contract_id}; no legal terms.",
            "agreed_rate": rate,
            "start_date": (date_start + timedelta(days=index % 700)).date().isoformat(),
            "end_date": (date_start + timedelta(days=1200 + index % 700)).date().isoformat(),
        })
    _write_dataset(db, "contracts", [
        {"organization_id": ORGANIZATION_ID, "dataset": "contracts",
         "import_key": f"{ORGANIZATION_ID}:contracts:{row['contract_id']}",
         "row": row, "synthetic": True, "imported_at": now}
        for row in contracts
    ])

    # One linked purchase order and invoice per generated invoice row.
    purchase_orders = []
    invoices = []
    for index in range(invoice_count):
        sequence = index + 1
        po_id = f"ABC-PO-{sequence:09d}"
        invoice_id = f"ABC-INV-{sequence:09d}"
        vendor = vendors[index % vendor_count]
        employee = employees[index % employee_count]["employee_id"]
        approver = employees[(index + 1) % employee_count]["employee_id"]
        amount = round(amounts[index % len(amounts)] * rng.uniform(0.85, 1.2), 2)
        day = date_start + timedelta(days=rng.randrange(900))
        category = categories[index % len(categories)]
        date_value = day.date().isoformat()
        purchase_orders.append({
            "po_id": po_id,
            "vendor_id": vendor["vendor_id"],
            "amount": amount,
            "item_category": category,
            "date": date_value,
            "created_by_employee_id": employee,
            "approved_by_employee_id": approver,
            "payment_terms": "Net 30",
        })
        invoices.append({
            "invoice_id": invoice_id,
            "vendor_id": vendor["vendor_id"],
            "po_id": po_id,
            "amount": amount,
            "item_category": category,
            "description": f"Synthetic purchase for {category.lower()}",
            "date": date_value,
            "payment_status": ("paid", "pending", "approved")[index % 3],
            "submitted_by_employee_id": employee,
        })
        if len(purchase_orders) >= BATCH_SIZE:
            _write_dataset(db, "purchase_orders", [
                {"organization_id": ORGANIZATION_ID, "dataset": "purchase_orders",
                 "import_key": f"{ORGANIZATION_ID}:purchase_orders:{row['po_id']}",
                 "row": row, "synthetic": True, "imported_at": now}
                for row in purchase_orders
            ])
            _write_dataset(db, "invoices", [
                {"organization_id": ORGANIZATION_ID, "dataset": "invoices",
                 "import_key": f"{ORGANIZATION_ID}:invoices:{row['invoice_id']}",
                 "row": row, "synthetic": True, "imported_at": now}
                for row in invoices
            ])
            purchase_orders.clear()
            invoices.clear()
    if purchase_orders:
        _write_dataset(db, "purchase_orders", [
            {"organization_id": ORGANIZATION_ID, "dataset": "purchase_orders",
             "import_key": f"{ORGANIZATION_ID}:purchase_orders:{row['po_id']}",
             "row": row, "synthetic": True, "imported_at": now}
            for row in purchase_orders
        ])
        _write_dataset(db, "invoices", [
            {"organization_id": ORGANIZATION_ID, "dataset": "invoices",
             "import_key": f"{ORGANIZATION_ID}:invoices:{row['invoice_id']}",
             "row": row, "synthetic": True, "imported_at": now}
            for row in invoices
        ])

    counts = {
        dataset: db.tenant_records.count_documents({
            "organization_id": ORGANIZATION_ID,
            "dataset": dataset,
        })
        for dataset in ("invoices", "vendors", "employees", "purchase_orders", "contracts")
    }
    db.audit_logs.insert_one({
        "organization_id": ORGANIZATION_ID,
        "actor_user_id": "synthetic-seed-script",
        "action": "synthetic_company.seeded",
        "record_counts": counts,
        "created_at": datetime.now(timezone.utc),
    })
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--invoices", type=int, default=100_000, help="invoice and purchase-order rows to seed")
    args = parser.parse_args()
    for name, count in seed(args.invoices).items():
        print(f"{name}: {count:,}")
