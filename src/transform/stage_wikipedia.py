"""Staging table for Wikipedia historical earthquakes: stg_wiki_event.

Dr. Audi, point 2: the tables of the page differ in their columns, and
historical magnitudes use other scales and approximate locations. So:

* every table of the page is listed in an inventory (data/staging/
  wikipedia_tables.csv and warehouse table meta_wiki_table) with its columns
  and whether it is kept, and why;
* a table is kept when it has a date column and a magnitude column;
  the columns kept are mapped to one standard set (WANTED below);
* magnitudes keep their scale (Mw, Ms, ML, mb, ...) in a column;
* rows that cannot be parsed (no year, no magnitude) are sent to the
  quarantine with the reason, never dropped silently.
"""
from __future__ import annotations

import logging
import re
from io import StringIO

import pandas as pd

log = logging.getLogger(__name__)

# standard column -> header words that identify it (checked in this order)
WANTED = {
    "date": ["date"],
    "time": ["time"],
    "place": ["place", "location", "epicenter", "epicentre", "region", "area", "name",
              "province"],
    "coordinates": ["coordinates", "coord"],
    "latitude": ["lat"],
    "longitude": ["long", "lon"],
    "magnitude": ["mag", "magnitude", "mw", "ms", "ml"],
    "intensity": ["mmi", "intensity"],
    "deaths": ["deaths", "fatalities", "killed", "casualties"],
    "injuries": ["injuries", "injured"],
}
MONTHS = {m: i for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august",
     "september", "october", "november", "december"], start=1)}
MONTHS.update({k[:3]: v for k, v in list(MONTHS.items())})
SCALES = {"mw": "mw", "mww": "mw", "ms": "ms", "ml": "ml", "mb": "mb", "md": "md",
          "mi": "mi", "mj": "mj", "m": "unknown"}

PLACEHOLDERS = {"", "—", "–", "-", "?", "N/A", "n/a", "nan", "NaN", "Unknown", "unknown"}
REF_RE = re.compile(r"\[[^\]]*\]")          # footnote markers like [12] or [a]
NUM_RE = re.compile(r"(?<![\d.])(\d{1,2}(?:\.\d{1,2})?)(?![\d])")
SCALE_RE = re.compile(r"\b(m[wsldbij]w?)\b|\bm\s*[ _]?(w|s|l|b|d)\b", re.I)


def clean_text(v) -> str | None:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    s = REF_RE.sub("", str(v)).replace("\xa0", " ").strip()
    if s in PLACEHOLDERS:  # placeholder values -> missing
        return None
    return s


def flatten_columns(df: pd.DataFrame) -> list[str]:
    cols = []
    for c in df.columns:
        parts = c if isinstance(c, tuple) else (c,)
        uniq = []
        for p in parts:
            p = clean_text(p) or ""
            if p and not p.lower().startswith("unnamed") and p not in uniq:
                uniq.append(p)
        cols.append(" ".join(uniq).strip())
    return cols


def map_columns(columns: list[str]) -> dict[str, str]:
    """{standard name: original column}. Each original column is used once."""
    mapping, used = {}, set()
    lowered = [(c, re.sub(r"[^a-z ]", " ", c.lower())) for c in columns]
    for std, words in WANTED.items():
        for orig, low in lowered:
            tokens = low.split()
            if orig in used:
                continue
            if any(w in tokens or (len(w) > 3 and low.startswith(w)) for w in words):
                mapping[std] = orig
                used.add(orig)
                break
    return mapping


def parse_date(s: str | None) -> tuple[int | None, int | None, int | None]:
    """Return (year, month, day). Years may be ancient or BC (negative)."""
    s = clean_text(s)
    if not s:
        return None, None, None
    low = s.lower()
    iso = re.search(r"\b(\d{3,4})-(\d{1,2})-(\d{1,2})\b", low)
    if iso:
        return int(iso.group(1)), int(iso.group(2)), int(iso.group(3))
    years = re.findall(r"\b(\d{1,4})\s*(bc|bce|ad|ce)?\b", low)
    month = next((MONTHS[w] for w in re.findall(r"[a-z]+", low) if w in MONTHS), None)
    year = None
    day = None
    nums = [(int(n), era) for n, era in years]
    # the year: a number > 31, or a number with an era, or the last number
    for n, era in nums:
        if era or n > 31:
            year = -n if era in ("bc", "bce") else n
            break
    if year is None and nums and month is None:
        n, era = nums[-1]
        year = n
    if year is None:
        return None, None, None
    if month is not None:
        days = [n for n, era in nums if 1 <= n <= 31 and not era and n != abs(year)]
        day = days[0] if days else None
    if not (-3000 <= year <= 2100):
        return None, None, None
    return year, month, day


