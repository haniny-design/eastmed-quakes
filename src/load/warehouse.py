"""Load the star schema into SQLite, idempotently.

Each data table is loaded as an upsert on its natural key, inside one
transaction, followed by a delete of the keys that are no longer in the new
data. Running the load twice on the same staging data leaves every table
byte-for-byte identical (see fingerprints())."""
from __future__ import annotations

import hashlib
import logging
import sqlite3
from pathlib import Path

import pandas as pd

from src import config

log = logging.getLogger(__name__)
SCHEMA = Path(__file__).with_name("schema.sql")

DATA_TABLES = {  # table -> primary key columns (order of loading respects FKs)
    "dim_date": ["date_key"],
    "dim_place": ["place_key"],
    "dim_magnitude_type": ["mag_type_key"],
    "fact_earthquake": ["event_key"],
    "bridge_event_town": ["event_key", "place_key"],
    "hist_earthquake": ["hist_key"],
    "meta_wiki_table": ["page", "table_index"],
}
FINGERPRINT_SKIP_COLUMNS = {"run_id", "quarantine_id"}


def connect(path: Path | None = None) -> sqlite3.Connection:
    path = Path(path or config.WAREHOUSE_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(SCHEMA.read_text())
    return con


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    df = df.astype(object).where(df.notna(), None)
    return df


def upsert(con: sqlite3.Connection, table: str, df: pd.DataFrame, keys: list[str]) -> dict:
    cols = list(df.columns)
    before = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    con.execute(f"DROP TABLE IF EXISTS temp._new_{table}")
    con.execute(f"CREATE TEMP TABLE _new_{table} AS SELECT * FROM {table} WHERE 0")
    placeholders = ",".join("?" * len(cols))
    con.executemany(f"INSERT INTO temp._new_{table} ({','.join(cols)}) VALUES ({placeholders})",
                    _clean(df).itertuples(index=False, name=None))
    key_match = " AND ".join(f"n.{k} = {table}.{k}" for k in keys)
    updates = ",".join(f"{c}=excluded.{c}" for c in cols if c not in keys) or f"{keys[0]}={keys[0]}"
    # delete rows whose key disappeared from the source (e.g. a deleted USGS event)
    deleted = con.execute(
        f"DELETE FROM {table} WHERE NOT EXISTS "
        f"(SELECT 1 FROM temp._new_{table} n WHERE {key_match})").rowcount
    con.execute(
        f"INSERT INTO {table} ({','.join(cols)}) SELECT {','.join(cols)} FROM temp._new_{table} "
        f"WHERE true ON CONFLICT({','.join(keys)}) DO UPDATE SET {updates}")
    after = con.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    con.execute(f"DROP TABLE temp._new_{table}")
    log.info("Loaded %-20s %7d rows (before %d, deleted %d)", table, after, before, deleted)
    return {"table": table, "rows_before": before, "rows_after": after, "deleted": deleted}


def replace_table(con: sqlite3.Connection, table: str, df: pd.DataFrame) -> None:
    con.execute(f"DELETE FROM {table}")
    if len(df):
        cols = list(df.columns)
        con.executemany(f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                        _clean(df).itertuples(index=False, name=None))


def write_staging(con: sqlite3.Connection, name: str, df: pd.DataFrame) -> None:
    """Staging tables are rebuilt from the raw layer on every run (full replace)."""
    df = df.copy()
    for c in df.columns:
        if df[c].dtype == bool or str(df[c].dtype) == "boolean":
            df[c] = df[c].astype("Int64")
    _clean(df).to_sql(name, con, if_exists="replace", index=False)


def load_all(con: sqlite3.Connection, tables: dict[str, pd.DataFrame],
             quarantine: pd.DataFrame) -> list[dict]:
    stats = []
    with con:  # one transaction: all or nothing
        # foreign keys are checked at COMMIT, so the order of the upserts and
        # deletes inside the transaction does not matter; a broken reference
        # makes the whole load roll back.
        if not con.in_transaction:
            con.execute("BEGIN")
        con.execute("PRAGMA defer_foreign_keys = ON")
        for t, keys in DATA_TABLES.items():
            stats.append(upsert(con, t, tables[t], keys))
        replace_table(con, "quarantine", quarantine)
    return stats


def fingerprints(con: sqlite3.Connection) -> dict[str, dict]:
    """Row count and SHA-256 of every data table (sorted by key), for the
    idempotency proof: two runs on the same data give the same fingerprints."""
    out = {}
    for t, keys in {**DATA_TABLES, "quarantine": ["source", "record_id", "test_name"]}.items():
        cols = [r[1] for r in con.execute(f"PRAGMA table_info({t})")
                if r[1] not in FINGERPRINT_SKIP_COLUMNS]
        h = hashlib.sha256()
        n = 0
        for row in con.execute(f"SELECT {','.join(cols)} FROM {t} ORDER BY {','.join(keys)}"):
            h.update(repr(row).encode())
            n += 1
        out[t] = {"rows": n, "sha256": h.hexdigest()[:16]}
    return out
