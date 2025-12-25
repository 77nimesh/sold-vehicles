#!/usr/bin/env bash
set -euo pipefail

LOG="/var/log/grays/pipeline-systemd.log"
mkdir -p /var/log/grays
touch "$LOG"
exec >>"$LOG" 2>&1

echo "[$(date -Is)] === SOLD PIPELINE START ==="

cd /opt/grays/GraysWebScraping_v2
source .venv/bin/activate

echo "[$(date -Is)] Running scraper..."
SCRAPER_CMD_HERE

echo "[$(date -Is)] Running ETL..."
/opt/grays/etl/load_sold_cars_to_pg.py \
  --db "postgresql://graysdb@127.0.0.1:5432/grays"

echo "[$(date -Is)] === SOLD PIPELINE END OK ==="
