#!/usr/bin/env python3
"""
ETL: Load sold cars CSV into Postgres (staging -> normalized tables)

Fixes:
- Avoid pandas dtype coercion (e.g., 2013.0) by writing the staging CSV ourselves.
- Use COPY ... NULL '\\N' so numeric/date columns don't choke on empty strings.
- Split multi-statement UPSERT SQL because psycopg3 prepared statements cannot include multiple commands.
- More robust parsing for seats, year, dates, booleans, odometer, price.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, Iterable, Optional, Tuple

import psycopg

# ----------------------------
# Parsing / Normalization
# ----------------------------

ACRONYMS = {
    "BMW", "HSV", "MG", "BYD", "RAM", "GMC", "LDV", "KTM", "HINO", "MAN", "IVECO",
    "VW", "AUDI", "HOLDEN", "FORD", "NISSAN", "TOYOTA",
}

VIN_RE = re.compile(r"\b([A-HJ-NPR-Z0-9]{17})\b", re.IGNORECASE)
LOT_RE = re.compile(r"/lot/([^/]+)/", re.IGNORECASE)

NULL_MARKER = r"\N"


def none_if_unknown(x: Any) -> Optional[str]:
    if x is None:
        return None
    s = str(x).strip()
    if s == "" or s.lower() in {"nan", "none"} or s == "?":
        return None
    return s


def norm_make(x: Any) -> Optional[str]:
    s = none_if_unknown(x)
    if not s:
        return None
    up = s.upper()
    if up in ACRONYMS:
        return up
    if s.isupper():
        return s.title()
    return s.strip()


def parse_bool_yesno(x: Any) -> Optional[bool]:
    s = none_if_unknown(x)
    if not s:
        return None
    t = s.strip().lower()
    if t in {"yes", "y", "true", "t", "1"}:
        return True
    if t in {"no", "n", "false", "f", "0"}:
        return False
    return None


def parse_int(x: Any) -> Optional[int]:
    s = none_if_unknown(x)
    if not s:
        return None
    s2 = s.replace(",", "")
    m = re.search(r"-?\d+", s2)
    if not m:
        return None
    try:
        return int(m.group(0))
    except ValueError:
        return None


def parse_smallint(x: Any) -> Optional[int]:
    v = parse_int(x)
    if v is None:
        return None
    if v <= 0 or v > 32767:
        return None
    return v


def parse_year(x: Any) -> Optional[int]:
    v = parse_int(x)
    if v is None:
        return None
    if v < 1900 or v > 2100:
        return None
    return v


def parse_float(x: Any) -> Optional[float]:
    s = none_if_unknown(x)
    if not s:
        return None
    s2 = s.replace(",", "").replace("$", "")
    m = re.search(r"-?\d+(\.\d+)?", s2)
    if not m:
        return None
    try:
        return float(m.group(0))
    except ValueError:
        return None


def parse_engine_capacity_l(x: Any) -> Optional[float]:
    v = parse_float(x)
    if v is None or v <= 0:
        return None
    if v < 0.1 or v > 20:
        return None
    return v


def parse_price(x: Any) -> Optional[float]:
    v = parse_float(x)
    if v is None:
        return None
    if v < 0:
        return None
    return v


def parse_date_any(x: Any) -> Optional[date]:
    """Accepts YYYY-MM, YYYY-MM-DD, DD-MM-YYYY."""
    s = none_if_unknown(x)
    if not s:
        return None

    s = s.strip()
    try:
        if re.fullmatch(r"\d{4}-\d{2}$", s):
            return datetime.strptime(s + "-01", "%Y-%m-%d").date()
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}$", s):
            return datetime.strptime(s, "%Y-%m-%d").date()
        if re.fullmatch(r"\d{2}-\d{2}-\d{4}$", s):
            return datetime.strptime(s, "%d-%m-%Y").date()
    except ValueError:
        return None
    return None


def clean_vin(vin_raw: Any) -> Tuple[Optional[str], Optional[str]]:
    raw = none_if_unknown(vin_raw)
    if not raw:
        return None, None
    s = raw.strip().upper()
    m = VIN_RE.search(s)
    if m:
        return m.group(1).upper(), raw
    return None, raw


def lot_code_from_url(url: str) -> Optional[str]:
    if not url:
        return None
    m = LOT_RE.search(url)
    return m.group(1) if m else None


def norm_unit(u: Any) -> Optional[str]:
    s = none_if_unknown(u)
    if not s:
        return None
    t = s.strip().lower()
    if t in {"kilometre", "kilometer", "km"}:
        return "km"
    if t in {"miles", "mile", "mi"}:
        return "miles"
    return None


def parse_odometer(reading: Any, unit: Any) -> Tuple[Optional[int], Optional[str], Optional[int], Optional[str], Optional[bool]]:
    raw = none_if_unknown(reading)
    u = norm_unit(unit)

    if not raw:
        return None, u, None, None, None

    s = raw.replace(",", "")
    m = re.search(r"\d+", s)
    value = int(m.group(0)) if m else None

    note = None
    if m:
        tail = s[m.end():].strip()
        if tail:
            note = tail.strip(" -")

    discrepancy = True if "discrep" in s.lower() else None

    km_value = None
    if value is not None and u == "km":
        km_value = value
    elif value is not None and u == "miles":
        km_value = int(round(value * 1.60934))

    return value, u, km_value, note, discrepancy


def normalize_service_history(x: Any) -> Tuple[Optional[str], Optional[str]]:
    s = none_if_unknown(x)
    if not s:
        return None, None
    t = s.strip().lower()
    if t == "yes":
        return "yes", None
    if t.startswith("yes"):
        return "yes", s
    if t == "no":
        return "no", None
    if t == "partial":
        return "partial", None
    if t == "unknown":
        return "unknown", None
    return None, s


def normalize_engine_turns_over(x: Any) -> Tuple[Optional[bool], Optional[str]]:
    s = none_if_unknown(x)
    if not s:
        return None, None
    t = s.strip().lower()
    if t == "yes":
        return True, None
    if t.startswith("yes"):
        return True, s
    if t == "no":
        return False, None
    if t.startswith("no"):
        return False, s
    return None, s


_SEATS_RANGE_RE = re.compile(r"(\d+)\s*-\s*complies\s*to\s*(\d+)", re.IGNORECASE)
_SEATS_SLASH_RE = re.compile(r"(\d+)\s*/\s*(\d+)")


def parse_seats(x: Any) -> Optional[int]:
    s = none_if_unknown(x)
    if not s:
        return None

    if s.strip().lower() == "solo":
        return 1

    m = _SEATS_RANGE_RE.search(s)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        return max(a, b) if max(a, b) > 0 else None

    m = _SEATS_SLASH_RE.search(s)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        return max(a, b) if max(a, b) > 0 else None

    return parse_smallint(s)


def clean_text(x: Any) -> Optional[str]:
    s = none_if_unknown(x)
    if not s:
        return None
    return re.sub(r"\s+", " ", s).strip()


# ----------------------------
# SQL (split into single-command statements)
# ----------------------------

UPSERT_LISTINGS_SQL = """
INSERT INTO listings (url, lot_code, last_seen_at)
SELECT url, lot_code, now()
FROM stg.sold_cars
ON CONFLICT (url) DO UPDATE
SET lot_code = COALESCE(EXCLUDED.lot_code, listings.lot_code),
    last_seen_at = now();
