-- Star schema of the warehouse (SQLite).
-- Grain of the fact table: ONE ROW PER USGS EARTHQUAKE EVENT (event_id),
-- magnitude >= 4, inside the Lebanon-Turkey-Cyprus bounding box, since 2000.
-- Keys are the sources' own stable identifiers (USGS event id, GeoNames id,
-- YYYYMMDD date), so a re-run maps every row to the same key: loading is an
-- upsert, revised events update their row, and nothing is ever duplicated.

CREATE TABLE IF NOT EXISTS dim_date (
    date_key      INTEGER PRIMARY KEY,         -- YYYYMMDD
    full_date     TEXT NOT NULL,
    year          INTEGER NOT NULL,
    quarter       INTEGER NOT NULL,
    month         INTEGER NOT NULL,
    month_name    TEXT NOT NULL,
    day           INTEGER NOT NULL,
    day_of_week   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dim_place (
    place_key     INTEGER PRIMARY KEY,         -- GeoNames geonameid
    name          TEXT NOT NULL,
    ascii_name    TEXT,
    country_code  TEXT NOT NULL,               -- LB, TR, CY
    admin1_code   TEXT,
    feature_code  TEXT,
    latitude      REAL NOT NULL,
    longitude     REAL NOT NULL,
    population    INTEGER,
    is_town       INTEGER NOT NULL             -- population >= 10,000 (BR4)
);

CREATE TABLE IF NOT EXISTS dim_magnitude_type (
    mag_type_key  TEXT PRIMARY KEY,            -- e.g. mb, mwr, mww
    description   TEXT NOT NULL,
    family        TEXT NOT NULL                -- moment / body-wave / surface-wave / local / other
);

CREATE TABLE IF NOT EXISTS fact_earthquake (
    event_key            TEXT PRIMARY KEY,     -- USGS event id
    date_key             INTEGER NOT NULL REFERENCES dim_date(date_key),
    place_key            INTEGER NOT NULL REFERENCES dim_place(place_key),  -- nearest place
    mag_type_key         TEXT NOT NULL REFERENCES dim_magnitude_type(mag_type_key),
    time_utc             TEXT NOT NULL,
    latitude             REAL NOT NULL,
    longitude            REAL NOT NULL,
    depth_km             REAL,
    magnitude            REAL NOT NULL,
    mag_class            TEXT NOT NULL,        -- BR3
    distance_to_place_km REAL NOT NULL,        -- BR1
    in_study_area        INTEGER NOT NULL,     -- BR2
    usgs_place_text      TEXT,
    review_status        TEXT,
    tsunami              INTEGER,
    felt_reports         INTEGER,
    significance         INTEGER,
    updated_utc          TEXT,
    url                  TEXT
);
CREATE INDEX IF NOT EXISTS ix_fact_date  ON fact_earthquake(date_key);
CREATE INDEX IF NOT EXISTS ix_fact_place ON fact_earthquake(place_key);

-- Bridge (many-to-many): towns within 50 km of each event (BR4).
CREATE TABLE IF NOT EXISTS bridge_event_town (
    event_key    TEXT NOT NULL REFERENCES fact_earthquake(event_key),
    place_key    INTEGER NOT NULL REFERENCES dim_place(place_key),
    distance_km  REAL NOT NULL,
    PRIMARY KEY (event_key, place_key)
);

-- Historical events from Wikipedia, compared with USGS (BR5).
CREATE TABLE IF NOT EXISTS hist_earthquake (
    hist_key           TEXT PRIMARY KEY,       -- page-table-row
    year               INTEGER NOT NULL,
    month              INTEGER,
    day                INTEGER,
    date_text          TEXT,
    place_text         TEXT,
    latitude           REAL,
    longitude          REAL,
    coord_source       TEXT,                   -- table / geonames_name / NULL
    magnitude          REAL NOT NULL,
    mag_scale          TEXT NOT NULL,          -- mw, ms, ml, mb, unknown
    mag_approximate    INTEGER NOT NULL,
    deaths             REAL,
    matched_event_key  TEXT REFERENCES fact_earthquake(event_key),
    match_distance_km  REAL,
    match_day_diff     INTEGER,
    usgs_magnitude     REAL,
    usgs_mag_type      TEXT
);

CREATE TABLE IF NOT EXISTS quarantine (
    quarantine_id INTEGER PRIMARY KEY,
    run_id        TEXT NOT NULL,
    source        TEXT NOT NULL,
    record_id     TEXT,
    test_name     TEXT NOT NULL,
    reason        TEXT NOT NULL,
    payload       TEXT
);

CREATE TABLE IF NOT EXISTS meta_wiki_table (
    page          TEXT NOT NULL,
    table_index   INTEGER NOT NULL,
    rows          INTEGER NOT NULL,
    columns       TEXT,
    kept          INTEGER NOT NULL,
    reason        TEXT,
    columns_used  TEXT,
    PRIMARY KEY (page, table_index)
);

-- Audit tables: one row per run / per test per run (these grow on purpose).
CREATE TABLE IF NOT EXISTS run_log (
    run_id        TEXT PRIMARY KEY,
    started_utc   TEXT NOT NULL,
    ended_utc     TEXT,
    status        TEXT NOT NULL,
    mode          TEXT,
    rows_extracted INTEGER,
    rows_loaded   INTEGER,
    rows_quarantined INTEGER,
    details       TEXT
);

CREATE TABLE IF NOT EXISTS dq_result (
    run_id        TEXT NOT NULL,
    test_name     TEXT NOT NULL,
    source        TEXT NOT NULL,
    kind          TEXT,
    severity      TEXT NOT NULL,
    description   TEXT,
    rows_tested   INTEGER,
    failed_rows   INTEGER,
    status        TEXT NOT NULL,
    PRIMARY KEY (run_id, test_name)
);
