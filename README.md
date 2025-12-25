````markdown
# Project Carry-Over Summary (for new thread)

> **Purpose of this document:**  
> This is a compact but comprehensive “handover” of everything we’ve built so far, the current state, and the next goals. Copy/paste this into the new thread so we can continue without losing context.

---

## 1) Project Goal (What we’re building)

**Goal:** A reliable, automated pipeline that:
1) Scrapes **Grays sold / referred vehicles** data  
2) Loads it into **PostgreSQL** (ETL)  
3) Exposes it via a secure **FastAPI** service (API layer)  
4) Publishes it externally via a **separate Caddy Pi** (HTTPS reverse proxy)  
5) Keeps operations safe via **backups to OneDrive**, timers, logging, and hardening.

**High-level outcome:**  
- Data updates automatically on a schedule  
- DB optimized for “latest sold per listing” queries  
- API protected by **API key**, and optionally protected further by **rate limiting / request size limits / TLS/HSTS via Caddy**  
- Pi5 hardened (Wi-Fi disabled; LAN primary; firewall restricts direct access)

---

## 2) Environment / Devices

### Pi5 (data + DB + API)
- Runs:
  - PostgreSQL database `grays`
  - Sold pipeline + ETL + `etl_runs` tracking
  - FastAPI (Uvicorn) API service
  - OneDrive backup uploader (rclone)
- IP situation resolved:
  - `eth0` had `192.168.0.60`, `wlan0` had `192.168.0.63` (dual routes)
  - Wi-Fi was permanently disabled:
    - `rfkill block wifi`
    - `dtoverlay=disable-wifi` appended in `/boot/firmware/config.txt`
  - MAC addresses confirmed:
    - `eth0: 2c:cf:67:5c:48:fa`
    - `wlan0: 2c:cf:67:5c:48:fb`
  - LAN is now the stable interface (recommended for router DHCP reservation)

### Caddy Pi (public HTTPS entry point)
- Separate Pi already running **Caddy**, port-forwarded from router on **80/443**.
- It currently proxies another API (IMEI API) and we plan to add Grays API as a **second project**.

---

## 3) Phase Progress (where we are)

We reached **Phase 6: API layer**, after completing operational reliability items.

### Completed (Key Milestones)
✅ **OneDrive backups via rclone + systemd**
- Confirmed OneDrive remote lists correctly:
  - `rclone lsd onedrive:`
  - Directory `GraysBackups` present
- Upload errors (“unauthenticated”) were fixed by ensuring systemd uses correct config/HOME.
- Upload works in service runs; verified remote listing shows `.dump` and `.sql.gz`.

✅ **systemd service hardening**
- `grays-pg-backup.service` uses:
  - `User=graysapp`, `Group=graysapp`
  - `Environment=HOME=/home/graysapp`
  - `Environment=RCLONE_CONFIG=/home/graysapp/.config/rclone/rclone.conf`
- `ExecStartPost` set correctly (and reset properly via override file when needed).

✅ **Pipeline timer + ETL**
- `grays-sold-pipeline.timer` enabled and scheduled.
- Pipeline ran and ETL succeeded (despite some scrape failures, ETL still completes).
- Verified results in DB:
  - `etl_runs` shows `success`, row counts etc.

✅ **DB performance improvements**
Created/verified indexes + trigram search:
- `idx_snapshot_sold_latest` on `listing_snapshot` for latest sold per listing (partial index for status='sold')
- `idx_snapshot_listing_scraped_desc`
- `idx_vehicle_listing_id`
- `idx_vehicle_year_make_model`
- `pg_trgm` extension + trigram GIN indexes:
  - make/model/location trgm indexes
- `ANALYZE` performed on key tables.
- Confirmed query plan uses indexes effectively:
  - Index Only Scan on `idx_snapshot_sold_latest`
  - Bitmap Index Scan on `idx_vehicle_year_make_model`
  - Execution time ~35ms for sample query.

✅ **FastAPI API works locally with API key**
- API endpoint tested locally:
  - `curl -i -H "X-API-Key: KEY" "http://127.0.0.1:8000/v1/sold/search?limit=1"`
  - Returns correct `returned:1` and a single item in `items[]`.
