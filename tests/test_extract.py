"""Extraction: paging with count checks, retries, robots.txt, incremental state."""
import json
from datetime import datetime, timezone

import pytest
import requests

from src import config
from src.extract import usgs, wikipedia
from src.extract.fixture_session import FixtureSession
from src.extract.http import HttpClient

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


def test_usgs_year_by_year_counts_match(data_dir):
    res = usgs.extract(HttpClient(FixtureSession(), delay_s=0), "r1", now=NOW)
    assert res.mode == "full"
    assert res.windows == NOW.year - config.START_YEAR + 1
    assert res.events_received == res.events_announced == 97
    assert all(c["announced"] == c["received"] for c in res.count_checks)


def test_usgs_window_over_limit_is_split(data_dir, monkeypatch):
    monkeypatch.setattr(config, "USGS_PAGE_LIMIT", 10)
    res = usgs.extract(HttpClient(FixtureSession(), delay_s=0), "r1", now=NOW)
    assert res.events_received == 97                     # nothing lost by the limit
    assert max(c["received"] for c in res.count_checks) <= 10
    assert res.windows > NOW.year - config.START_YEAR + 1


class ShortSession(FixtureSession):
    """Announces one more event than it returns: the count check must stop it."""
    def get(self, url, params=None, **kw):
        r = super().get(url, params, **kw)
        if url.endswith("/count"):
            n = json.loads(r.content)["count"]
            r._content = json.dumps({"count": n + 1}).encode()
        return r


def test_usgs_count_mismatch_raises(data_dir):
    with pytest.raises(usgs.CountMismatch):
        usgs.extract(HttpClient(ShortSession(), delay_s=0), "r1", now=NOW)


def test_incremental_uses_watermark_and_overlap(data_dir):
    client = HttpClient(FixtureSession(), delay_s=0)
    usgs.extract(client, "r1", now=NOW)
    state = usgs.load_state()
    assert state["watermark_updated_ms"] > 0
    sess = FixtureSession(events_file="usgs_events_revised.geojson")
    res = usgs.extract(HttpClient(sess, delay_s=0), "r2", now=NOW)
    assert res.mode == "incremental"
    assert any("updatedafter" in c for c in sess.calls)
    assert res.events_received >= 2                     # the revision + the new event
    assert usgs.load_state()["runs"] == ["r1", "r2"]


class FlakySession(FixtureSession):
    def __init__(self):
        super().__init__()
        self.n = 0

    def get(self, url, params=None, **kw):
        self.n += 1
        if self.n == 1:
            r = requests.Response()
            r.status_code, r._content, r.url = 503, b"busy", url
            return r
        return super().get(url, params, **kw)


def test_http_retries_on_503(monkeypatch):
    waits = []
    client = HttpClient(FlakySession(), delay_s=0, sleep=waits.append)
    r = client.get("https://en.wikipedia.org/robots.txt")
    assert r.status_code == 200 and client.requests_made == 2 and waits


class DisallowSession(FixtureSession):
    def get(self, url, params=None, **kw):
        r = super().get(url, params, **kw)
        if url.endswith("robots.txt"):
            r._content = b"User-agent: *\nDisallow: /wiki/\n"
        return r


def test_robots_disallow_stops_scraper(data_dir):
    with pytest.raises(wikipedia.RobotsDisallowed):
        wikipedia.extract(HttpClient(DisallowSession(), delay_s=0), "r1")
