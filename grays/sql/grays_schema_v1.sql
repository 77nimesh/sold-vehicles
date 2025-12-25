-- Option B schema: listings + listing_vehicle + listing_snapshot (+ staging + etl_runs)

CREATE SCHEMA IF NOT EXISTS stg;

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'listing_status') THEN
        CREATE TYPE listing_status AS ENUM ('sold','running','referred','cancelled','unknown');
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS etl_runs (
    run_id       BIGSERIAL PRIMARY KEY,
    run_type     TEXT NOT NULL,                 -- e.g. 'sold_cars'
    started_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at  TIMESTAMPTZ,
    source_path  TEXT,
    source_mtime TIMESTAMPTZ,
    row_count    INTEGER,
    status       TEXT NOT NULL DEFAULT 'running', -- running/success/failed
    error        TEXT
);

CREATE TABLE IF NOT EXISTS listings (
    listing_id    BIGSERIAL PRIMARY KEY,
    source        TEXT NOT NULL DEFAULT 'grays',
    url           TEXT NOT NULL UNIQUE,
    lot_code      TEXT,
    first_seen_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_seen_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_listings_lot_code ON listings(lot_code);

CREATE TABLE IF NOT EXISTS listing_vehicle (
    listing_id                BIGINT PRIMARY KEY REFERENCES listings(listing_id) ON DELETE CASCADE,

    year                      SMALLINT,
    make                      TEXT,
    model                     TEXT,
    variant                   TEXT,

    body_type                 TEXT,
    seats                     SMALLINT,

    build_date                DATE,
    compliance_date           DATE,

    vin_clean                 CHAR(17),
    vin_raw                   TEXT,

    registration_no           TEXT,
    registration_state        TEXT,
    registration_expiry_date  DATE,
    plates_count              SMALLINT,

    cylinders                 SMALLINT,
    engine_capacity_l         NUMERIC(4,1),
    fuel_type                 TEXT,
    transmission              TEXT,

    odometer_value            INTEGER,
    odometer_unit             TEXT,
    odometer_km               INTEGER,
    odometer_note             TEXT,
    odometer_discrepancy      BOOLEAN,

    exterior_colour           TEXT,
    interior_colour           TEXT,

    has_key                   BOOLEAN,
    has_spare_key             BOOLEAN,
    has_owners_manual         BOOLEAN,

    service_history           TEXT,   -- yes/no/partial/unknown
    service_history_note      TEXT,

    engine_turns_over         BOOLEAN,
    engine_turns_over_note    TEXT,

    location                  TEXT,

    raw                       JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at                TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_vehicle_make_model ON listing_vehicle(make, model);
CREATE INDEX IF NOT EXISTS idx_vehicle_year ON listing_vehicle(year);
CREATE INDEX IF NOT EXISTS idx_vehicle_vin_clean ON listing_vehicle(vin_clean);

CREATE TABLE IF NOT EXISTS listing_snapshot (
    snapshot_id  BIGSERIAL PRIMARY KEY,
    listing_id   BIGINT NOT NULL REFERENCES listings(listing_id) ON DELETE CASCADE,
    run_id       BIGINT NOT NULL REFERENCES etl_runs(run_id) ON DELETE CASCADE,

    status       listing_status NOT NULL,
    event_date   DATE,                 -- your CSV "date" (sold date)
    bids         INTEGER,
    price        NUMERIC(12,2),

    scraped_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    raw          JSONB NOT NULL DEFAULT '{}'::jsonb,

    UNIQUE(listing_id, run_id)
);

CREATE INDEX IF NOT EXISTS idx_snapshot_status_date ON listing_snapshot(status, event_date DESC);
CREATE INDEX IF NOT EXISTS idx_snapshot_scraped_at ON listing_snapshot(scraped_at DESC);

-- Staging table for cleaned sold_cars imports (truncate + reload each run)
CREATE TABLE IF NOT EXISTS stg.sold_cars (
    url                      TEXT PRIMARY KEY,
    lot_code                 TEXT,

    year                     SMALLINT,
    make                     TEXT,
    model                    TEXT,
    variant                  TEXT,

    body_type                TEXT,
    seats                    SMALLINT,

    build_date               DATE,
    compliance_date          DATE,

    vin_clean                CHAR(17),
    vin_raw                  TEXT,

    registration_no          TEXT,
    registration_state       TEXT,
    registration_expiry_date DATE,
    plates_count             SMALLINT,

    cylinders                SMALLINT,
    engine_capacity_l        NUMERIC(4,1),
    fuel_type                TEXT,
    transmission             TEXT,

    odometer_value           INTEGER,
    odometer_unit            TEXT,
    odometer_km              INTEGER,
    odometer_note            TEXT,
    odometer_discrepancy     BOOLEAN,

    exterior_colour          TEXT,
    interior_colour          TEXT,

    has_key                  BOOLEAN,
    has_spare_key            BOOLEAN,
    has_owners_manual        BOOLEAN,

    service_history          TEXT,
    service_history_note     TEXT,

    engine_turns_over        BOOLEAN,
    engine_turns_over_note   TEXT,

    location                 TEXT,

    sold_date                DATE,
    bids                     INTEGER,
    price                    NUMERIC(12,2),

    raw                      JSONB NOT NULL DEFAULT '{}'::jsonb
);