"""

UPSERT_VEHICLE_SQL = """
INSERT INTO listing_vehicle (
    listing_id, year, make, model, variant,
    body_type, seats,
    build_date, compliance_date,
    vin_clean, vin_raw,
    registration_no, registration_state, registration_expiry_date, plates_count,
    cylinders, engine_capacity_l, fuel_type, transmission,
    odometer_value, odometer_unit, odometer_km, odometer_note, odometer_discrepancy,
    exterior_colour, interior_colour,
    has_key, has_spare_key, has_owners_manual,
    service_history, service_history_note,
    engine_turns_over, engine_turns_over_note,
    location,
    raw,
    updated_at
)
SELECT
    l.listing_id, s.year, s.make, s.model, s.variant,
    s.body_type, s.seats,
    s.build_date, s.compliance_date,
    s.vin_clean, s.vin_raw,
    s.registration_no, s.registration_state, s.registration_expiry_date, s.plates_count,
    s.cylinders, s.engine_capacity_l, s.fuel_type, s.transmission,
    s.odometer_value, s.odometer_unit, s.odometer_km, s.odometer_note, s.odometer_discrepancy,
    s.exterior_colour, s.interior_colour,
    s.has_key, s.has_spare_key, s.has_owners_manual,
    s.service_history, s.service_history_note,
    s.engine_turns_over, s.engine_turns_over_note,
    s.location,
    s.raw,
    now()