def parse_magnitude(s: str | None, header: str = "") -> tuple[float | None, str, bool]:
    """Return (value, scale, approximate). '6.8–7.0' -> mean 6.9, approximate."""
    s = clean_text(s)
    if not s:
        return None, "unknown", False
    low = s.lower().replace(",", ".")
    nums = [float(x) for x in NUM_RE.findall(low) if 1.0 <= float(x) <= 10.0]
    if not nums:
        return None, "unknown", False
    approx = bool(re.search(r"[~≈?]|c\.|ca\.|est|approx|\+", low))
    if len(nums) >= 2 and re.search(r"\d\s*[–\-−]\s*\d", low):
        value, approx = round((nums[0] + nums[1]) / 2, 2), True
    else:
        value = nums[0]
    scale = "unknown"
    for text in (low, header.lower()):
        m = SCALE_RE.search(text)
        if m:
            key = (m.group(1) or ("m" + m.group(2))).lower()
            scale = SCALES.get(key, SCALES.get(key[:2], "unknown"))
            break
    return value, scale, approx


def _dms(deg, mins, secs, hemi) -> float:
    v = float(deg) + float(mins or 0) / 60 + float(secs or 0) / 3600
    return -v if hemi.upper() in "SW" else v


def parse_coordinates(s: str | None) -> tuple[float | None, float | None]:
    s = clean_text(s)
    if not s:
        return None, None
    m = re.search(r"(-?\d{1,2}\.\d+)\s*;\s*(-?\d{1,3}\.\d+)", s)  # "40.75; 29.86"
    if m:
        return float(m.group(1)), float(m.group(2))
    m = re.search(r"(\d{1,2}(?:\.\d+)?)\s*°\s*([NS])\W+(\d{1,3}(?:\.\d+)?)\s*°\s*([EW])", s)
    if m:
        lat = float(m.group(1)) * (-1 if m.group(2) == "S" else 1)
        lon = float(m.group(3)) * (-1 if m.group(4) == "W" else 1)
        return lat, lon
    m = re.search(r"(\d{1,2})°\s*(?:(\d{1,2})′)?\s*(?:(\d{1,2}(?:\.\d+)?)″)?\s*([NS])\W+"
                  r"(\d{1,3})°\s*(?:(\d{1,2})′)?\s*(?:(\d{1,2}(?:\.\d+)?)″)?\s*([EW])", s)
    if m:
        g = m.groups()
        return _dms(g[0], g[1], g[2], g[3]), _dms(g[4], g[5], g[6], g[7])
    return None, None


def parse_number(s: str | None) -> float | None:
    s = clean_text(s)
    if not s:
        return None
    m = re.search(r"\d[\d,]*(?:\.\d+)?", s)
    return float(m.group(0).replace(",", "")) if m else None


def parse_latlon_cell(s: str | None) -> float | None:
    s = clean_text(s)
    if not s:
        return None
    m = re.search(r"(-?\d{1,3}(?:\.\d+)?)\s*°?\s*([NSEW])?", s)
    if not m:
        return None
    v = float(m.group(1))
    return -v if (m.group(2) or "").upper() in ("S", "W") else v


def read_tables(html: str) -> list[pd.DataFrame]:
    try:
        return pd.read_html(StringIO(html), flavor="lxml")
    except ValueError:  # "No tables found"
        return []


