from __future__ import annotations

import os
from datetime import date
from typing import Optional, List, Any, Dict

from dotenv import load_dotenv
from fastapi import FastAPI, Depends, Header, HTTPException, Query
from psycopg_pool import ConnectionPool

load_dotenv("/opt/grays/api/.env")

DATABASE_URL = os.getenv("DATABASE_URL", "")
API_KEY = os.getenv("API_KEY", "")

if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL not set")

pool = ConnectionPool(conninfo=DATABASE_URL, min_size=1, max_size=5, open=True)

app = FastAPI(title="Grays Sold Cars API", version="1.0.0")


def require_api_key(x_api_key: Optional[str] = Header(default=None)) -> None:
    if not API_KEY:
        # If you deliberately want no auth, leave API_KEY empty
        return
    if not x_api_key or x_api_key != API_KEY:
        raise HTTPException(status_code=401, detail="Unauthorized")


@app.get("/health", dependencies=[Depends(require_api_key)])
def health() -> Dict[str, Any]:
    with pool.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1;")
            cur.fetchone()
            cur.execute("""
                SELECT run_id, status, started_at, finished_at, row_count
                FROM etl_runs
                ORDER BY run_id DESC
                LIMIT 1;
            """)
            last = cur.fetchone()
    return {
        "ok": True,
        "db": "ok",
        "last_run": {
            "run_id": last[0],
            "status": last[1],
            "started_at": last[2].isoformat() if last[2] else None,
            "finished_at": last[3].isoformat() if last[3] else None,
            "row_count": last[4],
        } if last else None
    }


