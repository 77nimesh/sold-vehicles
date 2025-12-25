#!/usr/bin/env bash
set -euo pipefail

SRC="/srv/backups/grays"
DEST="onedrive:GraysBackups/pi5/postgres"

RCLONE_CONFIG="/home/graysapp/.config/rclone/rclone.conf"
FILTER="/opt/grays/bin/onedrive-backup.filter"

LOG="/var/log/grays/onedrive-upload.log"
LOCK="/var/lock/grays-onedrive-upload.lock"

mkdir -p /var/log/grays /var/lock
touch "$LOG"

{
  echo "[$(date -Is)] OneDrive upload START"
  echo "[$(date -Is)] rclone: $(/usr/bin/rclone version | head -n 1)"

  if ! /usr/bin/flock -n "$LOCK" \
    /usr/bin/rclone copy "$SRC" "$DEST" \
      --config "$RCLONE_CONFIG" \
      --filter-from "$FILTER" \
      --max-age 3d \
      --transfers 2 \
      --checkers 4 \
      --retries 5 \
      --low-level-retries 20 \
      --timeout 2m \
      --contimeout 20s \
      --log-level INFO
  then
    rc=$?
    if [ "$rc" -eq 1 ]; then
      echo "[$(date -Is)] Upload already running (lock busy), skipping."
      exit 0
    fi
    echo "[$(date -Is)] Upload failed rc=$rc"
    exit "$rc"
  fi

  echo "[$(date -Is)] OneDrive upload END OK"
} >> "$LOG" 2>&1