FROM stg.sold_cars s
JOIN listings l ON l.url = s.url
ON CONFLICT (listing_id) DO UPDATE SET
    year = EXCLUDED.year,
    make = EXCLUDED.make,
    model = EXCLUDED.model,
    variant = EXCLUDED.variant,
    body_type = EXCLUDED.body_type,
    seats = EXCLUDED.seats,
    build_date = EXCLUDED.build_date,
    compliance_date = EXCLUDED.compliance_date,
    vin_clean = EXCLUDED.vin_clean,
    vin_raw = EXCLUDED.vin_raw,
    registration_no = EXCLUDED.registration_no,
    registration_state = EXCLUDED.registration_state,
    registration_expiry_date = EXCLUDED.registration_expiry_date,
    plates_count = EXCLUDED.plates_count,
    cylinders = EXCLUDED.cylinders,
    engine_capacity_l = EXCLUDED.engine_capacity_l,
    fuel_type = EXCLUDED.fuel_type,
    transmission = EXCLUDED.transmission,
    odometer_value = EXCLUDED.odometer_value,
    odometer_unit = EXCLUDED.odometer_unit,
    odometer_km = EXCLUDED.odometer_km,
    odometer_note = EXCLUDED.odometer_note,
    odometer_discrepancy = EXCLUDED.odometer_discrepancy,
    exterior_colour = EXCLUDED.exterior_colour,
    interior_colour = EXCLUDED.interior_colour,
    has_key = EXCLUDED.has_key,
    has_spare_key = EXCLUDED.has_spare_key,
    has_owners_manual = EXCLUDED.has_owners_manual,
    service_history = EXCLUDED.service_history,
    service_history_note = EXCLUDED.service_history_note,
    engine_turns_over = EXCLUDED.engine_turns_over,
    engine_turns_over_note = EXCLUDED.engine_turns_over_note,
    location = EXCLUDED.location,
    raw = EXCLUDED.raw,
    updated_at = now();
"""

INSERT_SNAPSHOT_SQL = """
INSERT INTO listing_snapshot (listing_id, run_id, status, event_date, bids, price, scraped_at, raw)
SELECT
    l.listing_id,
    %(run_id)s,
    'sold'::listing_status,
    s.sold_date,
    s.bids,
    s.price,
    now(),
    s.raw
