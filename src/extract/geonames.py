"""Download the GeoNames country dumps (LB.zip, TR.zip, CY.zip).

The zip files are saved untouched in data/raw/geonames/. They are
tab-separated UTF-8 text without a header (19 columns, documented in the
GeoNames readme). Filtering to populated places (feature class P) happens in
staging, reading Turkey's file in chunks (Dr. Audi, point 4)."""
from __future__ import annotations

import io
import logging
import zipfile

from src import config
from src.extract.http import HttpClient
from src.extract.raw_store import save_raw

log = logging.getLogger(__name__)


def count_lines(zip_bytes: bytes, country: str) -> int:
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        with zf.open(f"{country}.txt") as fh:
            return sum(1 for _ in fh)


def extract(client: HttpClient, run_id: str) -> dict[str, int]:
    counts = {}
    for cc in config.GEONAMES_COUNTRIES:
        url = f"{config.GEONAMES_BASE}/{cc}.zip"
        resp = client.get(url)
        content = resp.content
        if not zipfile.is_zipfile(io.BytesIO(content)):
            raise RuntimeError(f"{url} did not return a zip file")
        n = count_lines(content, cc)
        save_raw(content, f"geonames/{cc}.zip", run_id=run_id, source="geonames",
                 url=url, records=n)
        counts[cc] = n
        log.info("GeoNames %s: %d rows (all feature classes)", cc, n)
    return counts
