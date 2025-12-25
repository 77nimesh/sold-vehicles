import os
import time
from urllib.parse import urlsplit

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from dotenv import load_dotenv
from psycopg.rows import dict_row
from starlette.requests import Request
from starlette.responses import JSONResponse

from .db import get_conn

# Load env file (your systemd service should point to this)
load_dotenv("/opt/grays/api/.env")

API_KEY = os.getenv("API_KEY", "").strip()

app = FastAPI(title="Grays Sold Cars API", version="1.0.0")

# -----------------------------
# CORS (browser only)
# -----------------------------
cors_origins_raw = os.getenv("CORS_ORIGINS", "").strip()

# Keep a parsed list for both CORS + our origin guard
cors_origins: list[str] = []
if cors_origins_raw and cors_origins_raw != "*":
    cors_origins = [o.strip() for o in cors_origins_raw.split(",") if o.strip()]

if cors_origins_raw == "*":
    # Allow all origins
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )
elif cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["X-API-Key", "Content-Type", "Authorization"],
    )

# -----------------------------
# Origin guard (NOT true security)
# - Browsers enforce CORS, Postman does not.
# - Origin can be spoofed, so API key + firewall/bind-to-localhost are the real protection.
# - This guard is just an extra “cheap filter”.
# -----------------------------
def _norm_origin(value: str) -> str:
    """
    Normalize origin to: scheme://host[:port]
    - lowercases scheme/host
    - strips default ports (80/443)
    - ignores path/query/fragment
    """
    value = (value or "").strip()
    if not value:
        return ""

    u = urlsplit(value)
    if not u.scheme or not u.netloc:
        return ""

    scheme = u.scheme.lower()
    host = (u.hostname or "").lower()
    port = u.port

    if not host:
        return ""

    # strip default ports
    if (scheme == "https" and (port is None or port == 443)) or (scheme == "http" and (port is None or port == 80)):
        return f"{scheme}://{host}"

    return f"{scheme}://{host}:{port}"


# Build allowed origin set from CORS_ORIGINS (same source as CORS config)
_ALLOWED_ORIGINS = {_norm_origin(o) for o in cors_origins if _norm_origin(o)}

# Optional: endpoints you never want to block (docs/health)
_ORIGIN_GUARD_ALLOW_PATHS = {"/docs", "/openapi.json", "/redoc", "/health"}


@app.middleware("http")
async def origin_guard(request: Request, call_next):
    # Always allow preflight requests (otherwise browsers break)
    if request.method == "OPTIONS":
        return await call_next(request)

    # Optional allowlist paths (docs/health)
    if request.url.path in _ORIGIN_GUARD_ALLOW_PATHS:
        return await call_next(request)

    # If CORS not configured or CORS_ORIGINS="*" then don't enforce origin checks
    if not cors_origins_raw or cors_origins_raw == "*":
        return await call_next(request)

    origin = request.headers.get("origin")

    # If Origin exists, enforce allowlist
    if origin:
        if _norm_origin(origin) not in _ALLOWED_ORIGINS:
            return JSONResponse({"detail": "Origin not allowed"}, status_code=403)
        return await call_next(request)

    # If Origin missing (Postman/curl commonly), require valid API key (if configured)
    # This is the safer “improvement” vs blindly blocking all origin-less requests.
    if API_KEY:
        api_key = request.headers.get("x-api-key", "").strip()
        if api_key != API_KEY:
            return JSONResponse({"detail": "API key required"}, status_code=401)

    return await call_next(request)

# -----------------------------
# Request body size limit (API backstop)
# -----------------------------
MAX_BODY_BYTES = int(os.getenv("MAX_BODY_BYTES", "1048576"))  # 1MB default

# -----------------------------
# Rate limit (simple per API key, per minute)
# - works well even behind Caddy because it keys off X-API-Key
# -----------------------------
RATE_LIMIT_PER_MIN = int(os.getenv("RATE_LIMIT_PER_MIN", "120"))
_rate_state = {}  # key -> (bucket, count)


