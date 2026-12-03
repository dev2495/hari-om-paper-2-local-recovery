"""Hari Om Paper ERP BFF API."""

import asyncio
import json
import os
import time

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from starlette.middleware.trustedhost import TrustedHostMiddleware

from src.middleware.auth import extract_token
from src.routes import analytics, auth, dispatch, inventory, master, production, purchase, sales, spec, workspace
from src.services.books_guard import books_guard_status, books_locked_body
from src.services.http_client import unsafe_service_path
from src.services.plant_guard import assert_plant_allowed
from src.services.workspace import REQUEST_PLANT

_IS_PRODUCTION = os.getenv("APP_ENV", os.getenv("ENVIRONMENT", "development")).strip().lower() in {"prod", "production"}
_SITE_HOST = os.getenv("SITE_HOST", "").strip()


def _allowed_browser_origins() -> set[str]:
    """Origins that may cookie-authenticate against this BFF.

    Isolated verify serves the UI on HOST:WEB_UI_PORT (127.0.0.1:23000). A
    missing origin here 403s legitimate same-stack POSTs such as logout.
    """
    configured = os.getenv("PUBLIC_APP_ORIGIN", "").strip().rstrip("/")
    host = (os.getenv("HOST") or "127.0.0.1").strip()
    web_port = (os.getenv("WEB_UI_PORT") or "13000").strip()
    origins = {
        "http://localhost:3000",
        "http://localhost:3001",
        "http://localhost:23000",
        "http://127.0.0.1:23000",
        "http://127.0.0.1:13000",
        f"http://127.0.0.1:{web_port}",
        f"http://localhost:{web_port}",
        f"http://{host}:{web_port}",
    }
    if configured:
        origins.add(configured)
    return {origin for origin in origins if origin}


app = FastAPI(
    title="Hari Om Paper - BFF API",
    description="Backend-for-Frontend API proxy layer",
    version="1.0.0",
    docs_url=None if _IS_PRODUCTION else "/docs",
    redoc_url=None if _IS_PRODUCTION else "/redoc",
    openapi_url=None if _IS_PRODUCTION else "/openapi.json",
)

app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=[host for host in ["127.0.0.1", "localhost", "erp-app", _SITE_HOST] if host],
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=sorted(_allowed_browser_origins()),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# P1.5 — Plant-scope enforcement at the BFF. If the request includes an
# X-Plant-ID header, the user must be allowed on that plant (or be an Owner /
# Admin / is_owner_all_plants user). Unauthenticated routes (login, health,
# docs) bypass the guard.
_PLANT_GUARD_BYPASS_PREFIXES = (
    "/api/auth/login",
    "/api/auth/logout",
    "/api/auth/me",
    "/api/auth/refresh",
    "/api/public/visit/",
    "/health",
    "/docs",
    "/openapi.json",
    "/redoc",
)


# P1.4 — Books-guard error codes whose detail dicts must be surfaced raw to the
# UI (not wrapped as {"detail": {...}}) so the frontend can read .code/.message
# instead of rendering `[object Object]`.
_BOOKS_GUARD_DETAIL_CODES = frozenset(
    {
        "BOOKS_LOCKED",
        "BOOKS_STATE_UNAVAILABLE",
        "BOOKS_GUARD_SHARED_CACHE_REQUIRED",
        "PLANT_REQUIRED_FOR_DATED_WRITE",
        "FUTURE_DATE_NOT_ALLOWED",
    }
)


@app.middleware("http")
async def one_books_locked_shape(request: Request, call_next):
    """Every closed-month 409 leaves the BFF in one shape (spec C4), whichever layer refused:
    the BFF guard (top-level fields) or inventory/production through a proxy ({"detail": {...}}).
    It sees route, exception-handler and proxy responses; other headers (CORS, cache) are kept.
    """
    response = await call_next(request)
    if response.status_code != 409 or "json" not in (response.headers.get("content-type") or ""):
        return response
    raw = b"".join([chunk async for chunk in response.body_iterator])
    headers = {key: value for key, value in response.headers.items() if key.lower() != "content-length"}
    try:
        body = books_locked_body(json.loads(raw or b"null"))
    except ValueError:
        body = None
    if body is None:
        return Response(content=raw, status_code=409, headers=headers)
    return JSONResponse(status_code=409, content=body, headers={k: v for k, v in headers.items() if k.lower() != "content-type"})


