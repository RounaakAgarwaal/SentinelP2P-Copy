import hashlib
import logging
import secrets
import smtplib
import ssl
import uuid
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request, Response, status
from pymongo.errors import PyMongoError

from app.core.config import settings
from app.schemas.auth import (
    AuthResponse,
    LoginRequest,
    PasswordResetConfirmRequest,
    PasswordResetRequest,
    RegisterCompanyRequest,
)
from app.services.auth import (
    check_rate_limit,
    configuration_ready,
    decode_access_token,
    create_access_token,
    create_csrf_token,
    hash_password,
    verify_admin_credentials,
    verify_password,
)
from src.persistence.mongodb import MongoUnavailableError, get_database

router = APIRouter(prefix="/auth", tags=["authentication"])
logger = logging.getLogger(__name__)


def _cookie_options() -> dict[str, object]:
    return {
        "key": settings.auth_cookie_name,
        "httponly": True,
        "secure": settings.auth_cookie_secure,
        "samesite": settings.auth_cookie_samesite,
        "max_age": settings.auth_token_ttl_minutes * 60,
        "path": "/",
    }


def _csrf_cookie_options() -> dict[str, object]:
    return {
        "key": "sentinel_csrf",
        "httponly": False,
        "secure": settings.auth_cookie_secure,
        "samesite": settings.auth_cookie_samesite,
        "max_age": settings.auth_token_ttl_minutes * 60,
        "path": "/",
    }


def _set_authenticated_cookies(
    response: Response,
    token: str,
) -> None:
    response.set_cookie(value=token, **_cookie_options())
    response.set_cookie(value=create_csrf_token(), **_csrf_cookie_options())


def _company_user(db: object, email: str) -> dict[str, object] | None:
    return db["users"].find_one({"business_email": email.lower(), "active": True})


def _smtp_is_configured() -> bool:
    return bool(
        settings.smtp_host
        and settings.smtp_from_email
        and bool(settings.smtp_username) == bool(settings.smtp_password)
    )


def _send_password_reset_email(email: str, token: str) -> None:
    reset_url = f"{settings.password_reset_base_url}/?{urlencode({'reset_token': token})}"
    message = EmailMessage()
    message["Subject"] = "Reset your SentinelP2P company password"
    message["From"] = settings.smtp_from_email
    message["To"] = email
    message.set_content(
        "We received a request to reset your SentinelP2P password.\n\n"
        f"Use this link within {settings.password_reset_token_ttl_minutes} minutes:\n"
        f"{reset_url}\n\n"
        "If you did not request this, you can ignore this email."
    )
    context = ssl.create_default_context()
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as server:
        server.ehlo()
        if settings.smtp_starttls:
            server.starttls(context=context)
            server.ehlo()
        if settings.smtp_username:
            server.login(settings.smtp_username, settings.smtp_password)
        server.send_message(message)


