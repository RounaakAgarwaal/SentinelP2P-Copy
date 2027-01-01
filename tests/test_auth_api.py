from __future__ import annotations

import importlib.util
import hashlib
import secrets
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

_MODULES_OK = all(importlib.util.find_spec(name) for name in ("fastapi", "httpx", "jwt", "argon2"))
if _MODULES_OK:
    from argon2 import PasswordHasher
    from fastapi.testclient import TestClient

    from app import main as main_module
    from app.api.routes import auth as auth_routes
    from app.api.routes import vendors as vendor_routes
    from app.services import auth as auth_service


@unittest.skipUnless(_MODULES_OK, "FastAPI, httpx, PyJWT, and argon2-cffi are required")
class AuthenticationApiTests(unittest.TestCase):
    def setUp(self) -> None:
        with auth_service._password_attempts_lock:
            auth_service._password_attempts.clear()
        self.secret = "test-only-secret-with-enough-entropy-123456789"
        self.username = "test-admin"
        self.password = "test-password"
        self.config = SimpleNamespace(
            jwt_secret=self.secret,
            admin_username=self.username,
            admin_password_hash=PasswordHasher().hash(self.password),
            auth_token_ttl_minutes=30,
            auth_cookie_name="sentinel_access_token",
            auth_cookie_samesite="lax",
            auth_cookie_secure=False,
            password_reset_token_ttl_minutes=30,
            password_reset_base_url="http://127.0.0.1:8000",
            smtp_host="smtp.example.test",
            smtp_port=587,
            smtp_username="mailer",
            smtp_password="test-mail-password",
            smtp_from_email="sentinel@example.test",
            smtp_starttls=True,
        )
        self.patches = [
            patch.object(auth_service, "settings", self.config),
            patch.object(auth_routes, "settings", self.config),
            patch.object(main_module, "settings", self.config),
        ]
        for patcher in self.patches:
            patcher.start()
        self.client = TestClient(main_module.app)

    def tearDown(self) -> None:
        for patcher in reversed(self.patches):
            patcher.stop()

    def test_login_sets_http_only_cookie_and_does_not_expose_hash_or_token(self) -> None:
        response = self.client.post("/api/auth/login", json={"username": self.username, "password": self.password})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {
            "authenticated": True,
            "username": self.username,
            "role": "platform_admin",
        })
        cookie = response.headers["set-cookie"].lower()
        self.assertIn("httponly", cookie)
        self.assertIn("samesite=lax", cookie)
        self.assertNotIn(self.config.admin_password_hash, response.text)
        self.assertNotIn("token", response.json())

    def test_incorrect_and_missing_credentials_are_rejected(self) -> None:
        bad = self.client.post("/api/auth/login", json={"username": self.username, "password": "incorrect"})
        missing = self.client.post("/api/auth/login", json={"username": self.username})
        self.assertEqual(bad.status_code, 401)
        self.assertEqual(missing.status_code, 422)

    def test_protected_application_endpoint_requires_valid_cookie(self) -> None:
        unauthenticated = self.client.get("/api/vendors")
        self.assertEqual(unauthenticated.status_code, 401)

        response_shape = {
            "available": True, "items": [], "total": 0, "limit": 25, "offset": 0,
            "available_categories": [], "available_signals": [], "sources": {},
            "invoice_metrics_available": True,
        }
        with patch.object(vendor_routes, "_service") as service_factory:
            service_factory.return_value.list_vendors.return_value = response_shape
            self.client.post("/api/auth/login", json={"username": self.username, "password": self.password})
            authorized = self.client.get("/api/vendors")
        self.assertEqual(authorized.status_code, 200)

    def test_invalid_and_expired_tokens_are_rejected(self) -> None:
        self.client.cookies.set(self.config.auth_cookie_name, "not-a-jwt")
        invalid = self.client.get("/api/auth/me")
        self.assertEqual(invalid.status_code, 401)

        expired = auth_service.create_access_token(
            self.username, now=datetime.now(timezone.utc) - timedelta(hours=2)
        )
        self.client.cookies.set(self.config.auth_cookie_name, expired)
        response = self.client.get("/api/auth/me")
        self.assertEqual(response.status_code, 401)

    def test_logout_clears_cookie_and_subsequent_protected_request_is_unauthorized(self) -> None:
        self.client.post("/api/auth/login", json={"username": self.username, "password": self.password})
        self.assertEqual(self.client.get("/api/auth/me").status_code, 200)
        logout = self.client.post("/api/auth/logout")
        self.assertEqual(logout.status_code, 200)
        self.assertIn("max-age=0", logout.headers.get("set-cookie", "").lower())
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)

    def test_health_remains_public(self) -> None:
        self.assertEqual(self.client.get("/api/health").status_code, 200)

    def test_company_registration_login_and_duplicate_email(self) -> None:
        try:
            from mongomock import MongoClient
        except ImportError:
            self.skipTest("mongomock is required")

        db = MongoClient().sentinelp2p
        with patch.object(auth_routes, "get_database", return_value=db), \
             patch.object(main_module, "get_database", return_value=db):
            first = self.client.post("/api/auth/register", json={
                "company_name": "Company A",
                "administrator_name": "Admin A",
                "business_email": "admin@companya.example",
                "password": "StrongPassword-A123",
                "password_confirmation": "StrongPassword-A123",
            })
            self.assertEqual(first.status_code, 201)
            first_json = first.json()
            self.assertEqual(first_json["role"], "company_admin")
            self.assertTrue(first_json["organization_id"].startswith("org-"))

            duplicate = self.client.post("/api/auth/register", json={
                "company_name": "Company B",
                "administrator_name": "Admin B",
                "business_email": "admin@companya.example",
                "password": "StrongPassword-B123",
                "password_confirmation": "StrongPassword-B123",
            })
            self.assertEqual(duplicate.status_code, 409)

            self.client.post("/api/auth/logout")
            login = self.client.post("/api/auth/login", json={
                "email": "admin@companya.example",
                "password": "StrongPassword-A123",
            })
            self.assertEqual(login.status_code, 200)
            me = self.client.get("/api/auth/me")
            self.assertEqual(me.status_code, 200)
            self.assertEqual(me.json()["organization_id"], first_json["organization_id"])

            demo_access = self.client.get("/api/vendors")
            self.assertEqual(demo_access.status_code, 403)

    def test_company_password_reset_is_single_use_and_revokes_existing_sessions(self) -> None:
        try:
            from mongomock import MongoClient
        except ImportError:
            self.skipTest("mongomock is required")

        db = MongoClient().sentinelp2p
        with patch.object(auth_routes, "get_database", return_value=db), \
             patch.object(main_module, "get_database", return_value=db), \
             patch.object(auth_routes, "_send_password_reset_email") as send_email:
            registered = self.client.post("/api/auth/register", json={
                "company_name": "Recovery Company",
                "administrator_name": "Recovery Admin",
                "business_email": "recovery@example.test",
                "password": "Original-Password-123",
                "password_confirmation": "Original-Password-123",
            })
            self.assertEqual(registered.status_code, 201)
            previous_session = self.client.cookies.get(self.config.auth_cookie_name)

            unknown = self.client.post("/api/auth/password-reset/request", json={
                "email": "unknown@example.test",
            })
            requested = self.client.post("/api/auth/password-reset/request", json={
                "email": "recovery@example.test",
            })
            self.assertEqual(unknown.status_code, 200)
            self.assertEqual(requested.status_code, 200)
            self.assertEqual(unknown.json(), requested.json())
            send_email.assert_called_once()
            reset_token = send_email.call_args.args[1]
            stored_token = db.password_reset_tokens.find_one({})
            self.assertNotEqual(stored_token["token_hash"], reset_token)

            reset = self.client.post("/api/auth/password-reset/confirm", json={
                "token": reset_token,
                "password": "New-Password-45678",
                "password_confirmation": "New-Password-45678",
            })
            self.assertEqual(reset.status_code, 200)
            self.assertEqual(db.password_reset_tokens.count_documents({}), 0)

            self.client.cookies.set(self.config.auth_cookie_name, previous_session)
            self.assertEqual(self.client.get("/api/auth/me").status_code, 401)
            self.assertEqual(self.client.post("/api/auth/password-reset/confirm", json={
                "token": reset_token,
                "password": "Another-Password-987",
                "password_confirmation": "Another-Password-987",
            }).status_code, 400)
            expired_token = secrets.token_urlsafe(32)
            db.password_reset_tokens.insert_one({
                "token_hash": hashlib.sha256(expired_token.encode("utf-8")).hexdigest(),
                "user_id": "usr-recovery",
                "organization_id": registered.json()["organization_id"],
                "expires_at": datetime.now(timezone.utc) - timedelta(seconds=1),
            })
            expired = self.client.post("/api/auth/password-reset/confirm", json={
                "token": expired_token,
                "password": "Another-Password-987",
                "password_confirmation": "Another-Password-987",
            })
            self.assertEqual(expired.status_code, 400)

            old_login = self.client.post("/api/auth/login", json={
                "email": "recovery@example.test",
                "password": "Original-Password-123",
            })
            new_login = self.client.post("/api/auth/login", json={
                "email": "recovery@example.test",
                "password": "New-Password-45678",
            })
            self.assertEqual(old_login.status_code, 401)
            self.assertEqual(new_login.status_code, 200)

    def test_two_companies_receive_isolated_policies_and_data(self) -> None:
        try:
            from mongomock import MongoClient
        except ImportError:
            self.skipTest("mongomock is required")
        db = MongoClient().sentinelp2p
        from app.api.routes import policies as policy_routes
        from app.api.routes import data as data_routes

        with patch.object(auth_routes, "get_database", return_value=db), \
             patch.object(policy_routes, "get_database", return_value=db), \
             patch.object(data_routes, "get_database", return_value=db), \
             patch.object(main_module, "get_database", return_value=db):
            company_a = self.client.post("/api/auth/register", json={
                "company_name": "Company A",
                "administrator_name": "Admin A",
                "business_email": "a@example.com",
                "password": "StrongPassword-A123",
                "password_confirmation": "StrongPassword-A123",
            })
            self.assertEqual(company_a.status_code, 201)
            organization_a = company_a.json()["organization_id"]
            csrf = self.client.cookies.get("sentinel_csrf")

            policy_a = self.client.put(
                "/api/policies",
                json={
                    "rules": [{
                        "rule_id": "maximum_transaction_amount",
                        "enabled": True,
                        "threshold": 50000,
                        "severity": "high",
                        "currency": "INR",
                    }],
                    "change_reason": "Set Company A transaction limit",
                },
                headers={"X-CSRF-Token": csrf},
            )
            self.assertEqual(policy_a.status_code, 200)

            company_b = self.client.post("/api/auth/register", json={
                "company_name": "Company B",
                "administrator_name": "Admin B",
                "business_email": "b@example.com",
                "password": "StrongPassword-B123",
                "password_confirmation": "StrongPassword-B123",
            })
            self.assertEqual(company_b.status_code, 201)
            organization_b = company_b.json()["organization_id"]
            self.assertNotEqual(organization_a, organization_b)

            policies_b = self.client.get("/api/policies")
            self.assertEqual(policies_b.status_code, 200)
            limit_b = next(
                rule for rule in policies_b.json()["rules"]
                if rule["rule_id"] == "maximum_transaction_amount"
            )
            self.assertIsNone(limit_b["threshold"])
            self.assertEqual(policies_b.json()["organization_id"], organization_b)

            test_b = self.client.post(
                "/api/policies/test",
                json={"rule_id": "maximum_transaction_amount", "actual_value": 75000},
                headers={"X-CSRF-Token": self.client.cookies.get("sentinel_csrf")},
            )
            self.assertEqual(test_b.status_code, 200)
            self.assertEqual(test_b.json()["status"], "not_configured")

    def test_platform_admin_console_is_role_protected_and_lists_record_counts(self) -> None:
        try:
            from mongomock import MongoClient
        except ImportError:
            self.skipTest("mongomock is required")
        from app.api.routes import platform_admin as platform_routes
        db = MongoClient().sentinelp2p
        db.organizations.insert_one({
            "organization_id": "org-demo-abc",
            "name": "ABC Demo Company (Synthetic)",
            "active": True,
            "synthetic": True,
        })
        db.tenant_records.insert_many([
            {"organization_id": "org-demo-abc", "dataset": "invoices", "import_key": "i1", "row": {"invoice_id": "ABC-INV-1"}},
            {"organization_id": "org-demo-abc", "dataset": "invoices", "import_key": "i2", "row": {"invoice_id": "ABC-INV-2"}},
        ])
        with patch.object(platform_routes, "get_database", return_value=db), \
             patch.object(auth_routes, "get_database", return_value=db), \
             patch.object(main_module, "get_database", return_value=db):
            self.client.post("/api/auth/login", json={"username": self.username, "password": self.password})
            listed = self.client.get("/api/platform/companies")
            self.assertEqual(listed.status_code, 200)
            company = listed.json()["companies"][0]
            self.assertEqual(company["record_counts"]["invoices"], 2)

            records = self.client.get(
                "/api/platform/companies/org-demo-abc/records?dataset=invoices&limit=1"
            )
            self.assertEqual(records.status_code, 200)
            self.assertEqual(records.json()["total"], 2)
            self.assertEqual(len(records.json()["records"]), 1)

            self.client.post("/api/auth/logout")
            self.client.post("/api/auth/register", json={
                "company_name": "Company A",
                "administrator_name": "Admin A",
                "business_email": "admin@platform-test.example",
                "password": "StrongPassword-A123",
                "password_confirmation": "StrongPassword-A123",
            })
            denied = self.client.get("/api/platform/companies")
            self.assertEqual(denied.status_code, 403)

    def test_platform_admin_can_deactivate_company_and_revoke_existing_sessions(self) -> None:
        try:
            from mongomock import MongoClient
        except ImportError:
            self.skipTest("mongomock is required")
        from app.api.routes import platform_admin as platform_routes
        from app.api.routes import tenant as tenant_routes

        db = MongoClient().sentinelp2p
        db.organizations.insert_one({
            "organization_id": "org-revokable",
            "name": "Revokable Company",
            "active": True,
        })
        db.users.insert_one({
            "user_id": "user-revokable",
            "organization_id": "org-revokable",
            "business_email": "user@revokable.example",
            "display_name": "Company User",
            "role": "company_admin",
            "active": True,
        })

        with patch.object(platform_routes, "get_database", return_value=db), \
             patch.object(tenant_routes, "get_database", return_value=db), \
             patch.object(main_module, "get_database", return_value=db):
            company_client = TestClient(main_module.app)
            company_client.cookies.set(
                self.config.auth_cookie_name,
                auth_service.create_access_token(
                    "Company User",
                    role="company_admin",
                    organization_id="org-revokable",
                    user_id="user-revokable",
                ),
            )
            self.assertEqual(company_client.get("/api/tenant/dashboard/summary").status_code, 200)

            self.client.post("/api/auth/login", json={"username": self.username, "password": self.password})
            result = self.client.put(
                "/api/platform/companies/org-revokable/status",
                json={"active": False, "reason": "Security review requested suspension"},
                headers={"X-CSRF-Token": self.client.cookies.get("sentinel_csrf")},
            )
            self.assertEqual(result.status_code, 200)
            self.assertFalse(result.json()["active"])

            blocked = company_client.get("/api/tenant/dashboard/summary")
            self.assertEqual(blocked.status_code, 401)
            self.assertEqual(db.tenant_records.count_documents({"organization_id": "org-revokable"}), 0)
            self.assertEqual(
                db.audit_logs.count_documents({
                    "organization_id": "org-revokable",
                    "action": "platform.company.deactivated",
                }),
                1,
            )


if __name__ == "__main__":
    unittest.main()
