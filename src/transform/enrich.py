"""Joins and business rules.

Join 1  events x places  -> nearest populated place of each event (BR1, BR2)
Join 2  events x towns   -> bridge of towns within 50 km of each event (BR4)
Join 3  Wikipedia x USGS -> matching rule (BR5)
BR3     magnitude class

Every join records its row counts before and after; a join whose row count is
not the expected one stops the pipeline (see JoinCheck)."""
from __future__ import annotations

import logging
from dataclasses import dataclass

import numpy as np
import pandas as pd

from src import config
from src.transform.geo import distance_matrix_chunks

log = logging.getLogger(__name__)
TOWN_MIN_POPULATION = config.TOWN_MIN_POPULATION  # BR4


@dataclass
class JoinCheck:
    name: str
    rows_before: int
    rows_after: int
    expected: str

    @property
    def ok(self) -> bool:
        return self.expected != "equal" or self.rows_before == self.rows_after


class JoinRowCountError(RuntimeError):
    pass


def check(name: str, before: int, after: int, checks: list[JoinCheck],
          expected: str = "equal") -> None:
    jc = JoinCheck(name, before, after, expected)
    checks.append(jc)
    log.info("Join %-28s rows before %7d, after %7d (%s)", name, before, after, expected)
    if not jc.ok:
        raise JoinRowCountError(f"{name}: {before} rows before, {after} after")


def mag_class(m: float) -> str | None:
    """BR3: magnitude class, bins [lower, upper)."""
    if m is None or pd.isna(m):
        return None
    for lo, hi, label in config.MAG_CLASSES:
        if lo <= m < hi:
            return label
    return None


def add_nearest_place(events: pd.DataFrame, places: pd.DataFrame,
                      checks: list[JoinCheck]) -> pd.DataFrame:
    """BR1: the nearest place is the closest GeoNames populated place (class P,
    not historical/abandoned/destroyed) in LB, TR or CY, population known or not.
    BR2: the event is in the study area if that place is <= STUDY_AREA_MAX_KM away."""
    elig = places[places["eligible_nearest"]].reset_index(drop=True)
    ev = events.reset_index(drop=True).copy()
    idx = np.empty(len(ev), dtype=int)
    dist = np.empty(len(ev), dtype=float)
    for s, e, d in distance_matrix_chunks(ev["latitude"], ev["longitude"],
                                          elig["latitude"], elig["longitude"], chunk=100):
        idx[s:e] = d.argmin(axis=1)
        dist[s:e] = d.min(axis=1)
    near = pd.DataFrame({
        "event_id": ev["event_id"],
        "place_geonameid": elig["geonameid"].to_numpy()[idx] if len(ev) else [],
        "distance_to_place_km": np.round(dist, 2),
    })
    out = ev.merge(near, on="event_id", how="left", validate="one_to_one")
    check("events x nearest place", len(ev), len(out), checks)
    out["in_study_area"] = out["distance_to_place_km"] <= config.STUDY_AREA_MAX_KM
    out["mag_class"] = out["magnitude"].map(mag_class)
    return out


def exposure_bridge(events: pd.DataFrame, places: pd.DataFrame,
                    checks: list[JoinCheck]) -> pd.DataFrame:
    """BR4: a town (population >= 10,000, not a city section) is exposed to an
    event when the epicentre is within EXPOSURE_RADIUS_KM. One row per pair."""
    towns = places[places["is_town"]].reset_index(drop=True)
    parts = []
    for s, e, d in distance_matrix_chunks(events["latitude"], events["longitude"],
                                          towns["latitude"], towns["longitude"]):
        ei, pi = np.nonzero(d <= config.EXPOSURE_RADIUS_KM)
        parts.append(pd.DataFrame({
            "event_id": events["event_id"].to_numpy()[s + ei],
            "place_geonameid": towns["geonameid"].to_numpy()[pi],
            "distance_km": np.round(d[ei, pi], 2),
        }))
    bridge = (pd.concat(parts, ignore_index=True) if parts
              else pd.DataFrame(columns=["event_id", "place_geonameid", "distance_km"]))
    # row count rule: each pair appears once
    n = len(bridge)
    bridge = bridge.drop_duplicates(["event_id", "place_geonameid"])
    check("events x towns within 50 km", n, len(bridge), checks)
    return bridge.sort_values(["event_id", "place_geonameid"]).reset_index(drop=True)


