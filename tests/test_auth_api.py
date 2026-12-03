from __future__ import annotations

import importlib.util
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
        self.assertEqual(response.json(), {"authenticated": True, "username": self.username})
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


if __name__ == "__main__":
    unittest.main()