def stage(html: str, page: str) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, dict]:
    """Return (staged events, quarantined rows, table inventory, stats)."""
    events, quarantine, inventory = [], [], []
    for t_idx, table in enumerate(read_tables(html)):
        cols = flatten_columns(table)
        table = table.copy()
        table.columns = cols
        table = table.loc[:, ~pd.Index(cols).duplicated()]
        mapping = map_columns(list(table.columns))
        has_date, has_mag = "date" in mapping, "magnitude" in mapping
        kept = has_date and has_mag
        reason = ("kept" if kept else
                  "no date column" if not has_date else "no magnitude column")
        inventory.append({"page": page, "table_index": t_idx, "rows": len(table),
                          "columns": " | ".join(table.columns), "kept": kept,
                          "reason": reason,
                          "columns_used": "; ".join(f"{k}<-{v}" for k, v in mapping.items())
                          if kept else ""})
        if not kept:
            continue
        mag_header = mapping["magnitude"]
        for r_idx, row in table.iterrows():
            get = lambda k: row[mapping[k]] if k in mapping else None  # noqa: E731
            date_text = clean_text(get("date"))
            year, month, day = parse_date(date_text)
            mag, scale, approx = parse_magnitude(get("magnitude"), mag_header)
            if "coordinates" in mapping:
                lat, lon = parse_coordinates(get("coordinates"))
            else:
                lat = parse_latlon_cell(get("latitude"))
                lon = parse_latlon_cell(get("longitude"))
            rec = {
                "wiki_row_id": f"{page}-t{t_idx}-r{r_idx}",
                "page": page, "table_index": t_idx, "row_index": int(r_idx),
                "date_text": date_text, "year": year, "month": month, "day": day,
                "place_text": clean_text(get("place")),
                "latitude": lat, "longitude": lon,
                "coord_source": "table" if lat is not None and lon is not None else None,
                "magnitude": mag, "mag_scale": scale, "mag_approximate": approx,
                "magnitude_text": clean_text(get("magnitude")),
                "intensity_text": clean_text(get("intensity")),
                "deaths": parse_number(get("deaths")),
            }
            problem = None
            if year is None:
                problem = "unparseable date"
            elif mag is None:
                problem = "no parseable magnitude"
            if problem:
                quarantine.append({"source": "wikipedia", "record_id": rec["wiki_row_id"],
                                   "test_name": "wiki_parseable", "reason": problem,
                                   "payload": " | ".join(f"{k}={row[k]}" for k in table.columns)[:2000]})
            else:
                events.append(rec)
    ev = pd.DataFrame(events)
    parsed = len(ev)
    if not ev.empty:
        # The same event can appear in two tables (e.g. a 'deadliest' table).
        # Rule: two rows with the same full date and magnitude are one event.
        # Rows with an incomplete date are never treated as duplicates.
        full = ev["month"].notna() & ev["day"].notna()
        dup = full & ev.duplicated(subset=["year", "month", "day", "magnitude"], keep="first")
        ev = ev[~dup].reset_index(drop=True)
    inv = pd.DataFrame(inventory)
    q = pd.DataFrame(quarantine, columns=["source", "record_id", "test_name", "reason", "payload"])
    stats = {"tables": len(inv), "tables_kept": int(inv["kept"].sum()) if len(inv) else 0,
             "rows_in_kept_tables": int(inv.loc[inv["kept"], "rows"].sum()) if len(inv) else 0,
             "unparseable": len(q), "duplicates_removed": parsed - len(ev), "rows": len(ev)}
    log.info("stg_wiki_event (%s): %d tables, %d kept, %d events, %d rows quarantined",
             page, stats["tables"], stats["tables_kept"], len(ev), len(q))
    return ev, q, inv, stats


def geocode_missing(ev: pd.DataFrame, places: pd.DataFrame) -> pd.DataFrame:
    """For rows without coordinates, look up the first matching word group of the
    place text in GeoNames (largest population wins). coord_source records it."""
    if ev.empty:
        return ev
    p = places.dropna(subset=["latitude", "longitude"]).copy()
    p["pop"] = p["population"].fillna(0)
    p = p.sort_values("pop", ascending=False)
    lookup = {}
    for col in ("asciiname", "name"):
        for name, lat, lon in zip(p[col].astype(str).str.lower(), p["latitude"], p["longitude"]):
            lookup.setdefault(name, (lat, lon))
    ev = ev.copy()
    for i, row in ev[ev["latitude"].isna() & ev["place_text"].notna()].iterrows():
        for token in re.split(r"[,;/()]|\band\b", str(row["place_text"])):
            hit = lookup.get(token.strip().lower())
            if hit:
                ev.loc[i, ["latitude", "longitude"]] = hit
                ev.loc[i, "coord_source"] = "geonames_name"
                break
    return ev