# A Watchman-only login (gate, 6 Nov 2026) reaches the gate desk and what it needs, nothing else: its own
# session and notifications, the reason lists, vendor names for a bill, and the Doc Vault upload (the
# vault itself limits a watchman to their own uploads of the day).
WATCHMAN_PATHS = (
    "/api/gate/", "/api/auth/", "/api/documents", "/api/master/reason-codes",
    # Transport (R3, 29 Nov 2026): the goods-out panel looks up the open trip of the vehicle number typed at the gate.
    "/api/transport/trips/match",
)
WATCHMAN_DENIED_AUTH = ("/api/auth/users", "/api/auth/roles", "/api/auth/audit-events", "/api/auth/plants/admin")


def watchman_may_open(path: str, validation) -> bool:
    try:
        me = validation.json()
    except ValueError:
        return True
    roles = {str(role) for role in (me.get("roles") or [])} | ({str(me["role"])} if me.get("role") else set())
    if "Watchman" not in roles or roles - {"Watchman"}:
        return True
    if path.startswith(WATCHMAN_DENIED_AUTH) and not path.startswith("/api/auth/users/directory"):
        return False
    return path.startswith(WATCHMAN_PATHS)


@app.middleware("http")
async def live_session_guard(request: Request, call_next):
    """Validate current database access before every protected public API call.

    Services run on the private container network; this is their public ingress.
    No cache means role changes, disablement and password resets revoke access
    on the next request, including requests without a plant header.
    """
    public = {"/api/auth/login", "/api/auth/logout", "/api/auth/register"}
    # The visitor's own phone (gate QR, 6 Nov 2026): no login; src/routes/gate.py rate-limits it.
    is_public_visit = request.url.path.startswith("/api/public/visit/")
    if request.url.path.startswith("/api/") and request.url.path.rstrip("/") not in public and not is_public_visit:
        token = extract_token(request)
        if not token:
            return JSONResponse(status_code=401, content={"detail": "Not authenticated"})
        try:
            validation = await auth.http_client.get(
                f"{auth.AUTH_SERVICE_URL}/auth/me",
                headers={"Authorization": f"Bearer {token}"}, timeout=5.0,
            )
        except httpx.RequestError:
            return JSONResponse(status_code=503, content={"detail": "Unable to verify access. Please retry."})
        if validation.status_code != 200:
            code = 401 if validation.status_code in {401, 403} else 503
            return JSONResponse(status_code=code, content={"detail": "Your session expired or access changed. Sign in again." if code == 401 else "Unable to verify access. Please retry."})
        if not watchman_may_open(request.url.path, validation):
            return JSONResponse(status_code=403, content={"detail": "The gate desk login opens only the gate desk."})
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store, private"
    return response


@app.middleware("http")
async def cookie_csrf_guard(request: Request, call_next):
    """Reject cookie-authenticated mutations that are not from this app origin.

    Next rewrites /api/* to this BFF, so the inbound hop can be tagged
    cross-site even when Origin is the isolated UI (127.0.0.1:23000). An
    allowed Origin is sufficient; missing Origin still requires a non-cross-site fetch.
    """
    if request.method.upper() in {"POST", "PUT", "PATCH", "DELETE"}:
        fetch_site = (request.headers.get("sec-fetch-site") or "").strip().lower()
        origin = (request.headers.get("origin") or "").strip().rstrip("/")
        allowed = _allowed_browser_origins()
        if origin:
            if origin not in allowed:
                return JSONResponse(status_code=403, content={"detail": "Cross-site request rejected"})
        elif fetch_site == "cross-site":
            return JSONResponse(status_code=403, content={"detail": "Cross-site request rejected"})
    return await call_next(request)


@app.middleware("http")
async def remember_request_plant(request: Request, call_next):
    """Remember the request's concrete plant for notifications raised while serving it."""
    value = (request.headers.get("X-Plant-ID") or "").strip()
    marker = REQUEST_PLANT.set(value if value and value.upper() != "ALL" else None)
    try:
        return await call_next(request)
    finally:
        REQUEST_PLANT.reset(marker)


