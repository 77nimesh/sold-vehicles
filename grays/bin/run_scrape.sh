#!/usr/bin/env bash
set -euo pipefail
cd /opt/grays/GraysWebScraping_v2

# If another run is already in progress, exit cleanly (not an error)
exec /usr/bin/flock -n /var/lock/grays-scrape.lock \
  /opt/grays/GraysWebScraping_v2/.venv/bin/python /opt/grays/GraysWebScraping_v2/main.py || exit 0
