"""One command for the whole pipeline: extract -> stage -> test -> join -> load.

    python run_pipeline.py              # incremental if a watermark exists, else full
    python run_pipeline.py --full       # re-extract everything from USGS
    python run_pipeline.py --skip-extract   # rebuild staging + warehouse from data/raw only
    python run_pipeline.py --fixtures   # offline run on the test fixtures (CI)

Every run writes logs/pipeline_<run_id>.log, a row in the run_log table and
data/output/run_summary.json. Re-running is safe: the warehouse is loaded by
upsert on stable keys, so a second run on the same raw data changes nothing.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path


def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--full", action="store_true", help="full USGS extraction (ignore watermark)")
    p.add_argument("--skip-extract", action="store_true", help="use the raw files already on disk")
    p.add_argument("--fixtures", action="store_true",
                   help="offline run on tests/fixtures (writes to a separate data folder)")
    p.add_argument("--data-dir", help="override the data folder (default: data/)")
    return p.parse_args(argv)


def setup_logging(log_dir: Path, run_id: str) -> Path:
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / f"pipeline_{run_id}.log"
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)-28s %(message)s",
                            "%Y-%m-%d %H:%M:%S")
    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(logging.INFO)
    for h in (logging.FileHandler(path, encoding="utf-8"), logging.StreamHandler(sys.stdout)):
        h.setFormatter(fmt)
        root.addHandler(h)
    return path


def main(argv=None, session=None) -> int:
    """session: optional requests.Session to use instead of the network (tests)."""
    args = parse_args(argv)
    if args.fixtures and not args.data_dir:
        args.data_dir = str(Path(tempfile.gettempdir()) / "eastmed_quakes_fixture_data")
    if args.data_dir:
        os.environ["DATA_DIR"] = args.data_dir
        os.environ["WAREHOUSE_PATH"] = str(Path(args.data_dir) / "warehouse.db")
    if args.fixtures:
        os.environ.setdefault("POLITE_DELAY_S", "0")

    # imported after the environment is set, because config reads it
    import pandas as pd

    from src import config
    from src.extract import geonames as x_geonames
    from src.extract import usgs as x_usgs
    from src.extract import wikipedia as x_wiki
    from src.extract.http import HttpClient
    from src.load import warehouse as wh
    from src.quality import checks as dq
    from src.transform import enrich, model
    from src.transform import stage_geonames, stage_usgs, stage_wikipedia

    if args.data_dir:
        config.set_data_dir(args.data_dir)
    if args.fixtures:
        config.POLITE_DELAY_S = 0.0

    now = datetime.now(timezone.utc)
    run_id = f"{now:%Y%m%dT%H%M%S}{now.microsecond // 1000:03d}Z"  # unique per run
    log_path = setup_logging(config.LOG_DIR, run_id)
    log = logging.getLogger("pipeline")
    t0 = time.time()
    log.info("Run %s started; data dir %s", run_id, config.DATA_DIR)

    con = wh.connect()
    started = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with con:
        con.execute("INSERT INTO run_log (run_id, started_utc, status) VALUES (?,?,?)",
                    (run_id, started, "running"))

    summary = {"run_id": run_id, "started_utc": started, "sources": {}, "joins": [],
               "log_file": str(log_path)}
    results: list[dict] = []
    quarantine: list[dict] = []
    try:
        # ------------------------------------------------------------ EXTRACT
        mode = "skip-extract"
        if not args.skip_extract:
            if args.fixtures and session is None:
                from src.extract.fixture_session import FixtureSession
                session = FixtureSession()
            client = HttpClient(session=session)
            usgs_res = x_usgs.extract(client, run_id, full=args.full)
            mode = usgs_res.mode
            summary["usgs_extract"] = {"mode": usgs_res.mode, "windows": usgs_res.windows,
                                       "announced": usgs_res.events_announced,
                                       "received": usgs_res.events_received,
                                       "count_checks": usgs_res.count_checks}
            log.info("USGS %s extraction: %d windows, %d events announced, %d received",
                     usgs_res.mode, usgs_res.windows, usgs_res.events_announced,
                     usgs_res.events_received)
            x_geonames.extract(client, run_id)
            x_wiki.extract(client, run_id)
            log.info("Extraction done: %d HTTP requests", client.requests_made)
        summary["mode"] = mode

        # ------------------------------------------------------------ STAGING
        usgs_df, usgs_stats = stage_usgs.stage(x_usgs.raw_files_in_scope())
        places_df, geo_stats = stage_geonames.stage(config.RAW_DIR)
        wiki_frames, wiki_q, wiki_inv, wiki_stats = [], [], [], {}
        for key in config.WIKI_PAGES:
            html = (config.RAW_DIR / "wikipedia" / f"{key}.html").read_text(encoding="utf-8")
            ev, q, inv, st = stage_wikipedia.stage(html, key)
            wiki_frames.append(ev); wiki_q.append(q); wiki_inv.append(inv)  # noqa: E702
            for k, v in st.items():
                wiki_stats[k] = wiki_stats.get(k, 0) + v
        wiki_df = pd.concat(wiki_frames, ignore_index=True)
        wiki_inv_df = pd.concat(wiki_inv, ignore_index=True)
        quarantine += pd.concat(wiki_q, ignore_index=True).to_dict("records")
        wiki_df = stage_wikipedia.geocode_missing(wiki_df, places_df)

        wh.write_staging(con, "stg_usgs_event", usgs_df)
        wh.write_staging(con, "stg_geonames_place", places_df)
        wh.write_staging(con, "stg_wiki_event", wiki_df)
        con.commit()

        # -------------------------------------------------------------- TESTS
        usgs_ok = dq.run_tests(usgs_df, dq.USGS_TESTS, "usgs", "event_id", results, quarantine)
        places_ok = dq.run_tests(places_df, dq.GEONAMES_TESTS, "geonames", "geonameid",
                                 results, quarantine)
        wiki_ok = dq.run_tests(wiki_df, dq.WIKI_TESTS, "wikipedia", "wiki_row_id",
                               results, quarantine) if len(wiki_df) else wiki_df

        # ------------------------------------------------------ JOINS + RULES
        checks: list[enrich.JoinCheck] = []
        events = enrich.add_nearest_place(usgs_ok, places_ok, checks)
        bridge = enrich.exposure_bridge(events, places_ok, checks)
        wiki_matched = enrich.match_wikipedia(wiki_ok, events, checks)
        dq.run_tests(wiki_matched, dq.HIST_TESTS, "wikipedia", "wiki_row_id", results, quarantine)
        summary["joins"] = [vars(c) for c in checks]

        tables = {
            "dim_date": model.dim_date(events),
            "dim_place": model.dim_place(places_ok),
            "dim_magnitude_type": model.dim_magnitude_type(events),
            "fact_earthquake": model.fact_earthquake(events),
            "bridge_event_town": model.bridge_event_town(bridge),
            "hist_earthquake": model.hist_earthquake(wiki_matched),
            "meta_wiki_table": wiki_inv_df.assign(kept=wiki_inv_df["kept"].astype(int)),
        }
        f = tables["fact_earthquake"]
        dq.relationship_test(f, "date_key", tables["dim_date"], "date_key",
                             "rel_fact_date", results)
        dq.relationship_test(f, "place_key", tables["dim_place"], "place_key",
                             "rel_fact_place", results)
        dq.relationship_test(f, "mag_type_key", tables["dim_magnitude_type"], "mag_type_key",
                             "rel_fact_magnitude_type", results)
        dq.relationship_test(tables["bridge_event_town"], "place_key", tables["dim_place"],
                             "place_key", "rel_bridge_place", results)
        h = tables["hist_earthquake"]
        dq.relationship_test(h[h["matched_event_key"].notna()], "matched_event_key", f,
                             "event_key", "rel_hist_fact", results)

        # row counts must add up for every source
        q_by_source = pd.Series([r["source"] for r in quarantine]).value_counts()
        q_usgs = int(q_by_source.get("usgs", 0))
        q_geo = int(q_by_source.get("geonames", 0))
        q_wiki = int(q_by_source.get("wikipedia", 0))
        dq.row_count_test("rowcount_usgs", usgs_stats["rows_in_raw_files"], len(f), q_usgs,
                          usgs_stats["duplicates_removed"], results)
        not_eligible = int((~places_ok["eligible_nearest"]).sum())
        dq.row_count_test("rowcount_geonames", geo_stats["rows"] + geo_stats["duplicates_removed"],
                          len(tables["dim_place"]),
                          q_geo, geo_stats["duplicates_removed"] + not_eligible, results)
        dq.row_count_test("rowcount_wikipedia", wiki_stats.get("rows_in_kept_tables", 0), len(h),
                          q_wiki, wiki_stats.get("duplicates_removed", 0), results)

        # --------------------------------------------------------------- LOAD
        q_df = pd.DataFrame(quarantine, columns=["source", "record_id", "test_name", "reason",
                                                 "payload"]).assign(run_id=run_id)
        q_df = q_df.sort_values(["source", "record_id", "test_name"]).reset_index(drop=True)
        load_stats = wh.load_all(con, tables, q_df)
        fps = wh.fingerprints(con)

        summary["sources"] = {
            "usgs": {"entered": usgs_stats["rows_in_raw_files"],
                     "duplicates_removed": usgs_stats["duplicates_removed"],
                     "quarantined": q_usgs, "loaded": len(f)},
            "geonames": {"rows_read": geo_stats["rows_read"],
                         "populated_places": geo_stats["rows"],
                         "duplicates_removed": geo_stats["duplicates_removed"],
                         "not_eligible_BR1": not_eligible, "quarantined": q_geo,
                         "loaded": len(tables["dim_place"]),
                         "by_country": geo_stats["by_country"],
                         "population_known": geo_stats["with_population_by_country"]},
            "wikipedia": {**wiki_stats, "quarantined": q_wiki, "loaded": len(h),
                          "matched_to_usgs": int(h["matched_event_key"].notna().sum())},
        }
        summary["load"] = load_stats
        summary["fingerprints"] = fps
        summary["tests"] = {"total": len(results),
                            "by_status": pd.Series([r["status"] for r in results])
                            .value_counts().to_dict()}
        status, err = "success", None
    except Exception as exc:  # noqa: BLE001
        log.exception("Run %s FAILED: %s", run_id, exc)
        status, err = "failed", f"{type(exc).__name__}: {exc}"
        summary["error"] = err

    # ------------------------------------------------------------ RUN LOG
    ended = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    src = summary.get("sources", {})
    extracted = sum(s.get("entered", s.get("rows_read", s.get("rows_in_kept_tables", 0)))
                    for s in src.values())
    loaded = sum(s.get("loaded", 0) for s in src.values())
    with con:
        if results:
            con.executemany(
                "INSERT OR REPLACE INTO dq_result VALUES (?,?,?,?,?,?,?,?,?)",
                [(run_id, r["test_name"], r["source"], r["kind"], r["severity"],
                  r["description"], r["rows_tested"], r["failed_rows"], r["status"])
                 for r in results])
        con.execute("UPDATE run_log SET ended_utc=?, status=?, mode=?, rows_extracted=?, "
                    "rows_loaded=?, rows_quarantined=?, details=? WHERE run_id=?",
                    (ended, status, summary.get("mode"), extracted, loaded, len(quarantine),
                     err or json.dumps(summary.get("fingerprints", {})), run_id))
    con.close()

    summary.update({"ended_utc": ended, "status": status,
                    "duration_s": round(time.time() - t0, 1), "tests_detail": results})
    out = config.DATA_DIR / "output"
    out.mkdir(parents=True, exist_ok=True)
    (out / "run_summary.json").write_text(json.dumps(summary, indent=2, default=str))

    log.info("=" * 70)
    for name, s in src.items():
        log.info("%-10s %s", name, {k: v for k, v in s.items()
                                    if k not in ("by_country", "population_known")})
    log.info("Data tests: %s", summary.get("tests", {}).get("by_status"))
    for t, fp in summary.get("fingerprints", {}).items():
        log.info("  %-20s rows %7d  sha256 %s", t, fp["rows"], fp["sha256"])
    log.info("Run %s %s in %.1fs. Log: %s", run_id, status.upper(), summary["duration_s"], log_path)
    return 0 if status == "success" else 1


if __name__ == "__main__":
    sys.exit(main())