@app.middleware("http")
async def plant_scope_guard(request: Request, call_next):
    path = request.url.path or ""
    plant_id = request.headers.get("X-Plant-ID")
    if plant_id and path != "/" and not any(path == p or path.startswith(p) for p in _PLANT_GUARD_BYPASS_PREFIXES):
        token = extract_token(request)
        if token:
            try:
                assert_plant_allowed(token, plant_id)
            except HTTPException as exc:
                detail = exc.detail
                if isinstance(detail, dict):
                    body = detail
                else:
                    body = {"detail": detail}
                return JSONResponse(status_code=exc.status_code, content=body)
    return await call_next(request)


# Review 29 Nov 2026 (N-B): no public path may walk out of its route. A "." / ".." segment or a backslash,
# even percent-encoded (twice), is refused before any route or direct service call sees it. The proxies also
# refuse "a//b" (see http_client.unsafe_service_path); here empty segments are left alone.
@app.middleware("http")
async def refuse_dot_segments(request: Request, call_next):
    if unsafe_service_path(request.scope.get("path") or "", allow_empty_segments=True):
        return JSONResponse(status_code=404, content={"detail": "Not found"})
    return await call_next(request)


@app.exception_handler(HTTPException)
async def _unwrap_structured_guard_errors(request: Request, exc: HTTPException):
    """P1.4 — Surface books-guard (and other structured guard) errors as the raw
    detail dict instead of FastAPI's default {"detail": {...}} envelope.

    The UI reads ``data.detail.code`` / ``data.detail.message`` directly; wrapping
    the dict caused ``[object Object]`` to render in error banners.
    """
    detail = exc.detail
    if isinstance(detail, dict):
        code = detail.get("code")
        if isinstance(code, str) and code in _BOOKS_GUARD_DETAIL_CODES:
            return JSONResponse(status_code=exc.status_code, content=detail)
    if isinstance(detail, dict):
        body = detail
    else:
        body = {"detail": detail}
    return JSONResponse(status_code=exc.status_code, content=body)

app.include_router(auth.router, prefix="/api/auth", tags=["Authentication"])
app.include_router(master.router, prefix="/api/master", tags=["Master Data"])
app.include_router(spec.router, prefix="/api/spec", tags=["Specifications"])
app.include_router(sales.router, prefix="/api/sales", tags=["Sales"])
app.include_router(production.router, prefix="/api/production", tags=["Production"])
app.include_router(inventory.router, prefix="/api/inventory", tags=["Inventory"])
app.include_router(purchase.router, prefix="/api/purchase", tags=["Purchase"])
app.include_router(dispatch.router, prefix="/api/dispatch", tags=["Dispatch"])
app.include_router(analytics.router, prefix="/api/analytics", tags=["Analytics"])
app.include_router(workspace.router, prefix="/api/workspace", tags=["Workspace"])
from src.routes import documents as _documents  # noqa: E402  Doc Vault (2026-11-06)
app.include_router(_documents.router, prefix="/api/documents", tags=["Doc Vault"])
from src.routes import gate as _gate  # noqa: E402  Gate (2026-11-06)
app.include_router(_gate.router, prefix="/api/gate", tags=["Gate"])
app.include_router(_gate.public_router, prefix="/api/public/visit", tags=["Gate public"])
from src.routes import transport as _transport  # noqa: E402  Transport & vehicle maintenance (R3, 2026-11-29)
app.include_router(_transport.router, prefix="/api/transport", tags=["Transport"])
# 30 Nov Stream A: vendor materials (masters + last rate + day-one seed) and the oven batch time from the floor log.
from src.routes import vendor_materials as _vendor_materials  # noqa: E402
app.include_router(_vendor_materials.router, prefix="/api/master", tags=["Vendor materials"])
app.include_router(_vendor_materials.oven_router, prefix="/api/production", tags=["Production"])
# 30 Nov Stream B: job card layout setting (Owner/Admin, per plant, versioned) and the printed card's facts.
from src.routes import job_card_layout as _job_card_layout  # noqa: E402
app.include_router(_job_card_layout.router, prefix="/api/production", tags=["Job card layout"])
# 30 Nov Stream C: phone alerts (web push) for visitors; auth-service keeps the devices and the keys.
from src.routes import push as _push  # noqa: E402
app.include_router(_push.router, prefix="/api/auth/push", tags=["Phone alerts"])
# 30 Nov Stream D: sidebar — My shortcuts saved to the login, and the Ctrl K record search.
from src.routes import preferences as _preferences  # noqa: E402
from src.routes import record_search as _record_search  # noqa: E402
app.include_router(_preferences.router, prefix="/api/auth", tags=["Preferences"])
app.include_router(_record_search.router, prefix="/api/search", tags=["Search"])
# end 30 Nov Stream D
# 30 Nov Stream E: real numbers (analytics summaries) and the Stock overview summary.
from src.routes import analytics_e30 as _analytics_e30  # noqa: E402
from src.routes import stock_summary_e30 as _stock_summary_e30  # noqa: E402
app.include_router(_analytics_e30.router, prefix="/api/analytics", tags=["Analytics"])
app.include_router(_stock_summary_e30.router, prefix="/api/inventory", tags=["Inventory"])
# 30 Nov Stock balances: the register page in one read-only call.
from src.routes import stock_register_balances as _stock_register_balances  # noqa: E402
app.include_router(_stock_register_balances.router, prefix="/api/inventory", tags=["Inventory"])
# end 30 Nov Stock balances
# 30 Nov Reports R4: Suppliers & paper (analytics /reports/suppliers).
from src.routes import analytics_r4 as _analytics_r4  # noqa: E402
app.include_router(_analytics_r4.router, prefix="/api/analytics", tags=["Analytics"])
# end 30 Nov Reports R4
from src.routes import number_series as _number_series  # noqa: E402
app.include_router(_number_series.router, prefix="/api", tags=["Number Series"])


