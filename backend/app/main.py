from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pymongo.errors import PyMongoError

from app.api.routes import router as api_router
from app.core.config import PROJECT_ROOT, settings
from app.services.auth import configuration_ready, decode_access_token
from src.persistence.mongodb import MongoUnavailableError, get_database

app = FastAPI(title=settings.title)
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class AuthenticationMiddleware:
    """Require a valid session for protected API routes."""

    def __init__(self, app):  # noqa: ANN001
        self.app = app

    async def __call__(self, scope, receive, send):  # noqa: ANN001
        if scope["type"] == "http":
            request = Request(scope, receive=receive)
            path = request.url.path
            # Logout only clears the client cookie, so keep it callable even if a
            # token has expired and is already rejected by protected endpoints.
            public_paths = {
                "/api/health",
                "/api/auth/login",
                "/api/auth/register",
                "/api/auth/password-reset/request",
                "/api/auth/password-reset/confirm",
                "/api/auth/logout",
            }
            protected_prefixes = (
                "/api/auth",
                "/api/dashboard",
                "/api/invoices",
                "/api/vendors",
                "/api/network",
                "/api/ai",
                "/api/policies",
                "/api/data",
                "/api/tenant",
                "/api/platform",
            )
            known_api_path = any(
                path == prefix or path.startswith(prefix + "/")
                for prefix in protected_prefixes
            )
            if known_api_path and path not in public_paths and request.method != "OPTIONS":
                if not configuration_ready():
                    response = JSONResponse(
                        status_code=503,
                        content={"detail": "Administrator authentication is not configured"},
                    )
                    await response(scope, receive, send)
                    return
                token = request.cookies.get(settings.auth_cookie_name)
                if not token:
                    response = JSONResponse(status_code=401, content={"detail": "Authentication required"})
                    await response(scope, receive, send)
                    return
                try:
                    payload = decode_access_token(token)
                except HTTPException as exc:
                    response = JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
                    await response(scope, receive, send)
                    return
                role = payload.get("role")
                allowed_company_paths = (
                    path.startswith("/api/auth/")
                    or path.startswith("/api/policies")
                    or path.startswith("/api/data")
                    or path.startswith("/api/tenant/")
                )
                platform_path = path.startswith("/api/platform/")
                if role != "platform_admin" and not allowed_company_paths and not platform_path:
                    response = JSONResponse(
                        status_code=403,
                        content={"detail": "This workspace endpoint is not tenant-enabled yet"},
                    )
                    await response(scope, receive, send)
                    return
                if role != "platform_admin":
                    try:
                        organization_id = payload.get("organization_id")
                        user_id = payload.get("user_id")
                        if not organization_id or not user_id:
                            raise HTTPException(status_code=401, detail="Authentication required")
                        db = get_database()
                        organization = db.organizations.find_one({
                            "organization_id": organization_id,
                            "active": True,
                        }, {"_id": 1})
                        user = db.users.find_one({
                            "user_id": user_id,
                            "organization_id": organization_id,
                            "active": True,
                        }, {"_id": 1, "auth_version": 1})
                        if not organization or not user:
                            raise HTTPException(status_code=401, detail="Organization access is inactive")
                        token_version = payload.get("auth_version", 0)
                        if (
                            isinstance(token_version, bool)
                            or not isinstance(token_version, int)
                            or token_version != int(user.get("auth_version", 0))
                        ):
                            raise HTTPException(status_code=401, detail="Authentication required")
                    except HTTPException as exc:
                        response = JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})
                        await response(scope, receive, send)
                        return
                    except (MongoUnavailableError, PyMongoError):
                        response = JSONResponse(
                            status_code=503,
                            content={"detail": "Organization membership could not be verified"},
                        )
                        await response(scope, receive, send)
                        return
                if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
                    csrf_cookie = request.cookies.get("sentinel_csrf")
                    csrf_header = request.headers.get("x-csrf-token")
                    if not csrf_cookie or not csrf_header or csrf_cookie != csrf_header:
                        response = JSONResponse(
                            status_code=403,
                            content={"detail": "CSRF validation failed"},
                        )
                        await response(scope, receive, send)
                        return
        await self.app(scope, receive, send)


app.add_middleware(AuthenticationMiddleware)

app.include_router(api_router, prefix="/api")

FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"
FRONTEND_INDEX = FRONTEND_DIST / "index.html"
FRONTEND_BUILD_COMMAND = "npm ci --prefix frontend && npm run build --prefix frontend"


def _frontend_response(path: str = "") -> FileResponse:
    """Serve built assets or the SPA entry point after the API router."""
    # API misses must remain API 404s even when the frontend has not been built.
    if path == "api" or path.startswith("api/"):
        raise HTTPException(status_code=404, detail="API route not found")

    if not FRONTEND_DIST.is_dir() or not FRONTEND_INDEX.is_file():
        raise HTTPException(
            status_code=503,
            detail=(
                "The React frontend build is missing. From the repository root, "
                f"run: {FRONTEND_BUILD_COMMAND}"
            ),
        )

    if path:
        root = FRONTEND_DIST.resolve()
        candidate = (FRONTEND_DIST / path).resolve()
        if candidate.is_relative_to(root) and candidate.is_file():
            return FileResponse(candidate)
    return FileResponse(FRONTEND_INDEX)


@app.get("/", include_in_schema=False)
def frontend_root() -> FileResponse:
    return _frontend_response()


@app.get("/{path:path}", include_in_schema=False)
def frontend_fallback(path: str) -> FileResponse:
    return _frontend_response(path)
