"""End-to-end tests on the fixtures: staging, quarantine, joins, idempotent load."""
import sqlite3

import pandas as pd

import run_pipeline
from src import config
from src.extract.fixture_session import FixtureSession
from src.transform import enrich, stage_usgs


def fact(db):
    with sqlite3.connect(db) as con:
        return pd.read_sql("SELECT * FROM fact_earthquake", con)


def fingerprints(db):
    from src.load.warehouse import fingerprints as fp
    con = sqlite3.connect(db)
    try:
        return fp(con)
    finally:
        con.close()


def test_rerun_changes_nothing(data_dir):
    assert run_pipeline.main(["--fixtures", "--data-dir", str(data_dir)]) == 0
    first = fingerprints(config.WAREHOUSE_PATH)
    assert run_pipeline.main(["--fixtures", "--data-dir", str(data_dir)]) == 0   # incremental
    assert run_pipeline.main(["--fixtures", "--data-dir", str(data_dir), "--skip-extract"]) == 0
    assert fingerprints(config.WAREHOUSE_PATH) == first
    f = fact(config.WAREHOUSE_PATH)
    assert f["event_key"].is_unique


def test_revised_event_updates_row_not_appends(data_dir):
    assert run_pipeline.main(["--fixtures", "--data-dir", str(data_dir)]) == 0
    before = fact(config.WAREHOUSE_PATH)
    revised = FixtureSession(events_file="usgs_events_revised.geojson")
    assert run_pipeline.main(["--data-dir", str(data_dir)], session=revised) == 0
    after = fact(config.WAREHOUSE_PATH)
    assert len(after) == len(before) + 1                       # only the new event is added
    assert after["event_key"].is_unique
    assert after.set_index("event_key").loc["fx00900", "magnitude"] == 7.9


def test_quarantine_has_reasons_and_counts_add_up(data_dir):
    assert run_pipeline.main(["--fixtures", "--data-dir", str(data_dir)]) == 0
    with sqlite3.connect(config.WAREHOUSE_PATH) as con:
        q = pd.read_sql("SELECT * FROM quarantine", con)
        dq = pd.read_sql("SELECT * FROM dq_result", con)
        n_fact = con.execute("SELECT COUNT(*) FROM fact_earthquake").fetchone()[0]
        n_stg = con.execute("SELECT COUNT(*) FROM stg_usgs_event").fetchone()[0]
    assert set(q.loc[q.source == "usgs", "record_id"]) == {"fx00950", "fx00951", "fx00952",
                                                           "fx00953"}
    assert q["reason"].str.len().gt(0).all()
    assert n_fact + (q.source == "usgs").sum() == n_stg
    assert (dq.loc[dq.kind == "row_count", "status"] == "pass").all()
    assert (dq.loc[dq.kind == "relationships", "status"] == "pass").all()


def test_staging_keeps_latest_revision(tmp_path):
    import json
    a = {"features": [{"id": "e1", "properties": {"time": 1, "updated": 10, "mag": 4.1},
                       "geometry": {"coordinates": [35, 34, 10]}}]}
    b = {"features": [{"id": "e1", "properties": {"time": 1, "updated": 20, "mag": 4.4},
                       "geometry": {"coordinates": [35, 34, 10]}}]}
    (tmp_path / "a.geojson").write_text(json.dumps(a))
    (tmp_path / "b.geojson").write_text(json.dumps(b))
    df, stats = stage_usgs.stage([str(tmp_path / "a.geojson"), str(tmp_path / "b.geojson")])
    assert len(df) == 1 and df.loc[0, "magnitude"] == 4.4 and stats["duplicates_removed"] == 1
    assert df.loc[0, "mag_type"] == "unknown"          # missing type -> 'unknown'


def test_wikipedia_match_picks_closest_magnitude():
    """Real case: on 6 Feb 2023 Wikipedia lists M7.8 and M7.6; USGS has 7.8 and 7.5.
    A third Wikipedia row (M5.9) has no candidate within 1 magnitude unit."""
    wiki = pd.DataFrame([
        {"wiki_row_id": "w1", "year": 2023, "month": 2, "day": 6, "latitude": 37.2,
         "longitude": 37.0, "magnitude": 7.8},
        {"wiki_row_id": "w2", "year": 2023, "month": 2, "day": 6, "latitude": 38.04,
         "longitude": 37.23, "magnitude": 7.6},
        {"wiki_row_id": "w3", "year": 2023, "month": 2, "day": 6, "latitude": 37.3,
         "longitude": 37.1, "magnitude": 5.9}])
    ev = pd.DataFrame([
        {"event_id": "second", "time_utc": "2023-02-06T10:24:00Z", "latitude": 38.01,
         "longitude": 37.20, "magnitude": 7.5, "mag_type": "mww"},
        {"event_id": "main", "time_utc": "2023-02-06T01:17:00Z", "latitude": 37.2,
         "longitude": 37.0, "magnitude": 7.8, "mag_type": "mww"},
        {"event_id": "far", "time_utc": "2023-02-06T05:00:00Z", "latitude": 41.0,
         "longitude": 29.0, "magnitude": 8.0, "mag_type": "mww"}])
    out = enrich.match_wikipedia(wiki, ev, []).set_index("wiki_row_id")
    assert len(out) == 3
    assert out.loc["w1", "matched_event_id"] == "main"
    assert out.loc["w2", "matched_event_id"] == "second"
    assert out.loc["w3", "matched_event_id"] is None or pd.isna(out.loc["w3", "matched_event_id"])