- Confirmed the API key auth blocks unauthorized requests:
  - 401 without key
  - 200 with key

✅ **Fixed a key API bug**
- Error was: `psycopg.errors.UndefinedColumn: column s.status does not exist`
- Root cause: query used `s.status` but CTE fields didn’t include `status` or alias mismatch
- Resolved in code (API now returns successfully)

✅ **Resolved uvicorn/systemd port mismatch**
- Observed service running on **8800** even though unit said **8000**.
- Diagnosis: old running process / prior ExecStart used different args (`app:app --app-dir ... --port 8800`).
- Fix: `daemon-reload` + restart corrected it.
- Now service listens on **0.0.0.0:8000** as intended.

✅ **Firewall (UFW) security model**
- Current UFW state on Pi5:
  - `8000/tcp ALLOW 192.168.0.51`
  - `8000/tcp DENY Anywhere`
- This matches the recommended model:
  - Only allow the **Caddy Pi’s LAN IP** to access API port directly
  - Deny everyone else on LAN from hitting 8000 directly

---

## 4) Current Services / Timers (what exists)

### PostgreSQL backup + OneDrive upload
- Service/timer:
  - `grays-pg-backup.service`
  - `grays-pg-backup.timer`
- Uses:
  - `/opt/grays/bin/backup_grays_pg.sh`
  - `/opt/grays/bin/upload_grays_backups_onedrive.sh`
- Upload script uses:
  - `--config /home/graysapp/.config/rclone/rclone.conf`
  - `--filter-from /opt/grays/bin/onedrive-backup.filter`
  - log: `/var/log/grays/onedrive-upload.log`

### Sold pipeline + ETL
- Service/timer:
  - `grays-sold-pipeline.service`
  - `grays-sold-pipeline.timer`
- Runs:
  - `/opt/grays/bin/run_grays_sold_pipeline.sh`
- Logs:
  - `/var/log/grays/pipeline-systemd.log` (permission issue occurred when script tried to `touch` it)
- DB tracking:
  - `etl_runs` table records run status / counts / timestamps

### API service
- Service:
  - `grays-api.service`
- Runs:
  - `uvicorn app.main:app --host 0.0.0.0 --port 8000`
- Environment:
  - `/opt/grays/api/.env` loaded by `EnvironmentFile`
- Tested working locally.

---

## 5) Caddy Current State (public side)

Caddyfile currently contains only the IMEI reverse proxy:

```caddyfile
nimeshgamage.tplinkdns.com {

  @imei_api {
    path /imei/code/api/v1/generate
    path /imei/code/api/v1/generate/*
  }
  handle @imei_api {
    reverse_proxy 127.0.0.1:3000
  }
}
````

### Grays API external test (currently failing with 404)

* External call tested:

  * `https://nimeshgamage.tplinkdns.com/sold-vehicles/api/v1/sold/search?limit=1`
* Response:

  * `{"detail":"Not Found"}`
* This is expected because Caddy **is not yet routing** `/sold-vehicles/api/...` to the Pi5 API.

---

## 6) The Next Work (What we need to do next)

### A) Add Grays API as a 2nd project into Caddy (on the Caddy Pi)

Goal:

* Map an external path prefix (fixed) like:

  * `/sold-vehicles/api/v1/*`
    to the Pi5 API:
* `http://192.168.0.60:8000` (LAN IP via eth0; update with your final reserved IP)

We will:

1. Add a **route matcher** in Caddyfile for Grays paths
2. `reverse_proxy` to the Pi5 API
3. Optionally strip prefix if API expects `/v1/...` instead of `/sold-vehicles/api/v1/...`
4. Reload Caddy and test with curl.

### B) Add security controls (Caddy-side + API-side)

User requested:

* ✅ **CORS** (API side) — confirm correct in `main.py`
* ✅ **Request body size limit** (Caddy side recommended)
* ✅ **Rate limit** (Caddy side recommended)
* ✅ TLS + HSTS headers (Caddy side)
* ❌ No Basic Auth (user explicitly does not want it)