@app.get("/runs", dependencies=[Depends(require_api_key)])
def list_runs(limit: int = Query(20, ge=1, le=200)) -> List[Dict[str, Any]]:
    with pool.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT run_id, run_type, row_count, status, started_at, finished_at
                FROM etl_runs
                ORDER BY run_id DESC
                LIMIT %s;
            """, (limit,))
            rows = cur.fetchall()

    out = []
    for r in rows:
        out.append({
            "run_id": r[0],
            "run_type": r[1],
            "row_count": r[2],
            "status": r[3],
            "started_at": r[4].isoformat() if r[4] else None,
            "finished_at": r[5].isoformat() if r[5] else None,
        })
    return out


@app.get("/sold", dependencies=[Depends(require_api_key)])
def sold_search(
    make: Optional[str] = None,
    model: Optional[str] = None,
    year_min: Optional[int] = Query(None, ge=1900, le=2100),
    year_max: Optional[int] = Query(None, ge=1900, le=2100),
    price_min: Optional[float] = Query(None, ge=0),
    price_max: Optional[float] = Query(None, ge=0),
    sold_from: Optional[date] = None,
    sold_to: Optional[date] = None,
    location: Optional[str] = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> Dict[str, Any]:
    """
    Returns SOLD listings (latest snapshot per listing with status='sold'),
    joined with listing_vehicle.
    """
    where = ["s.status = 'sold'"]
    params: list[Any] = []

    def add(cond: str, val: Any):
        where.append(cond)
        params.append(val)

    if make:
        add("v.make ILIKE %s", make)
    if model:
        add("v.model ILIKE %s", model)
    if year_min is not None:
        add("v.year >= %s", year_min)
    if year_max is not None:
        add("v.year <= %s", year_max)
    if price_min is not None:
        add("s.price >= %s", price_min)
    if price_max is not None:
        add("s.price <= %s", price_max)
    if sold_from:
        add("s.event_date >= %s", sold_from)
    if sold_to:
        add("s.event_date <= %s", sold_to)
    if location:
        add("v.location ILIKE %s", f"%{location}%")

    where_sql = " AND ".join(where)

    sql = f"""
    WITH latest_sold AS (
      SELECT DISTINCT ON (listing_id)
        listing_id, run_id, status, event_date, bids, price, scraped_at
      FROM listing_snapshot
      WHERE status = 'sold'
      ORDER BY listing_id, event_date DESC NULLS LAST, scraped_at DESC
    )
    SELECT
      l.listing_id, l.url, l.lot_code,
      v.year, v.make, v.model, v.variant, v.body_type, v.transmission, v.fuel_type,
      v.odometer_km, v.location,
      s.event_date, s.bids, s.price, s.run_id
    FROM listings l
    JOIN listing_vehicle v ON v.listing_id = l.listing_id
    JOIN latest_sold s ON s.listing_id = l.listing_id
    WHERE {where_sql}
    ORDER BY s.event_date DESC NULLS LAST, l.listing_id DESC
    LIMIT %s OFFSET %s;
    """

    count_sql = f"""
    WITH latest_sold AS (
      SELECT DISTINCT ON (listing_id)
        listing_id, event_date, scraped_at, price, bids, run_id, status
      FROM listing_snapshot
      WHERE status='sold'
      ORDER BY listing_id, event_date DESC NULLS LAST, scraped_at DESC
    )
    SELECT COUNT(*)
    FROM listings l
    JOIN listing_vehicle v ON v.listing_id = l.listing_id
    JOIN latest_sold s ON s.listing_id = l.listing_id
    WHERE {where_sql};
    """

    with pool.connection() as conn:
        with conn.cursor() as cur:
            cur.execute(count_sql, (*params,))
            total = cur.fetchone()[0]

            cur.execute(sql, (*params, limit, offset))
            rows = cur.fetchall()

    items = []
    for r in rows:
        items.append({
            "listing_id": r[0],
            "url": r[1],
            "lot_code": r[2],
            "vehicle": {
                "year": r[3],
                "make": r[4],
                "model": r[5],
                "variant": r[6],
                "body_type": r[7],
                "transmission": r[8],
                "fuel_type": r[9],
                "odometer_km": r[10],
                "location": r[11],
            },
            "sold": {
                "date": r[12].isoformat() if r[12] else None,
                "bids": r[13],
                "price": float(r[14]) if r[14] is not None else None,
                "run_id": r[15],
            }
        })

    return {"total": total, "limit": limit, "offset": offset, "items": items}


@app.get("/listings/{listing_id}", dependencies=[Depends(require_api_key)])
def listing_detail(listing_id: int) -> Dict[str, Any]:
    with pool.connection() as conn:
        with conn.cursor() as cur:
            cur.execute("""
              SELECT l.listing_id, l.url, l.lot_code, l.last_seen_at,
                     v.year, v.make, v.model, v.variant, v.body_type, v.seats,
                     v.build_date, v.compliance_date, v.vin_clean,
                     v.transmission, v.fuel_type, v.odometer_km, v.location
              FROM listings l
              LEFT JOIN listing_vehicle v ON v.listing_id = l.listing_id
              WHERE l.listing_id = %s;
            """, (listing_id,))
            r = cur.fetchone()
            if not r:
                raise HTTPException(status_code=404, detail="Not found")

            cur.execute("""
              SELECT run_id, status, event_date, bids, price, scraped_at
              FROM listing_snapshot
              WHERE listing_id=%s
              ORDER BY scraped_at DESC
              LIMIT 50;
            """, (listing_id,))
            snaps = cur.fetchall()

    return {
        "listing_id": r[0],
        "url": r[1],
        "lot_code": r[2],
        "last_seen_at": r[3].isoformat() if r[3] else None,
        "vehicle": {
            "year": r[4],
            "make": r[5],
            "model": r[6],
            "variant": r[7],
            "body_type": r[8],
            "seats": r[9],
            "build_date": r[10].isoformat() if r[10] else None,
            "compliance_date": r[11].isoformat() if r[11] else None,
            "vin_clean": r[12],
            "transmission": r[13],
            "fuel_type": r[14],
            "odometer_km": r[15],
            "location": r[16],
        },
        "snapshots": [
            {
                "run_id": s[0],
                "status": s[1],
                "event_date": s[2].isoformat() if s[2] else None,
                "bids": s[3],
                "price": float(s[4]) if s[4] is not None else None,
                "scraped_at": s[5].isoformat() if s[5] else None,
            } for s in snaps
        ]
    }
