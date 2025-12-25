#!/usr/bin/env bash
set -euo pipefail

RCLONE="/usr/bin/rclone"
CONF="/home/graysapp/.config/rclone/rclone.conf"
REMOTE="onedrive:GraysBackups/pi5/postgres"
LOCAL_DIR="/srv/backups/grays"

latest_local="$(ls -1t "$LOCAL_DIR"/pi5_grays_full_*.dump | head -n 1 | xargs -n1 basename)"
echo "Latest local:  $latest_local"

if sudo -u graysapp "$RCLONE" --config "$CONF" lsf "$REMOTE" | grep -qx "$latest_local"; then
  echo "✅ Remote has latest backup: $latest_local"
  exit 0
else
  echo "❌ Remote missing latest backup: $latest_local"
  exit 2
fi
