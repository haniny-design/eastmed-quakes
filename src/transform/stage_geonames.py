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

    # BR1 flag: a living populated place can be an event's nearest place,
    # whether or not GeoNames knows its population (it knows it for only ~1% of
    # Lebanese places, against ~22% of Turkish ones; see the report).
    df["is_living_place"] = ~df["feature_code"].isin(list(NOT_LIVING))
    df["eligible_nearest"] = df["is_living_place"]
    # BR4 flag: a town is a living place of TOWN_MIN_POPULATION+ inhabitants that is
    # not a section of another place (PPLX), so a city is not counted twice.
    df["is_town"] = (df["is_living_place"] & (df["feature_code"] != "PPLX")
                     & (df["population"].fillna(0) >= config.TOWN_MIN_POPULATION))
    stats["rows"] = len(df)
    stats["eligible_nearest"] = int(df["eligible_nearest"].sum())
    stats["with_population_by_country"] = {
        cc: {"places": int((df["country_code"] == cc).sum()),
             "with_population": int(((df["country_code"] == cc) & df["population"].notna()).sum())}
        for cc in config.GEONAMES_COUNTRIES}
    log.info("stg_geonames_place: %d rows read, %d populated places, %d living, %d towns",
             stats["rows_read"], stats["rows"], stats["eligible_nearest"], int(df["is_town"].sum()))
    for cc, v in stats["with_population_by_country"].items():
        log.info("  GeoNames %s: population known for %d of %d places (%.1f%%)", cc,
                 v["with_population"], v["places"], 100 * v["with_population"] / max(v["places"], 1))
    return df, stats
