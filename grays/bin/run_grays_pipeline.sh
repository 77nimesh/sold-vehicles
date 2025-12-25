#!/usr/bin/env bash
set -euo pipefail

SCRAPER_DIR="/opt/grays/GraysWebScraping_v2"
PY="$SCRAPER_DIR/.venv/bin/python"

CSV="$SCRAPER_DIR/CSV_data/sold_cars.csv"
DB="postgresql://graysdb@127.0.0.1:5432/grays"

echo "[$(date -Is)] === PIPELINE START ==="

cd "$SCRAPER_DIR"

echo "[$(date -Is)] Running scraper..."
$PY "$SCRAPER_DIR/main.py"

# ---- Safety checks before ETL ----
echo "[$(date -Is)] Checking CSV before ETL..."
if [[ ! -f "$CSV" ]]; then
  echo "[$(date -Is)] ERROR: CSV not found: $CSV"
  exit 2
fi

# must have at least header + 1 row
if [[ $(wc -l < "$CSV") -lt 2 ]]; then
  echo "[$(date -Is)] ERROR: CSV seems empty (less than 2 lines): $CSV"
  exit 3
fi

# basic header check (adjust if your columns differ)
HEADER="$(head -n 1 "$CSV")"
if [[ "$HEADER" != *"url"* ]] || [[ "$HEADER" != *"price"* ]]; then
  echo "[$(date -Is)] ERROR: CSV header doesn't look right: $HEADER"
  exit 4
fi

echo "[$(date -Is)] Running ETL (sold_cars.csv -> Postgres)..."
$PY "/opt/grays/etl/load_sold_cars_to_pg.py" --csv "$CSV" --db "$DB"

echo "[$(date -Is)] === PIPELINE END ==="
