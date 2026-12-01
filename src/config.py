"""Central configuration for the pipeline.

Every constant that a reader may want to change lives here, so that the
business rules and limits are written down in one place.
"""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
load_dotenv(ROOT / ".env")  # optional; no source needs a key

DATA_DIR = Path(os.getenv("DATA_DIR", ROOT / "data"))
RAW_DIR = DATA_DIR / "raw"
STATE_DIR = DATA_DIR / "state"
STAGING_DIR = DATA_DIR / "staging"
WAREHOUSE_PATH = Path(os.getenv("WAREHOUSE_PATH", DATA_DIR / "warehouse.db"))
LOG_DIR = ROOT / "logs"
MANIFEST_PATH = RAW_DIR / "manifest.csv"

# Honest User-Agent, sent to every source.
USER_AGENT = os.getenv(
    "USER_AGENT",
    "DSC620-EastMed-Quakes/1.0 (student project, DSC 620, Lebanese American University)",
)
REQUEST_TIMEOUT_S = 60
MAX_RETRIES = 4            # retries on 429 / 5xx / network errors
BACKOFF_BASE_S = 2.0       # exponential back-off: 2, 4, 8, 16 s
POLITE_DELAY_S = float(os.getenv("POLITE_DELAY_S", "1.0"))  # wait between requests

# ---------------------------------------------------------------- USGS (API)
USGS_BASE = "https://earthquake.usgs.gov/fdsnws/event/1"
# Bounding box over Lebanon, Turkey and Cyprus (and the sea between them).
BBOX = {
    "minlatitude": 32.5,
    "maxlatitude": 42.5,
    "minlongitude": 25.5,
    "maxlongitude": 45.0,
}
MIN_MAGNITUDE = 4.0
START_YEAR = int(os.getenv("START_YEAR", "2000"))
USGS_PAGE_LIMIT = 20000    # hard limit of one USGS request
OVERLAP_DAYS = 7           # overlap window for the incremental pull

# ----------------------------------------------------------- GeoNames (file)
GEONAMES_BASE = "https://download.geonames.org/export/dump"
GEONAMES_COUNTRIES = ["LB", "TR", "CY"]
GEONAMES_FEATURE_CLASS = "P"          # populated places only (Dr. Audi, point 4)
TOWN_MIN_POPULATION = 10_000          # BR4: towns ranked by exposure

# --------------------------------------------------------- Wikipedia (page)
WIKI_PAGES = {
    "turkey": "https://en.wikipedia.org/wiki/List_of_earthquakes_in_Turkey",
}
WIKI_ROBOTS = "https://en.wikipedia.org/robots.txt"

# ----------------------------------------------------------- business rules
STUDY_AREA_MAX_KM = 100.0   # BR2: event is "in study area" if a LB/TR/CY place is this close
EXPOSURE_RADIUS_KM = 50.0   # BR4: a place is exposed to every event within this radius
MATCH_MAX_KM = 100.0        # BR5: Wikipedia <-> USGS match radius
MATCH_MAX_DAYS = 1          # BR5: and dates within +/- this many days
MATCH_MAX_MAG_DIFF = 1.0    # BR5: and magnitudes within this many units
MAG_CLASSES = [             # BR3: magnitude class (USGS / Richter wording)
    (4.0, 5.0, "Light (4.0-4.9)"),
    (5.0, 6.0, "Moderate (5.0-5.9)"),
    (6.0, 7.0, "Strong (6.0-6.9)"),
    (7.0, 99.0, "Major (7.0+)"),
]

# Magnitude types USGS uses; anything else is flagged by a "warn" test.
KNOWN_MAG_TYPES = {
    "mb": "Body-wave magnitude",
    "mb_lg": "Lg-wave body magnitude",
    "mblg": "Lg-wave body magnitude",
    "m": "Magnitude, type not specified by the network",
    "ml": "Local (Richter) magnitude",
    "ms": "Surface-wave magnitude",
    "ms_20": "Surface-wave magnitude (20 s)",
    "mw": "Moment magnitude",
    "mwb": "Moment magnitude (body wave)",
    "mwc": "Moment magnitude (centroid)",
    "mwr": "Moment magnitude (regional)",
    "mww": "Moment magnitude (W-phase)",
    "md": "Duration magnitude",
    "mh": "Hand-entered magnitude",
    "mi": "Moment magnitude (Mwp)",
    "mwp": "Moment magnitude (P-wave)",
    "unknown": "Magnitude type not reported",
}


def set_data_dir(path) -> None:
    """Point every data path at another folder (used by --data-dir and the tests)."""
    global DATA_DIR, RAW_DIR, STATE_DIR, STAGING_DIR, WAREHOUSE_PATH, MANIFEST_PATH
    DATA_DIR = Path(path)
    RAW_DIR = DATA_DIR / "raw"
    STATE_DIR = DATA_DIR / "state"
    STAGING_DIR = DATA_DIR / "staging"
    WAREHOUSE_PATH = DATA_DIR / "warehouse.db"
    MANIFEST_PATH = RAW_DIR / "manifest.csv"