FROM stg.sold_cars s
JOIN listings l ON l.url = s.url
ON CONFLICT (listing_id, run_id) DO NOTHING;
"""

STG_COLUMNS = [
    "url",
    "lot_code",
    "year",
    "make",
    "model",
    "variant",
    "body_type",
    "seats",
    "build_date",
    "compliance_date",
    "vin_clean",
    "vin_raw",
    "registration_no",
    "registration_state",
    "registration_expiry_date",
    "plates_count",
    "cylinders",
    "engine_capacity_l",
    "fuel_type",
    "transmission",
    "odometer_value",
    "odometer_unit",
    "odometer_km",
    "odometer_note",
    "odometer_discrepancy",
    "exterior_colour",
    "interior_colour",
    "has_key",
    "has_spare_key",
    "has_owners_manual",
    "service_history",
    "service_history_note",
    "engine_turns_over",
    "engine_turns_over_note",
    "location",
    "sold_date",
    "bids",
    "price",
    "raw",
]


def _pg_cell(v: Any) -> str:
    if v is None:
        return NULL_MARKER
    if isinstance(v, bool):
        return "t" if v else "f"
    if isinstance(v, (datetime, date)):
        return v.date().isoformat() if isinstance(v, datetime) else v.isoformat()
    return str(v)


def iter_clean_rows(csv_path: Path, limit: int = 0) -> Iterable[Dict[str, Any]]:
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        n = 0
        for row in reader:
            if limit and n >= limit:
                break

            url = clean_text(row.get("url"))
            if not url:
                continue

            vin_clean, vin_raw = clean_vin(row.get("VIN"))
            odo_val, odo_unit, odo_km, odo_note, odo_disc = parse_odometer(
                row.get("Indicated Odometer Reading"),
                row.get("Odometer Measurement"),
            )
            service_norm, service_note = normalize_service_history(row.get("Service History"))
            eto_bool, eto_note = normalize_engine_turns_over(row.get("Engine Turns Over"))

            out: Dict[str, Any] = {
                "url": url,
                "lot_code": lot_code_from_url(url),
                "year": parse_year(row.get("year")),
                "make": norm_make(row.get("make")),
                "model": clean_text(row.get("model")),
                "variant": clean_text(row.get("variant")),
                "body_type": clean_text(row.get("Body Type")),
                "seats": parse_seats(row.get("No. of Seats")),
                "build_date": parse_date_any(row.get("Build Date")),
                "compliance_date": parse_date_any(row.get("Compliance Date")),
                "vin_clean": vin_clean,
                "vin_raw": vin_raw,
                "registration_no": clean_text(row.get("Registration No")),
                "registration_state": clean_text(row.get("Registration State")),
                "registration_expiry_date": parse_date_any(row.get("Registration Expiry Date")),
                "plates_count": parse_smallint(row.get("No. of Plates")),
                "cylinders": parse_smallint(row.get("No. of Cylinders")),
                "engine_capacity_l": parse_engine_capacity_l(row.get("Engine Capacity")),
                "fuel_type": clean_text(row.get("Fuel Type")),
                "transmission": clean_text(row.get("Transmission")),
                "odometer_value": odo_val,
                "odometer_unit": odo_unit,
                "odometer_km": odo_km,
                "odometer_note": odo_note,
                "odometer_discrepancy": odo_disc,
                "exterior_colour": clean_text(row.get("Exterior Colour")),
                "interior_colour": clean_text(row.get("Interior Colour")),
                "has_key": parse_bool_yesno(row.get("Key")),
                "has_spare_key": parse_bool_yesno(row.get("Spare Key")),
                "has_owners_manual": parse_bool_yesno(row.get("Owners Manual")),
                "service_history": service_norm,
                "service_history_note": service_note,
                "engine_turns_over": eto_bool,
                "engine_turns_over_note": eto_note,
                "location": clean_text(row.get("Location")),
                "sold_date": parse_date_any(row.get("date")),
                "bids": parse_int(row.get("bids")),
                "price": parse_price(row.get("price")),
            }

            raw_dict: Dict[str, Any] = {}
            for k, v in row.items():
                if v is None:
                    raw_dict[k] = None
                else:
                    vv = v.strip() if isinstance(v, str) else v
                    raw_dict[k] = None if vv == "" else vv
            out["raw"] = json.dumps(raw_dict, ensure_ascii=False)

            n += 1
            yield out


def write_staging_csv(rows: Iterable[Dict[str, Any]], staging_path: Path) -> int:
    staging_path.parent.mkdir(parents=True, exist_ok=True)

    count = 0
    with staging_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=STG_COLUMNS,
            extrasaction="ignore",
            quoting=csv.QUOTE_MINIMAL,
        )
        writer.writeheader()

        for r in rows:
            out_row = {k: _pg_cell(r.get(k)) for k in STG_COLUMNS}
            writer.writerow(out_row)
            count += 1

    return count


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default="/opt/grays/GraysWebScraping_v2/CSV_data/sold_cars.csv")
    ap.add_argument("--db", default="postgresql://graysdb@127.0.0.1:5432/grays")
    ap.add_argument("--limit", type=int, default=0, help="0 = all rows")
    ap.add_argument("--staging", default="/var/lib/grays/stg_sold_cars_clean.csv")
    args = ap.parse_args()

    csv_path = Path(args.csv)
    if not csv_path.exists():
        raise SystemExit(f"CSV not found: {csv_path}")

    staging_path = Path(args.staging)

    # 1) Clean -> staging CSV
    rows_iter = iter_clean_rows(csv_path, limit=args.limit)
    row_count = write_staging_csv(rows_iter, staging_path)

    source_mtime = datetime.fromtimestamp(csv_path.stat().st_mtime)

    # 2) Load staging -> normalized tables
    with psycopg.connect(args.db, autocommit=False) as conn:
        # Create ETL run first
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO etl_runs (run_type, source_path, source_mtime, row_count, status)
                VALUES (%s, %s, %s, %s, 'running')
                RETURNING run_id
                """,
                ("sold_cars", str(csv_path), source_mtime, int(row_count)),
            )
            run_id = cur.fetchone()[0]
        conn.commit()

        try:
            with conn.cursor() as cur:
                cur.execute("TRUNCATE stg.sold_cars;")

                cols = ", ".join(STG_COLUMNS)
                copy_sql = (
                    f"COPY stg.sold_cars ({cols}) FROM STDIN "
                    f"WITH (FORMAT CSV, HEADER TRUE, NULL '{NULL_MARKER}')"
                )
                with cur.copy(copy_sql) as copy:
                    with staging_path.open("rb") as f:
                        while True:
                            chunk = f.read(1024 * 1024)
                            if not chunk:
                                break
                            copy.write(chunk)

                # IMPORTANT: execute each SQL command separately (psycopg3 prepared statements limitation)
                cur.execute(UPSERT_LISTINGS_SQL)
                cur.execute(UPSERT_VEHICLE_SQL)
                cur.execute(INSERT_SNAPSHOT_SQL, {"run_id": run_id})

                cur.execute(
                    "UPDATE etl_runs SET finished_at=now(), status='success' WHERE run_id=%s",
                    (run_id,),
                )
            conn.commit()

        except Exception:
            conn.rollback()
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE etl_runs SET finished_at=now(), status='failed' WHERE run_id=%s",
                    (run_id,),
                )
            conn.commit()
            raise

    print(f"OK: loaded {row_count} sold rows into Postgres (run_id={run_id}).")
    print(f"Staging CSV: {staging_path}")


if __name__ == "__main__":
    main()


