"""An offline stand-in for requests.Session, used by the unit tests and by
`python run_pipeline.py --fixtures` (the continuous-integration run).

It answers the same URLs as the real sources from small files in
tests/fixtures/, and it imitates the USGS API: /count and /query filter the
fixture events by starttime, endtime and updatedafter, and /query honours
`limit`. The fixture events are invented test data, not real earthquakes."""
from __future__ import annotations

import io
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode

import requests

FIXTURES = Path(__file__).resolve().parents[2] / "tests" / "fixtures"


def _ms(s: str) -> int:
    dt = datetime.strptime(s, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


class FixtureSession(requests.Session):
    def __init__(self, fixtures: Path = FIXTURES, events_file: str = "usgs_events.geojson"):
        super().__init__()
        self.fixtures = Path(fixtures)
        self.events_file = events_file
        self.calls: list[str] = []

    def _response(self, url: str, body: bytes, status: int = 200,
                  ctype: str = "application/json") -> requests.Response:
        r = requests.Response()
        r.status_code = status
        r._content = body
        r.url = url
        r.headers["Content-Type"] = ctype
        r.encoding = "utf-8"
        return r

    def _events(self, params: dict) -> list[dict]:
        doc = json.loads((self.fixtures / self.events_file).read_text(encoding="utf-8"))
        feats = doc["features"]
        start, end = _ms(params["starttime"]), _ms(params["endtime"])
        out = [f for f in feats if start <= f["properties"]["time"] < end]
        if "updatedafter" in params:
            ua = _ms(params["updatedafter"])
            out = [f for f in out if f["properties"]["updated"] > ua]
        return sorted(out, key=lambda f: f["properties"]["time"])

    def get(self, url, params=None, **kwargs):  # noqa: D401
        params = params or {}
        full = url + ("?" + urlencode(params) if params else "")
        self.calls.append(full)
        if url.endswith("/count"):
            return self._response(full, json.dumps({"count": len(self._events(params)),
                                                    "maxAllowed": 20000}).encode())
        if url.endswith("/query"):
            feats = self._events(params)[: int(params.get("limit", 20000))]
            body = {"type": "FeatureCollection", "metadata": {"count": len(feats)},
                    "features": feats}
            return self._response(full, json.dumps(body).encode())
        if url.endswith(".zip"):
            cc = url.rsplit("/", 1)[-1][:-4]
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as zf:
                zf.write(self.fixtures / f"geonames_{cc}.txt", f"{cc}.txt")
            return self._response(full, buf.getvalue(), ctype="application/zip")
        if url.endswith("robots.txt"):
            return self._response(full, (self.fixtures / "robots.txt").read_bytes(), ctype="text/plain")
        if "wikipedia.org/wiki/" in url:
            return self._response(full, (self.fixtures / "wiki_turkey.html").read_bytes(),
                                  ctype="text/html")
        return self._response(full, b"not found", status=404, ctype="text/plain")