@app.middleware("http")
async def security_limits(request: Request, call_next):
    # Avoid rate-limiting preflight
    if request.method == "OPTIONS":
        return await call_next(request)

    # 1) Body limit (only meaningful for methods that send bodies)
    if request.method in ("POST", "PUT", "PATCH"):
        cl = request.headers.get("content-length")
        if cl is not None:
            try:
                if int(cl) > MAX_BODY_BYTES:
                    return JSONResponse({"detail": "Payload too large"}, status_code=413)
            except ValueError:
                return JSONResponse({"detail": "Invalid Content-Length"}, status_code=400)

        # If Content-Length missing, read body to be safe (rare)
        body = await request.body()
        if len(body) > MAX_BODY_BYTES:
            return JSONResponse({"detail": "Payload too large"}, status_code=413)
        request._body = body  # allow downstream handlers to read it again

    # 2) Rate limit (per API key; fallback to client IP)
    api_key = request.headers.get("x-api-key", "").strip()
    key = api_key or (request.client.host if request.client else "unknown")

    bucket = int(time.time() // 60)  # per-minute bucket

    # cleanup occasionally (cheap)
    if len(_rate_state) > 5000:
        old = bucket - 2
        for k, (b, _) in list(_rate_state.items()):
            if b < old:
                _rate_state.pop(k, None)

    prev = _rate_state.get(key)

    if not prev or prev[0] != bucket:
        _rate_state[key] = (bucket, 1)
    else:
        count = prev[1] + 1
        if count > RATE_LIMIT_PER_MIN:
            return JSONResponse({"detail": "Too many requests"}, status_code=429)
        _rate_state[key] = (bucket, count)

    return await call_next(request)


def require_api_key(x_api_key: str | None):
    # NOTE: If API_KEY is empty, auth is effectively OFF.
    # Make sure API_KEY is set in /opt/grays/api/.env for real protection.
    if not API_KEY:
        return
    if x_api_key != API_KEY:
        raise HTTPException(status_code=401, detail="Invalid API key")


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/v1/sold/search")
def sold_search(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    year_min: int | None = Query(default=None, ge=1900, le=2100),
    year_max: int | None = Query(default=None, ge=1900, le=2100),
    make: str | None = None,
    model: str | None = None,
    location: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
):
    require_api_key(x_api_key)

    filters = []
    params = {}

    if year_min is not None:
        filters.append("v.year >= %(year_min)s")
        params["year_min"] = year_min
    if year_max is not None:
        filters.append("v.year <= %(year_max)s")
        params["year_max"] = year_max
    if make:
        filters.append("v.make ILIKE %(make)s")
        params["make"] = f"%{make}%"
    if model:
        filters.append("v.model ILIKE %(model)s")
        params["model"] = f"%{model}%"
    if location:
        filters.append("v.location ILIKE %(location)s")
        params["location"] = f"%{location}%"

    where_sql = " AND ".join(filters) if filters else "TRUE"
    params["limit"] = limit
    params["offset"] = offset

    sql = f"""
    WITH latest_sold AS (
      SELECT DISTINCT ON (listing_id)
        listing_id, event_date, bids, price, scraped_at
      FROM listing_snapshot
      WHERE status='sold'
      ORDER BY listing_id, event_date DESC NULLS LAST, scraped_at DESC
    )
    SELECT
      l.listing_id,
      l.url,
      v.year, v.make, v.model, v.location, v.vin_clean,
      s.event_date, s.bids, s.price, s.scraped_at
    FROM listings l
    JOIN listing_vehicle v ON v.listing_id = l.listing_id
    JOIN latest_sold s ON s.listing_id = l.listing_id
    WHERE {where_sql}
    ORDER BY s.event_date DESC NULLS LAST, s.scraped_at DESC, l.listing_id
    LIMIT %(limit)s OFFSET %(offset)s
    """

    with get_conn() as conn:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()

    return {"returned": len(rows), "limit": limit, "offset": offset, "items": rows}

