from __future__ import annotations

import hmac
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException, Request

from app.core.config import settings

try:
    import jwt
    from argon2 import PasswordHasher
    from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

    _AUTH_LIBRARIES_AVAILABLE = True
    _password_hasher = PasswordHasher()
except ImportError:  # Keep unrelated API imports usable before declared deps are installed.
    jwt = None  # type: ignore[assignment]
    PasswordHasher = None  # type: ignore[assignment,misc]
    InvalidHashError = VerificationError = VerifyMismatchError = Exception  # type: ignore[assignment,misc]
    _AUTH_LIBRARIES_AVAILABLE = False
    _password_hasher = None
_JWT_ALGORITHM = "HS256"
_password_attempts: dict[str, list[float]] = {}
_password_attempts_lock = threading.Lock()


def configuration_ready() -> bool:
    valid_cookie_policy = settings.auth_cookie_samesite in {"lax", "strict", "none"}
    secure_cookie_policy = settings.auth_cookie_samesite != "none" or settings.auth_cookie_secure
    return bool(
        _AUTH_LIBRARIES_AVAILABLE
        and len(settings.jwt_secret) >= 32
        and settings.admin_username
        and settings.admin_password_hash
        and valid_cookie_policy
        and secure_cookie_policy
    )


def verify_admin_credentials(username: str, password: str) -> bool:
    if not configuration_ready() or not hmac.compare_digest(
        username.encode("utf-8"), settings.admin_username.encode("utf-8")
    ):
        return False
    try:
        if _password_hasher is None:
            return False
        return _password_hasher.verify(settings.admin_password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def hash_password(password: str) -> str:
    if not _AUTH_LIBRARIES_AVAILABLE or _password_hasher is None:
        raise RuntimeError("Password hashing is not configured")
    return _password_hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    if not _AUTH_LIBRARIES_AVAILABLE or _password_hasher is None:
        return False
    try:
        return _password_hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def check_rate_limit(key: str, limit: int = 10, window_seconds: int = 60) -> bool:
    now = time.monotonic()
    cutoff = now - window_seconds
    with _password_attempts_lock:
        attempts = [timestamp for timestamp in _password_attempts.get(key, []) if timestamp > cutoff]
        if len(attempts) >= limit:
            _password_attempts[key] = attempts
            return False
        attempts.append(now)
        _password_attempts[key] = attempts
    return True


def create_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def create_access_token(
    username: str,
    now: datetime | None = None,
    *,
    role: str = "platform_admin",
    organization_id: str | None = None,
    user_id: str | None = None,
    auth_version: int = 0,
) -> str:
    if not _AUTH_LIBRARIES_AVAILABLE or len(settings.jwt_secret) < 32:
        raise RuntimeError("JWT authentication is not configured")
    issued_at = now or datetime.now(timezone.utc)
    expires_at = issued_at + timedelta(minutes=settings.auth_token_ttl_minutes)
    payload: dict[str, Any] = {
        "sub": username,
        "role": role,
        "organization_id": organization_id,
        "user_id": user_id,
        "auth_version": auth_version,
        "iat": issued_at,
        "exp": expires_at,
    }
    return jwt.encode(
        payload,
        settings.jwt_secret,
        algorithm=_JWT_ALGORITHM,
    )


def decode_access_token(token: str) -> dict[str, Any]:
    if not _AUTH_LIBRARIES_AVAILABLE or len(settings.jwt_secret) < 32:
        raise HTTPException(status_code=503, detail="Administrator authentication is not configured")
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[_JWT_ALGORITHM])
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(status_code=401, detail="Authentication required") from exc
    except jwt.InvalidTokenError as exc:
        raise HTTPException(status_code=401, detail="Authentication required") from exc
    username = payload.get("sub")
    role = payload.get("role")
    if not isinstance(username, str) or not isinstance(role, str):
        raise HTTPException(status_code=401, detail="Authentication required")
    if role == "platform_admin":
        if not hmac.compare_digest(username.encode("utf-8"), settings.admin_username.encode("utf-8")):
            raise HTTPException(status_code=401, detail="Authentication required")
    return payload


def authenticated_username(request: Request) -> str:
    token = request.cookies.get(settings.auth_cookie_name)
    if not token:
        if not configuration_ready():
            raise HTTPException(status_code=503, detail="Administrator authentication is not configured")
        raise HTTPException(status_code=401, detail="Authentication required")
    return str(decode_access_token(token)["sub"])


def authenticated_principal(request: Request) -> dict[str, Any]:
    token = request.cookies.get(settings.auth_cookie_name)
    if not token:
        raise HTTPException(status_code=401, detail="Authentication required")
    payload = decode_access_token(token)
    role = str(payload.get("role") or "")
    if role == "platform_admin":
        return {"role": role, "organization_id": None, "user_id": None, "username": str(payload["sub"])}
    organization_id = payload.get("organization_id")
    user_id = payload.get("user_id")
    if not organization_id or not user_id:
        raise HTTPException(status_code=401, detail="Authentication required")
    return {
        "role": role,
        "organization_id": str(organization_id),
        "user_id": str(user_id),
        "username": str(payload["sub"]),
    }
