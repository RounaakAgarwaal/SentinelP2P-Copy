from fastapi import APIRouter, HTTPException, Request, Response, status

from app.core.config import settings
from app.schemas.auth import AuthResponse, LoginRequest
from app.services.auth import (
    authenticated_username,
    configuration_ready,
    create_access_token,
    verify_admin_credentials,
)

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


@router.post("/login", response_model=AuthResponse)
def login(payload: LoginRequest, response: Response) -> AuthResponse:
    if not configuration_ready():
        raise HTTPException(status_code=503, detail="Administrator authentication is not configured")
    if not verify_admin_credentials(payload.username, payload.password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid username or password")
    response.set_cookie(value=create_access_token(settings.admin_username), **_cookie_options())
    return AuthResponse(authenticated=True, username=settings.admin_username)


@router.post("/logout", response_model=AuthResponse)
def logout(response: Response) -> AuthResponse:
    response.delete_cookie(
        key=settings.auth_cookie_name,
        path="/",
        secure=settings.auth_cookie_secure,
        httponly=True,
        samesite=settings.auth_cookie_samesite,
    )
    return AuthResponse(authenticated=False)


@router.get("/me", response_model=AuthResponse)
def current_user(request: Request) -> AuthResponse:
    return AuthResponse(authenticated=True, username=authenticated_username(request))
