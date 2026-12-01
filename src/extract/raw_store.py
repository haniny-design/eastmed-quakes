"""Raw layer: every response is written to data/raw/ exactly as received,
and one line per file is appended to data/raw/manifest.csv
(source, url, extracted_at, records, path, bytes, sha256)."""
from __future__ import annotations

import csv
import hashlib
from datetime import datetime, timezone
from pathlib import Path

from src import config

MANIFEST_FIELDS = ["run_id", "source", "url", "extracted_at_utc", "records",
                   "path", "bytes", "sha256"]


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def save_raw(content: bytes, relpath: str | Path, *, run_id: str, source: str,
             url: str, records: int | None) -> Path:
    path = config.RAW_DIR / relpath
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)  # untouched bytes
    append_manifest({
        "run_id": run_id,
        "source": source,
        "url": url,
        "extracted_at_utc": utc_now(),
        "records": "" if records is None else records,
        "path": str(path.relative_to(config.DATA_DIR)).replace("\\", "/"),
        "bytes": len(content),
        "sha256": hashlib.sha256(content).hexdigest(),
    })
    return path


def append_manifest(row: dict) -> None:
    config.MANIFEST_PATH.parent.mkdir(parents=True, exist_ok=True)
    new = not config.MANIFEST_PATH.exists()
    with open(config.MANIFEST_PATH, "a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=MANIFEST_FIELDS)
        if new:
            w.writeheader()
        w.writerow(row)
