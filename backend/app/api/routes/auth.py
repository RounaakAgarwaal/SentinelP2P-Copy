import hmac
import re
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request, Response, status
from pymongo.errors import PyMongoError

from app.core.config import settings
from app.schemas.auth import AuthResponse, LoginRequest, RegisterCompanyRequest
from app.services.auth import (
    authenticated_username,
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
    )
    _set_authenticated_cookies(response, token)
    return AuthResponse(
        authenticated=True,
        username=str(user["display_name"]),
        role=str(user["role"]),
        organization_id=str(user["organization_id"]),
    )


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
