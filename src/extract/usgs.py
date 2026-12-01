"""Extract earthquakes from the USGS FDSN Event API.

Paging (Dr. Audi, point 1): one USGS request returns at most 20,000 events,
and the proposal test stopped at a 1,000-event limit. We therefore extract
one window at a time (one year in a full run). For every window we first ask
USGS how many events it holds (/count), then download them (/query) and check
that the number received equals the number announced. A window that holds
more than the limit is split in two, recursively.

Incremental mode: after a run we save a watermark = the largest `updated`
timestamp seen. The next run asks only for events updated after
(watermark - OVERLAP_DAYS). The overlap window catches events whose update
reached the API late. Revised events come back with the same id and a newer
`updated` value; staging keeps the latest version of each id, so revisions
update rows instead of adding new ones.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from src import config
from src.extract.http import HttpClient
from src.extract.raw_store import save_raw

log = logging.getLogger(__name__)
STATE_FILE = "usgs_state.json"
ISO = "%Y-%m-%dT%H:%M:%S"


class CountMismatch(RuntimeError):
    """Received a different number of events than USGS announced."""


@dataclass
class UsgsResult:
    mode: str
    windows: int = 0
    events_received: int = 0
    events_announced: int = 0
    files: list[str] = field(default_factory=list)
    count_checks: list[dict] = field(default_factory=list)


def base_params() -> dict:
    return {"format": "geojson", "eventtype": "earthquake",
            "minmagnitude": config.MIN_MAGNITUDE, **config.BBOX}


def load_state() -> dict:
    path = config.STATE_DIR / STATE_FILE
    return json.loads(path.read_text()) if path.exists() else {}


def save_state(state: dict) -> None:
    config.STATE_DIR.mkdir(parents=True, exist_ok=True)
    (config.STATE_DIR / STATE_FILE).write_text(json.dumps(state, indent=2))


def year_windows(start_year: int, now: datetime) -> list[tuple[datetime, datetime]]:
    """[(Jan 1 of year, Jan 1 of next year)] up to now (the last one ends now)."""
    out = []
    for y in range(start_year, now.year + 1):
        start = datetime(y, 1, 1, tzinfo=timezone.utc)
        end = min(datetime(y + 1, 1, 1, tzinfo=timezone.utc), now)
        out.append((start, end))
    return out


def split_window(start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    mid = start + (end - start) / 2
    mid = mid.replace(microsecond=0)
    return [(start, mid), (mid, end)]


def fetch_window(client: HttpClient, start: datetime, end: datetime, extra: dict,
                 run_id: str, result: UsgsResult, label: str) -> None:
    params = {**base_params(), **extra,
              "starttime": start.strftime(ISO), "endtime": end.strftime(ISO)}
    count_params = {k: v for k, v in params.items()}
    announced = int(client.get(f"{config.USGS_BASE}/count", count_params).json()["count"])

    if announced > config.USGS_PAGE_LIMIT:
        log.info("Window %s holds %d events (> %d): splitting", label, announced,
                 config.USGS_PAGE_LIMIT)
        for i, (s, e) in enumerate(split_window(start, end)):
            fetch_window(client, s, e, extra, run_id, result, f"{label}-{i}")
        return

    query = {**params, "orderby": "time-asc", "limit": config.USGS_PAGE_LIMIT}
    for attempt in (1, 2):  # one retry: an event may be published between the 2 calls
        resp = client.get(f"{config.USGS_BASE}/query", query)
        n = len(resp.json().get("features", []))
        if n == announced:
            break
        log.warning("Window %s: announced %d, received %d (attempt %d)",
                    label, announced, n, attempt)
        announced = int(client.get(f"{config.USGS_BASE}/count", count_params).json()["count"])
    if n != announced:
        raise CountMismatch(f"USGS window {label}: announced {announced}, received {n}")

    path = save_raw(resp.content, f"usgs/{run_id}/{label}.geojson", run_id=run_id,
                    source="usgs", url=resp.url, records=n)
    result.windows += 1
    result.events_received += n
    result.events_announced += announced
    result.files.append(str(path))
    result.count_checks.append({"window": label, "announced": announced, "received": n})
    log.info("USGS %s: %d events (count check OK)", label, n)


def max_updated_ms(files: list[str]) -> int | None:
    best = None
    for f in files:
        with open(f, encoding="utf-8") as fh:
            for feat in json.load(fh).get("features", []):
                u = feat.get("properties", {}).get("updated")
                if u is not None and (best is None or u > best):
                    best = u
    return best


def extract(client: HttpClient, run_id: str, full: bool = False,
            now: datetime | None = None) -> UsgsResult:
    now = (now or datetime.now(timezone.utc)).replace(microsecond=0)
    state = load_state()
    incremental = bool(state.get("watermark_updated_ms")) and not full

    if not incremental:
        result = UsgsResult(mode="full")
        for start, end in year_windows(config.START_YEAR, now):
            fetch_window(client, start, end, {}, run_id, result, str(start.year))
        state = {"full_run_id": run_id, "runs": [run_id]}
    else:
        result = UsgsResult(mode="incremental")
        wm = datetime.fromtimestamp(state["watermark_updated_ms"] / 1000, tz=timezone.utc)
        since = (wm - timedelta(days=config.OVERLAP_DAYS)).replace(microsecond=0)
        log.info("Incremental pull: events updated after %s (watermark %s minus %d days)",
                 since, wm, config.OVERLAP_DAYS)
        start = datetime(config.START_YEAR, 1, 1, tzinfo=timezone.utc)
        fetch_window(client, start, now, {"updatedafter": since.strftime(ISO)},
                     run_id, result, f"updated-after-{since:%Y%m%d}")
        state["runs"] = state.get("runs", []) + [run_id]

    wm_new = max_updated_ms(result.files)
    state["watermark_updated_ms"] = max(filter(None, [wm_new, state.get("watermark_updated_ms")]),
                                        default=None)
    state["last_run_id"] = run_id
    save_state(state)
    return result


def raw_files_in_scope() -> list[str]:
    """Raw files of the last full run and every incremental run after it."""
    state = load_state()
    files = []
    for run in state.get("runs", []):
        d = config.RAW_DIR / "usgs" / run
        files += sorted(str(p) for p in d.glob("*.geojson"))
    return files
