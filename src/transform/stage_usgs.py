"""Staging table for USGS events: stg_usgs_event.

Steps: flatten GeoJSON -> rename -> cast types -> standardize values ->
placeholders to missing -> remove duplicates (keep the latest revision).
Validity is checked afterwards by the data tests (src/quality)."""
from __future__ import annotations

import json
import logging

import pandas as pd

log = logging.getLogger(__name__)

COLUMNS = ["event_id", "time_utc", "updated_utc", "updated_ms", "magnitude", "mag_type",
           "latitude", "longitude", "depth_km", "usgs_place_text", "status",
           "tsunami", "felt", "sig", "net", "url", "source_file"]


def flatten(files: list[str]) -> pd.DataFrame:
    rows = []
    for f in files:
        with open(f, encoding="utf-8") as fh:
            doc = json.load(fh)
        for feat in doc.get("features", []):
            p = feat.get("properties") or {}
            coords = (feat.get("geometry") or {}).get("coordinates") or [None, None, None]
            coords = list(coords) + [None] * (3 - len(coords))
            rows.append({
                "event_id": feat.get("id"),
                "time_ms": p.get("time"),
                "updated_ms": p.get("updated"),
                "magnitude": p.get("mag"),
                "mag_type": p.get("magType"),
                "longitude": coords[0],
                "latitude": coords[1],
                "depth_km": coords[2],
                "usgs_place_text": p.get("place"),
                "status": p.get("status"),
                "tsunami": p.get("tsunami"),
                "felt": p.get("felt"),
                "sig": p.get("sig"),
                "net": p.get("net"),
                "url": p.get("url"),
                "source_file": f.replace("\\", "/").split("/data/")[-1],
            })
    return pd.DataFrame(rows)


def ms_to_iso(ms: pd.Series) -> pd.Series:
    ts = pd.to_datetime(pd.to_numeric(ms, errors="coerce"), unit="ms", utc=True)
    return ts.dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def stage(files: list[str]) -> tuple[pd.DataFrame, dict]:
    raw = flatten(files)
    stats = {"rows_in_raw_files": len(raw)}
    if raw.empty:
        return pd.DataFrame(columns=COLUMNS), {**stats, "duplicates_removed": 0, "rows": 0}

    df = raw.copy()
    # cast
    for c in ["magnitude", "latitude", "longitude", "depth_km"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    for c in ["tsunami", "felt", "sig", "updated_ms", "time_ms"]:
        df[c] = pd.to_numeric(df[c], errors="coerce").astype("Int64")
    df["time_utc"] = ms_to_iso(df["time_ms"])
    df["updated_utc"] = ms_to_iso(df["updated_ms"])
    # standardize: magnitude type lower-case, trimmed; missing -> 'unknown'
    mt = df["mag_type"].astype("string").str.strip().str.lower()
    df["mag_type"] = mt.replace({"": pd.NA}).fillna("unknown")
    df["status"] = df["status"].astype("string").str.strip().str.lower()
    # placeholders -> missing (empty strings in text fields)
    for c in ["usgs_place_text", "url", "net"]:
        df[c] = df[c].astype("string").str.strip().replace({"": pd.NA})
    df["magnitude"] = df["magnitude"].round(2)

    # duplicates: the same event appears in several raw files when it was revised
    # (incremental pull) or sits on a window boundary. Keep the latest revision.
    df = df.sort_values(["event_id", "updated_ms", "source_file"],
                        ascending=[True, False, False], na_position="last")
    before = len(df)
    df = df.drop_duplicates(subset=["event_id"], keep="first")
    stats["duplicates_removed"] = before - len(df)
    df = df.sort_values(["time_utc", "event_id"]).reset_index(drop=True)
    stats["rows"] = len(df)
    log.info("stg_usgs_event: %d raw rows -> %d events (%d superseded revisions/duplicates)",
             stats["rows_in_raw_files"], stats["rows"], stats["duplicates_removed"])
    return df[COLUMNS], stats
