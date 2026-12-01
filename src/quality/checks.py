"""Data tests, run on every pipeline run.

Each test has a severity:
  stop        the pipeline stops (the data cannot be trusted at all)
  quarantine  failing rows are moved to the quarantine table with the reason
  warn        failing rows are counted and logged, but loaded

Test kinds covered: unique keys, not-null, accepted values, value ranges,
relationships and row counts."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

import pandas as pd

from src import config

log = logging.getLogger(__name__)


class DataTestFailure(RuntimeError):
    pass


@dataclass
class DataTest:
    name: str
    kind: str
    severity: str
    description: str
    failing: Callable[[pd.DataFrame], pd.Series]  # True = row fails


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


USGS_TESTS = [
    DataTest("usgs_event_id_not_null", "not_null", "quarantine",
             "every event has an id", lambda d: d["event_id"].isna()),
    DataTest("usgs_event_id_unique", "unique", "stop",
             "event id is unique after deduplication",
             lambda d: d["event_id"].notna() & d["event_id"].duplicated(keep=False)),
    DataTest("usgs_time_valid", "not_null/range", "quarantine",
             "origin time present and not in the future",
             lambda d: d["time_utc"].isna() | (d["time_utc"] > _now_iso())),
    DataTest("usgs_magnitude_range", "range", "quarantine",
             f"magnitude present and between {config.MIN_MAGNITUDE} and 10",
             lambda d: d["magnitude"].isna() | (d["magnitude"] < config.MIN_MAGNITUDE)
             | (d["magnitude"] > 10)),
    DataTest("usgs_coordinates_in_bbox", "range", "quarantine",
             "epicentre inside the requested bounding box",
             lambda d: d["latitude"].isna() | d["longitude"].isna()
             | ~d["latitude"].between(config.BBOX["minlatitude"], config.BBOX["maxlatitude"])
             | ~d["longitude"].between(config.BBOX["minlongitude"], config.BBOX["maxlongitude"])),
    DataTest("usgs_depth_range", "range", "quarantine",
             "depth between -5 km (above sea level) and 700 km, or missing",
             lambda d: d["depth_km"].notna() & ~d["depth_km"].between(-5, 700)),
    DataTest("usgs_mag_type_accepted", "accepted_values", "warn",
             "magnitude type is one of the known USGS types",
             lambda d: ~d["mag_type"].isin(list(config.KNOWN_MAG_TYPES))),
    DataTest("usgs_status_accepted", "accepted_values", "warn",
             "review status is 'reviewed' or 'automatic'",
             lambda d: ~d["status"].isin(["reviewed", "automatic"])),
]

GEONAMES_TESTS = [
    DataTest("geonames_id_unique", "unique", "stop", "geonameid is unique",
             lambda d: d["geonameid"].duplicated(keep=False)),
    DataTest("geonames_feature_class_p", "accepted_values", "stop",
             "only populated places (class P) were staged",
             lambda d: d["feature_class"] != config.GEONAMES_FEATURE_CLASS),
    DataTest("geonames_country_accepted", "accepted_values", "stop",
             "country code is LB, TR or CY",
             lambda d: ~d["country_code"].isin(config.GEONAMES_COUNTRIES)),
    DataTest("geonames_coordinates_valid", "not_null/range", "quarantine",
             "latitude/longitude present and in range",
             lambda d: d["latitude"].isna() | d["longitude"].isna()
             | ~d["latitude"].between(-90, 90) | ~d["longitude"].between(-180, 180)),
    DataTest("geonames_name_not_null", "not_null", "quarantine", "place has a name",
             lambda d: d["name"].isna()),
]

WIKI_TESTS = [
    DataTest("wiki_magnitude_range", "range", "quarantine",
             "historical magnitude between 2 and 9.9",
             lambda d: ~d["magnitude"].between(2, 9.9)),
    DataTest("wiki_date_valid", "range", "quarantine",
             "month in 1..12 and day in 1..31 when present",
             lambda d: (d["month"].notna() & ~d["month"].between(1, 12))
             | (d["day"].notna() & ~d["day"].between(1, 31))),
    DataTest("wiki_coordinates_in_region", "range", "warn",
             "coordinates, when known, are near the study region",
             lambda d: d["latitude"].notna()
             & (~d["latitude"].between(30, 45) | ~d["longitude"].between(20, 50))),
    DataTest("wiki_scale_known", "accepted_values", "warn",
             "the magnitude scale is stated",
             lambda d: d["mag_scale"] == "unknown"),
]


HIST_TESTS = [
    DataTest("hist_match_unique", "unique", "warn",
             "two Wikipedia events are not matched to the same USGS event",
             lambda d: d["matched_event_id"].notna()
             & d["matched_event_id"].duplicated(keep=False)),
]


def run_tests(df: pd.DataFrame, tests: list[DataTest], source: str, id_col: str,
              results: list[dict], quarantine: list[dict]) -> pd.DataFrame:
    """Apply tests in order; returns the rows that pass the quarantine tests."""
    kept = df
    for t in tests:
        if kept.empty:
            mask = pd.Series(False, index=kept.index)
        else:
            mask = t.failing(kept).fillna(True).astype(bool)
        n = int(mask.sum())
        status = "pass" if n == 0 else {"stop": "fail", "quarantine": "quarantined",
                                        "warn": "warn"}[t.severity]
        results.append({"test_name": t.name, "source": source, "kind": t.kind,
                        "severity": t.severity, "description": t.description,
                        "rows_tested": len(kept), "failed_rows": n, "status": status})
        if n == 0:
            continue
        log.log(logging.ERROR if t.severity == "stop" else logging.WARNING,
                "Data test %s [%s]: %d failing rows", t.name, t.severity, n)
        if t.severity == "stop":
            raise DataTestFailure(f"{t.name}: {n} rows fail ({t.description})")
        if t.severity == "quarantine":
            for _, row in kept[mask].iterrows():
                quarantine.append({"source": source, "record_id": str(row.get(id_col)),
                                   "test_name": t.name,
                                   "reason": f"failed: {t.description}",
                                   "payload": json.dumps(row.to_dict(), default=str)[:2000]})
            kept = kept[~mask]
    return kept


def relationship_test(fact: pd.DataFrame, fk: str, dim: pd.DataFrame, pk: str,
                      name: str, results: list[dict]) -> None:
    """Every foreign key of the fact exists in the dimension (severity stop)."""
    orphans = int((~fact[fk].isin(dim[pk])).sum())
    results.append({"test_name": name, "source": "warehouse", "kind": "relationships",
                    "severity": "stop", "description": f"fact.{fk} exists in dimension {pk}",
                    "rows_tested": len(fact), "failed_rows": orphans,
                    "status": "pass" if orphans == 0 else "fail"})
    if orphans:
        raise DataTestFailure(f"{name}: {orphans} orphan keys")


def row_count_test(name: str, entered: int, loaded: int, quarantined: int,
                   dropped_documented: int, results: list[dict]) -> None:
    """Rows that entered = loaded + quarantined + documented drops (stop)."""
    diff = entered - (loaded + quarantined + dropped_documented)
    results.append({"test_name": name, "source": "pipeline", "kind": "row_count",
                    "severity": "stop",
                    "description": "entered = loaded + quarantined + documented duplicates",
                    "rows_tested": entered, "failed_rows": abs(diff),
                    "status": "pass" if diff == 0 else "fail"})
    if diff:
        raise DataTestFailure(f"{name}: {entered} entered but {loaded}+{quarantined}"
                              f"+{dropped_documented} accounted for")
