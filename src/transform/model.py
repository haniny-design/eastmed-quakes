"""Shape the enriched staging data into the star schema tables."""
from __future__ import annotations

import pandas as pd

from src import config
from src.transform.enrich import TOWN_MIN_POPULATION

FAMILY = {"mw": "moment", "mwb": "moment", "mwc": "moment", "mwr": "moment", "mww": "moment",
          "mi": "moment", "mwp": "moment", "mb": "body-wave", "mb_lg": "body-wave",
          "ms": "surface-wave", "ms_20": "surface-wave", "ml": "local", "md": "duration"}


def dim_date(events: pd.DataFrame) -> pd.DataFrame:
    """A contiguous calendar from Jan 1 of START_YEAR to Dec 31 of the last event year."""
    last_year = int(events["time_utc"].str[:4].max()) if len(events) else config.START_YEAR
    days = pd.date_range(f"{config.START_YEAR}-01-01", f"{last_year}-12-31", freq="D")
    return pd.DataFrame({
        "date_key": days.strftime("%Y%m%d").astype(int),
        "full_date": days.strftime("%Y-%m-%d"),
        "year": days.year, "quarter": days.quarter, "month": days.month,
        "month_name": days.strftime("%B"), "day": days.day,
        "day_of_week": days.strftime("%A"),
    })


def dim_place(places: pd.DataFrame) -> pd.DataFrame:
    p = places[places["eligible_nearest"]].copy()
    return pd.DataFrame({
        "place_key": p["geonameid"].astype(int),
        "name": p["name"], "ascii_name": p["asciiname"], "country_code": p["country_code"],
        "admin1_code": p["admin1_code"], "feature_code": p["feature_code"],
        "latitude": p["latitude"], "longitude": p["longitude"],
        "population": p["population"].astype("Int64"),
        "is_town": (p["population"].fillna(0) >= TOWN_MIN_POPULATION).astype(int),
    }).sort_values("place_key").reset_index(drop=True)


def dim_magnitude_type(events: pd.DataFrame) -> pd.DataFrame:
    types = sorted(set(events["mag_type"].dropna()))
    return pd.DataFrame({
        "mag_type_key": types,
        "description": [config.KNOWN_MAG_TYPES.get(t, "Other / not documented") for t in types],
        "family": [FAMILY.get(t, "other") for t in types],
    })


def fact_earthquake(events: pd.DataFrame) -> pd.DataFrame:
    e = events
    return pd.DataFrame({
        "event_key": e["event_id"],
        "date_key": e["time_utc"].str[:10].str.replace("-", "").astype(int),
        "place_key": e["place_geonameid"].astype(int),
        "mag_type_key": e["mag_type"],
        "time_utc": e["time_utc"], "latitude": e["latitude"], "longitude": e["longitude"],
        "depth_km": e["depth_km"], "magnitude": e["magnitude"], "mag_class": e["mag_class"],
        "distance_to_place_km": e["distance_to_place_km"],
        "in_study_area": e["in_study_area"].astype(int),
        "usgs_place_text": e["usgs_place_text"], "review_status": e["status"],
        "tsunami": e["tsunami"], "felt_reports": e["felt"], "significance": e["sig"],
        "updated_utc": e["updated_utc"], "url": e["url"],
    }).sort_values("event_key").reset_index(drop=True)


def bridge_event_town(bridge: pd.DataFrame) -> pd.DataFrame:
    return pd.DataFrame({"event_key": bridge["event_id"],
                         "place_key": bridge["place_geonameid"].astype(int),
                         "distance_km": bridge["distance_km"]})


def hist_earthquake(wiki: pd.DataFrame) -> pd.DataFrame:
    cols = ["hist_key", "year", "month", "day", "date_text", "place_text", "latitude",
            "longitude", "coord_source", "magnitude", "mag_scale", "mag_approximate", "deaths",
            "matched_event_key", "match_distance_km", "match_day_diff", "usgs_magnitude",
            "usgs_mag_type"]
    if wiki.empty:
        return pd.DataFrame(columns=cols)
    w = wiki.rename(columns={"wiki_row_id": "hist_key", "matched_event_id": "matched_event_key"})
    w["mag_approximate"] = w["mag_approximate"].astype(int)
    for c in ["year", "month", "day", "match_day_diff"]:
        w[c] = pd.to_numeric(w[c], errors="coerce").astype("Int64")
    return w[cols].sort_values("hist_key").reset_index(drop=True)
