#!/usr/bin/env bash
set -euo pipefail

BACKUP_DIR="/srv/backups/grays"
DB_URL="postgresql://graysdb@127.0.0.1:5432/grays"

TS="$(date +'%Y-%m-%d_%H%M%S')"
HOST="$(hostname -s)"

FULL_OUT="${BACKUP_DIR}/${HOST}_grays_full_${TS}.dump"
SCHEMA_OUT="${BACKUP_DIR}/${HOST}_grays_schema_${TS}.sql.gz"
LOG_OUT="${BACKUP_DIR}/backup_${TS}.log"

# Ensure dir exists
mkdir -p "$BACKUP_DIR"

echo "[$(date -Is)] Backup START" | tee -a "$LOG_OUT"
echo "DB_URL=$DB_URL" >> "$LOG_OUT"
echo "BACKUP_DIR=$BACKUP_DIR" >> "$LOG_OUT"

# Full backup (custom format)
echo "[$(date -Is)] Running pg_dump (custom format)..." | tee -a "$LOG_OUT"
pg_dump "$DB_URL" -Fc -f "$FULL_OUT" >> "$LOG_OUT" 2>&1

# Schema-only backup (plain SQL, gzipped)
echo "[$(date -Is)] Running pg_dump (schema-only)..." | tee -a "$LOG_OUT"
pg_dump "$DB_URL" --schema-only | gzip -c > "$SCHEMA_OUT"

# Basic integrity check: list dump contents
echo "[$(date -Is)] Verifying dump with pg_restore -l ..." | tee -a "$LOG_OUT"
pg_restore -l "$FULL_OUT" >/dev/null

# Retention: delete old backups/logs older than 14 days
echo "[$(date -Is)] Retention: removing files older than 14 days..." | tee -a "$LOG_OUT"
find "$BACKUP_DIR" -type f \( -name "*_grays_full_*.dump" -o -name "*_grays_schema_*.sql.gz" -o -name "backup_*.log" \) -mtime +14 -print -delete >> "$LOG_OUT" 2>&1 || true

echo "[$(date -Is)] Backup END OK" | tee -a "$LOG_OUT"
echo "Full:   $FULL_OUT" | tee -a "$LOG_OUT"
echo "Schema: $SCHEMA_OUT" | tee -a "$LOG_OUT"
