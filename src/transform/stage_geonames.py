"""Staging table for GeoNames populated places: stg_geonames_place.

The country files have no header; the 19 columns are documented in
https://download.geonames.org/export/dump/readme.txt. Files are read in
chunks and filtered to feature class P (populated places) while reading, so
Turkey's large file never sits whole in memory (Dr. Audi, point 4)."""
from __future__ import annotations

import csv
import io
import logging
import zipfile
from pathlib import Path

import pandas as pd

from src import config

log = logging.getLogger(__name__)

GEONAMES_COLUMNS = [
    "geonameid", "name", "asciiname", "alternatenames", "latitude", "longitude",
    "feature_class", "feature_code", "country_code", "cc2", "admin1_code",
    "admin2_code", "admin3_code", "admin4_code", "population", "elevation", "dem",
    "timezone", "modification_date",
]
KEEP = ["geonameid", "name", "asciiname", "feature_class", "country_code", "admin1_code", "feature_code",
        "latitude", "longitude", "population", "timezone", "modification_date"]
# Populated-place codes that are not a living place today (excluded by BR1).
NOT_LIVING = {"PPLH": "historical", "PPLQ": "abandoned", "PPLW": "destroyed",
              "PPLCH": "historical capital"}
CHUNK_ROWS = 100_000


def read_country(zip_path: Path, country: str) -> tuple[pd.DataFrame, int]:
    """Return (populated places, total rows read) for one country file."""
    total = 0
    parts = []
    with zipfile.ZipFile(zip_path) as zf, zf.open(f"{country}.txt") as fh:
        text = io.TextIOWrapper(fh, encoding="utf-8")
        for chunk in pd.read_csv(text, sep="\t", header=None, names=GEONAMES_COLUMNS,
                                 dtype=str, keep_default_na=False, quoting=csv.QUOTE_NONE,
                                 chunksize=CHUNK_ROWS):
            total += len(chunk)
            parts.append(chunk.loc[chunk["feature_class"] == config.GEONAMES_FEATURE_CLASS,
                                   KEEP])
    df = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=KEEP)
    return df, total


def stage(raw_dir: Path) -> tuple[pd.DataFrame, dict]:
    frames, stats = [], {"rows_read": 0, "by_country": {}}
    for cc in config.GEONAMES_COUNTRIES:
        df, total = read_country(raw_dir / "geonames" / f"{cc}.zip", cc)
        stats["rows_read"] += total
        stats["by_country"][cc] = {"rows_read": total, "populated_places": len(df)}
        frames.append(df)
    df = pd.concat(frames, ignore_index=True)

    df["geonameid"] = pd.to_numeric(df["geonameid"], errors="coerce").astype("Int64")
    df["latitude"] = pd.to_numeric(df["latitude"], errors="coerce")
    df["longitude"] = pd.to_numeric(df["longitude"], errors="coerce")
    # GeoNames writes 0 when the population is unknown: placeholder -> missing
    pop = pd.to_numeric(df["population"], errors="coerce")
    df["population"] = pop.where(pop > 0).astype("Int64")
    for c in ["name", "asciiname", "admin1_code", "feature_code", "timezone"]:
        df[c] = df[c].astype("string").str.strip().replace({"": pd.NA})
    df["country_code"] = df["country_code"].astype("string").str.strip().str.upper()

    before = len(df)
    df = df.drop_duplicates(subset=["geonameid"]).reset_index(drop=True)
    stats["duplicates_removed"] = before - len(df)

    # BR1 flags (kept in staging, applied when choosing nearest places)
    df["is_living_place"] = ~df["feature_code"].isin(list(NOT_LIVING))
    df["eligible_nearest"] = (df["is_living_place"]
                              & (df["population"].fillna(0) >= config.MIN_PLACE_POPULATION))
    stats["rows"] = len(df)
    stats["eligible_nearest"] = int(df["eligible_nearest"].sum())
    log.info("stg_geonames_place: %d rows read, %d populated places, %d eligible (pop >= %d)",
             stats["rows_read"], stats["rows"], stats["eligible_nearest"],
             config.MIN_PLACE_POPULATION)
    return df, stats