def match_wikipedia(wiki: pd.DataFrame, events: pd.DataFrame,
                    checks: list[JoinCheck]) -> pd.DataFrame:
    """BR5 (Dr. Audi, point 3): a Wikipedia event matches a USGS event when
    both are on the same UTC date (+/- MATCH_MAX_DAYS, because Wikipedia uses
    local dates), the epicentres are within MATCH_MAX_KM and the magnitudes
    differ by at most MATCH_MAX_MAG_DIFF. Among several candidates (aftershocks,
    or two large shocks on one day) the closest magnitude wins, then the closest
    epicentre. A first version chose the largest magnitude: it matched the
    M7.6 Elbistan shock of 6 Feb 2023 to the M7.8 mainshock 92 km away.
    Wikipedia rows without a full date or coordinates stay unmatched.
    The result has exactly one row per Wikipedia event (checked)."""
    from src.transform.geo import haversine_km

    w = wiki.reset_index(drop=True).copy()
    cols = ["matched_event_id", "match_distance_km", "match_day_diff",
            "usgs_magnitude", "usgs_mag_type"]
    if w.empty:
        return w.assign(**{c: None for c in cols})
    ev = events[["event_id", "time_utc", "latitude", "longitude", "magnitude", "mag_type"]].copy()
    ev["date"] = pd.to_datetime(ev["time_utc"].str[:10])

    full = w["year"].notna() & w["month"].notna() & w["day"].notna() \
        & w["latitude"].notna() & (w["year"] >= config.START_YEAR)
    cand = w.loc[full, ["wiki_row_id", "year", "month", "day", "latitude", "longitude",
                        "magnitude"]].rename(columns={"magnitude": "wiki_magnitude"}).copy()
    cand["wdate"] = pd.to_datetime(dict(year=cand["year"].astype(int),
                                        month=cand["month"].astype(int),
                                        day=cand["day"].astype(int)), errors="coerce")
    pairs = cand.merge(ev, how="cross", suffixes=("_w", "_u")) if len(cand) else pd.DataFrame()
    best = pd.DataFrame(columns=["wiki_row_id"] + cols)
    if len(pairs):
        pairs["match_day_diff"] = (pairs["date"] - pairs["wdate"]).dt.days.abs()
        pairs = pairs[pairs["match_day_diff"] <= config.MATCH_MAX_DAYS]
        pairs["match_distance_km"] = haversine_km(pairs["latitude_w"], pairs["longitude_w"],
                                                  pairs["latitude_u"], pairs["longitude_u"]).round(1)
        pairs = pairs[pairs["match_distance_km"] <= config.MATCH_MAX_KM]
        pairs["mag_diff"] = (pairs["magnitude"] - pairs["wiki_magnitude"]).abs().round(2)
        pairs = pairs[pairs["mag_diff"] <= config.MATCH_MAX_MAG_DIFF]
        pairs = pairs.sort_values(["wiki_row_id", "mag_diff", "match_distance_km"])
        best = (pairs.drop_duplicates("wiki_row_id")
                .rename(columns={"event_id": "matched_event_id", "magnitude": "usgs_magnitude",
                                 "mag_type": "usgs_mag_type"})[["wiki_row_id"] + cols])
    out = w.merge(best, on="wiki_row_id", how="left", validate="one_to_one")
    check("wikipedia x usgs (match)", len(w), len(out), checks)
    log.info("Wikipedia events: %d, matchable (date+coords, >= %d): %d, matched: %d",
             len(w), config.START_YEAR, int(full.sum()), int(out["matched_event_id"].notna().sum()))
    return out