We will implement:

* **Caddy request size limit** (e.g. `request_body` max_size)
* **Rate limit** (Caddy `rate_limit` if module available, or alternative strategy)
* **HSTS** headers
* Keep API key required (already working).

### C) Fix pipeline log permission issue (minor)

We saw:

* `touch: cannot touch '/var/log/grays/pipeline-systemd.log': Permission denied`

We should:

* Ensure `/var/log/grays` ownership/permissions support `graysapp`
* Or move that log writing to journal only
* Or pre-create log file with correct ownership.

### D) Router DHCP reservation cleanup

* Ensure router reserves Pi5 LAN IP based on **eth0 MAC**: `2c:cf:67:5c:48:fa`
* Avoid reservation tied to wlan0 MAC (now disabled anyway)

---

## 7) Known Good Commands (Verification)

### API local

```bash
curl -i -H "X-API-Key: API_KEY" \
"http://127.0.0.1:8000/v1/sold/search?limit=1"
```

### Check listening port

```bash
sudo ss -lntp | grep ':8000' || echo "Nothing listening on 8000"
systemctl status grays-api.service --no-pager
journalctl -u grays-api.service --no-pager -n 80
```

### DB verification

```bash
psql "postgresql://graysdb@127.0.0.1:5432/grays" -c \
"SELECT run_id, row_count, status, started_at, finished_at FROM etl_runs ORDER BY run_id DESC LIMIT 3;"
```

### Backup/Upload verification

```bash
tail -n 40 /var/log/grays/onedrive-upload.log
sudo -u graysapp rclone --config /home/graysapp/.config/rclone/rclone.conf \
lsl onedrive:GraysBackups/pi5/postgres | tail -n 10
```

### UFW (only allow Caddy Pi to 8000)

```bash
sudo ufw status
```

---

## 8) Key Paths / Files

### API

* `/opt/grays/api/app/main.py` — FastAPI endpoints + auth + queries
* `/opt/grays/api/app/db.py` — DB connection helper
* `/opt/grays/api/.env` — `API_KEY`, `DATABASE_URL`, etc.
* `/etc/systemd/system/grays-api.service` — service definition

### Pipeline

* `/opt/grays/bin/run_grays_sold_pipeline.sh` — orchestrates scrape + ETL
* `/var/log/grays/pipeline-systemd.log` — pipeline log target (permission issue to fix)

### Backups

* `/opt/grays/bin/backup_grays_pg.sh` — generates pg dumps
* `/opt/grays/bin/upload_grays_backups_onedrive.sh` — rclone upload script
* `/opt/grays/bin/onedrive-backup.filter` — controls which files upload
* `/var/log/grays/onedrive-upload.log` — upload log

### Caddy (on other Pi)

* `/etc/caddy/Caddyfile` — needs new route for Grays API

---

## 9) Important Notes / Decisions Made

* API uses **X-API-Key** header (no Basic Auth desired).
* Wi-Fi disabled permanently for stability/security on Pi5.
* UFW set to block port 8000 from LAN except the Caddy Pi.
* Public exposure should happen only via Caddy Pi reverse proxy (HTTPS).
* Grays external URL paths are fixed and should not change.

---

## 10) What I need in the new thread (to continue smoothly)

1. **Caddy Pi LAN IP** (and confirm it can reach Pi5 IP)
2. Confirm final Pi5 reserved IP (we prefer `192.168.0.60`)
3. The desired public path for Grays API on Caddy, e.g.:

   * `/sold-vehicles/api/v1/...` (already attempted)
4. Confirm if you want Caddy to:

   * pass path through as-is, OR
   * strip `/sold-vehicles/api` so backend receives `/v1/...`
5. Confirm if Caddy has rate limiting module available (if not, we’ll use alternatives)

---

## Status Summary (one line)

✅ Pipeline + DB + backups + API (local) are working.
➡️ Next step is **Caddy reverse proxy + rate limiting/request size limit + final security hardening**.

```
::contentReference[oaicite:0]{index=0}
```