@router.post("/login", response_model=AuthResponse, response_model_exclude_none=True)
def login(payload: LoginRequest, response: Response, request: Request) -> AuthResponse:
    identity = (payload.email or payload.username or "").strip().lower()
    if not identity:
        raise HTTPException(status_code=422, detail="Username or business email is required")

    client_key = f"{request.client.host if request.client else 'unknown'}:{identity}"
    if not check_rate_limit(client_key):
        raise HTTPException(status_code=429, detail="Too many login attempts. Try again later.")

    if payload.username and not payload.email:
        if not configuration_ready():
            raise HTTPException(status_code=503, detail="Administrator authentication is not configured")
        if not verify_admin_credentials(payload.username, payload.password):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid username or password")
        token = create_access_token(
            settings.admin_username,
            role="platform_admin",
            organization_id=None,
            user_id=None,
        )
        _set_authenticated_cookies(response, token)
        return AuthResponse(
            authenticated=True,
            username=settings.admin_username,
            role="platform_admin",
        )

    try:
        db = get_database()
        user = _company_user(db, identity)
    except (MongoUnavailableError, PyMongoError) as exc:
        raise HTTPException(status_code=503, detail="Authentication database is unavailable") from exc

    if not user or not verify_password(str(user["password_hash"]), payload.password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid username or password")

    organization = db["organizations"].find_one(
        {"organization_id": user["organization_id"], "active": True},
    )
    if not organization:
        raise HTTPException(status_code=403, detail="Organization is inactive")

    token = create_access_token(
        str(user["display_name"]),
        role=str(user["role"]),
        organization_id=str(user["organization_id"]),
        user_id=str(user["user_id"]),
        auth_version=int(user.get("auth_version", 0)),
    )
    _set_authenticated_cookies(response, token)
    return AuthResponse(
        authenticated=True,
        username=str(user["display_name"]),
        role=str(user["role"]),
        organization_id=str(user["organization_id"]),
    )


@router.post("/password-reset/request")
def request_password_reset(payload: PasswordResetRequest, request: Request) -> dict[str, str]:
    client_host = request.client.host if request.client else "unknown"
    if (
        not check_rate_limit(f"{client_host}:password-reset", limit=20, window_seconds=300)
        or not check_rate_limit(
            f"{client_host}:password-reset:{payload.email}",
            limit=3,
            window_seconds=300,
        )
    ):
        raise HTTPException(status_code=429, detail="Too many reset requests. Try again later.")
    if not _smtp_is_configured():
        raise HTTPException(
            status_code=503,
            detail="Password reset email is not configured. Set the SMTP settings in the project .env.",
        )

    try:
        db = get_database()
        user = _company_user(db, payload.email)
        if user:
            organization = db["organizations"].find_one({
                "organization_id": user["organization_id"],
                "active": True,
            })
            if organization:
                token = secrets.token_urlsafe(32)
                token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
                now = datetime.now(timezone.utc)
                db["password_reset_tokens"].delete_many({"user_id": user["user_id"]})
                db["password_reset_tokens"].insert_one({
                    "token_hash": token_hash,
                    "user_id": user["user_id"],
                    "organization_id": user["organization_id"],
                    "expires_at": now + timedelta(minutes=settings.password_reset_token_ttl_minutes),
                    "created_at": now,
                })
                try:
                    _send_password_reset_email(payload.email, token)
                except (OSError, smtplib.SMTPException):
                    db["password_reset_tokens"].delete_one({"token_hash": token_hash})
                    logger.exception("Password reset email delivery failed")
    except HTTPException:
        raise
    except (MongoUnavailableError, PyMongoError) as exc:
        raise HTTPException(status_code=503, detail="Password reset service is unavailable") from exc

    return {"message": "If an active company account matches that email, a password reset link has been sent."}


@router.post("/password-reset/confirm")
def confirm_password_reset(payload: PasswordResetConfirmRequest) -> dict[str, str]:
    if payload.password != payload.password_confirmation:
        raise HTTPException(status_code=422, detail="Password confirmation does not match")

    token_hash = hashlib.sha256(payload.token.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc)
    try:
        db = get_database()
        reset = db["password_reset_tokens"].find_one_and_delete({
            "token_hash": token_hash,
            "expires_at": {"$gt": now},
        })
        if not reset:
            raise HTTPException(status_code=400, detail="This password reset link is invalid or expired.")
        organization = db["organizations"].find_one({
            "organization_id": reset["organization_id"],
            "active": True,
        })
        if not organization:
            raise HTTPException(status_code=400, detail="This password reset link is invalid or expired.")
        updated = db["users"].update_one(
            {
                "user_id": reset["user_id"],
                "organization_id": reset["organization_id"],
                "active": True,
            },
            {
                "$set": {"password_hash": hash_password(payload.password)},
                "$inc": {"auth_version": 1},
            },
        )
        if updated.matched_count != 1:
            raise HTTPException(status_code=400, detail="This password reset link is invalid or expired.")
        db["password_reset_tokens"].delete_many({"user_id": reset["user_id"]})
    except HTTPException:
        raise
    except (MongoUnavailableError, PyMongoError) as exc:
        raise HTTPException(status_code=503, detail="Password reset service is unavailable") from exc

    return {"message": "Password updated. You can now sign in with your new password."}


@router.post(
    "/register",
    response_model=AuthResponse,
    response_model_exclude_none=True,
    status_code=status.HTTP_201_CREATED,
)
def register(payload: RegisterCompanyRequest, response: Response, request: Request) -> AuthResponse:
    if payload.password != payload.password_confirmation:
        raise HTTPException(status_code=422, detail="Password confirmation does not match")

    client_key = f"{request.client.host if request.client else 'unknown'}:register"
    if not check_rate_limit(client_key, limit=5):
        raise HTTPException(status_code=429, detail="Too many registration attempts. Try again later.")

    try:
        db = get_database()
        existing = db["users"].find_one({"business_email": payload.business_email})
        if existing:
            raise HTTPException(status_code=409, detail="A user with this business email already exists")

        organization_id = f"org-{uuid.uuid4().hex}"
        user_id = f"usr-{uuid.uuid4().hex}"
        now = datetime.now(timezone.utc)
        db["organizations"].insert_one({
            "organization_id": organization_id,
            "name": payload.company_name.strip(),
            "active": True,
            "created_at": now,
        })
        db["users"].insert_one({
            "user_id": user_id,
            "organization_id": organization_id,
            "business_email": payload.business_email,
            "display_name": payload.administrator_name.strip(),
            "password_hash": hash_password(payload.password),
            "role": "company_admin",
            "active": True,
            "created_at": now,
        })
        db["audit_logs"].insert_one({
            "organization_id": organization_id,
            "actor_user_id": user_id,
            "action": "company.registered",
            "created_at": now,
        })
    except HTTPException:
        raise
    except (MongoUnavailableError, PyMongoError) as exc:
        raise HTTPException(status_code=503, detail="Registration database is unavailable") from exc

    token = create_access_token(
        payload.administrator_name.strip(),
        role="company_admin",
        organization_id=organization_id,
        user_id=user_id,
    )
    _set_authenticated_cookies(response, token)
    return AuthResponse(
        authenticated=True,
        username=payload.administrator_name.strip(),
        role="company_admin",
        organization_id=organization_id,
    )


@router.post("/logout", response_model=AuthResponse, response_model_exclude_none=True)
def logout(response: Response) -> AuthResponse:
    response.delete_cookie(
        key=settings.auth_cookie_name,
        path="/",
        secure=settings.auth_cookie_secure,
        httponly=True,
        samesite=settings.auth_cookie_samesite,
    )
    response.delete_cookie(
        key="sentinel_csrf",
        path="/",
        secure=settings.auth_cookie_secure,
        httponly=False,
        samesite=settings.auth_cookie_samesite,
    )
    return AuthResponse(authenticated=False)


@router.get("/me", response_model=AuthResponse, response_model_exclude_none=True)
def current_user(request: Request) -> AuthResponse:
    token = request.cookies.get(settings.auth_cookie_name)
    if not token:
        raise HTTPException(status_code=401, detail="Authentication required")
    payload = decode_access_token(token)
    role = str(payload["role"])
    if role == "platform_admin":
        return AuthResponse(
            authenticated=True,
            username=str(payload["sub"]),
            role=role,
        )

    organization_id = payload.get("organization_id")
    user_id = payload.get("user_id")
    try:
        db = get_database()
        user = db["users"].find_one({
            "user_id": user_id,
            "organization_id": organization_id,
            "active": True,
        })
        organization = db["organizations"].find_one({
            "organization_id": organization_id,
            "active": True,
        })
    except (MongoUnavailableError, PyMongoError) as exc:
        raise HTTPException(status_code=503, detail="Authentication database is unavailable") from exc
    if not user or not organization:
        raise HTTPException(status_code=401, detail="Authentication required")
    return AuthResponse(
        authenticated=True,
        username=str(user["display_name"]),
        role=str(user["role"]),
        organization_id=str(user["organization_id"]),
    )