@app.get("/")
async def root():
    host = os.getenv("ERP_HOST", "127.0.0.1")
    web_ui_port = os.getenv("WEB_UI_PORT", "13000")
    return {
        "service": "bff-api",
        "message": "API gateway is running. Open the Web UI login page to use the ERP.",
        "web_ui": f"http://{host}:{web_ui_port}/login",
        "health": "/health",
        "docs": "/docs",
    }


@app.get("/health")
async def health_check():
    return {"status": "healthy", "service": "bff-api", "books_guard": books_guard_status()}


@app.get("/health/ready")
async def readiness_check():
    """Dependency-aware readiness used by the container and public monitor."""
    services = {
        "auth": os.getenv("AUTH_SERVICE_URL", "http://127.0.0.1:18001"),
        "masterdata": os.getenv("MASTER_SERVICE_URL", "http://127.0.0.1:18002"),
        "spec": os.getenv("SPEC_SERVICE_URL", "http://127.0.0.1:18003"),
        "production": os.getenv("PRODUCTION_SERVICE_URL", "http://127.0.0.1:18004"),
        "inventory": os.getenv("INVENTORY_SERVICE_URL", "http://127.0.0.1:18005"),
        "analytics": os.getenv("ANALYTICS_SERVICE_URL", "http://127.0.0.1:18007"),
        "sales": os.getenv("SALES_SERVICE_URL", "http://127.0.0.1:18008"),
    }

    async def probe(name: str, base_url: str) -> tuple[str, dict]:
        started = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                response = await client.get(f"{base_url}/health")
            return name, {
                "status": "UP" if response.status_code == 200 else "DOWN",
                "http_status": response.status_code,
                "latency_ms": round((time.perf_counter() - started) * 1000.0, 1),
            }
        except httpx.RequestError as exc:
            return name, {
                "status": "DOWN",
                "http_status": None,
                "latency_ms": round((time.perf_counter() - started) * 1000.0, 1),
                "detail": str(exc)[:200],
            }

    results = dict(await asyncio.gather(*(probe(name, url) for name, url in services.items())))
    ready = all(result["status"] == "UP" for result in results.values())
    payload = {"status": "ready" if ready else "not_ready", "service": "bff-api", "dependencies": results}
    if not ready:
        return JSONResponse(status_code=503, content=payload)
    return payload
