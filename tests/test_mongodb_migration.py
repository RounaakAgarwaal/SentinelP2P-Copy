from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from scripts.migrate_sqlite_to_mongodb import migrate
from src.persistence.mongodb import get_database
from tests.mongo_test_support import use_mongo_test_database


class MongoMigrationTests(unittest.TestCase):
    def setUp(self) -> None:
        use_mongo_test_database()
        self.temp = tempfile.TemporaryDirectory()
        self.source = Path(self.temp.name) / "legacy.sqlite3"
        with sqlite3.connect(self.source) as db:
            db.executescript("""
                CREATE TABLE investigations (investigation_id TEXT, vendor_id TEXT, invoice_id TEXT,
                    status TEXT, created_at TEXT, completed_at TEXT);
                CREATE TABLE evidence (evidence_id TEXT, investigation_id TEXT, check_type TEXT, finding TEXT,
                    matched_entity TEXT, verification_status TEXT, source_type TEXT, created_at TEXT,
                    source_url TEXT, retrieved_at TEXT);
                CREATE TABLE invoice_uploads (upload_id TEXT, original_filename TEXT, generated_filename TEXT,
                    file_type TEXT, file_size INTEGER, sha256 TEXT, uploaded_at TEXT, processing_status TEXT,
                    extraction_status TEXT, structured_extraction_json TEXT);
                CREATE TABLE invoice_upload_pages (upload_id TEXT, page_number INTEGER, extracted_text TEXT);
                INSERT INTO investigations VALUES ('I-1','V-1','INV-1','completed','2026-01-01','2026-01-02');
                INSERT INTO evidence VALUES ('E-1','I-1','registration','Registry text','{"entity_id":"V-1"}',
                    'possible_match','web_search','2026-01-02','https://example.test/source','2026-01-02T00:00:00Z');
                INSERT INTO invoice_uploads VALUES ('U-1','invoice.pdf','opaque.pdf','application/pdf',32,'sha-one',
                    '2026-01-03','staged','completed','{"invoice_number":"INV-1"}');
                INSERT INTO invoice_upload_pages VALUES ('U-1',1,'invoice page text');
            """)
        self.original_bytes = self.source.read_bytes()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_migration_is_idempotent_preserves_fields_relationships_and_source(self) -> None:
        db = get_database(self.source)
        db.investigations.insert_one({"_id": "EXISTING", "investigation_id": "EXISTING", "vendor_id": "V-OLD",
                                     "invoice_id": None, "status": "open", "created_at": "older",
                                     "completed_at": None})
        first = migrate(self.source, "mongodb://127.0.0.1:27017", "sentinelp2p")
        second = migrate(self.source, "mongodb://127.0.0.1:27017", "sentinelp2p")
        self.assertEqual(first, second)
        self.assertEqual(first, {
            "investigations": {"source": 1, "destination": 2},
            "evidence": {"source": 1, "destination": 1},
            "invoice_uploads": {"source": 1, "destination": 1},
            "invoice_upload_pages": {"source": 1, "destination": 1},
        })
        self.assertIsNotNone(db.investigations.find_one({"investigation_id": "EXISTING"}))
        evidence = db.evidence.find_one({"evidence_id": "E-1"})
        self.assertEqual(evidence["investigation_id"], "I-1")
        self.assertEqual(evidence["matched_entity"], {"entity_id": "V-1"})
        self.assertEqual(evidence["source_url"], "https://example.test/source")
        upload = db.invoice_uploads.find_one({"upload_id": "U-1"})
        self.assertEqual(upload["structured_extraction_json"], '{"invoice_number":"INV-1"}')
        page = db.invoice_upload_pages.find_one({"upload_id": "U-1", "page_number": 1})
        self.assertEqual(page["extracted_text"], "invoice page text")
        self.assertEqual(self.source.read_bytes(), self.original_bytes)


if __name__ == "__main__":
    unittest.main()
