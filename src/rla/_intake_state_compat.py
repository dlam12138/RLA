"""Frozen SQLite layouts and read-only snapshot helpers for P2 state stores.

This module only projects ``sqlite_schema`` into a stable digest and opens an
existing database read-only. Store-specific identity checks and error mapping
belong to the intake gateway and checkpoint-trigger modules.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class LayoutBaseline:
    store: str
    row_count: int
    sha256: str


INTAKE_LAYOUT = LayoutBaseline(
    store="intake",
    row_count=18,
    sha256="53c0c93f6f353676dba031e35b44342fd8e65bfeb290881702f9c88c048bf04c",
)
CHECKPOINT_TRIGGER_LAYOUT = LayoutBaseline(
    store="checkpoint_trigger",
    row_count=6,
    sha256="4d3658ad2446b081c6e7e9cb4eb85dfaac97ce9693d9fe72e27fe5202f3f355e",
)
LAYOUTS = {
    INTAKE_LAYOUT.store: INTAKE_LAYOUT,
    CHECKPOINT_TRIGGER_LAYOUT.store: CHECKPOINT_TRIGGER_LAYOUT,
}

_LAYOUT_QUERY = (
    "SELECT type, name, tbl_name, sql FROM main.sqlite_schema "
    "ORDER BY type COLLATE BINARY, name COLLATE BINARY, "
    "tbl_name COLLATE BINARY LIMIT ?"
)


def layout_fingerprint(
    connection: sqlite3.Connection, store: str
) -> tuple[int, str]:
    """Return the bounded row count and digest for one known store layout."""

    baseline = LAYOUTS[store]
    rows = connection.execute(
        _LAYOUT_QUERY, (baseline.row_count + 1,)
    ).fetchall()
    projection = [list(row) for row in rows]
    payload = json.dumps(
        projection, ensure_ascii=True, separators=(",", ":")
    ).encode("ascii")
    return len(rows), hashlib.sha256(payload).hexdigest()


def layout_matches(connection: sqlite3.Connection, store: str) -> bool:
    """Compare a database schema to its immutable historical v1 baseline."""

    baseline = LAYOUTS[store]
    row_count, digest = layout_fingerprint(connection, store)
    return row_count == baseline.row_count and digest == baseline.sha256


def open_readonly_database(
    database: str | Path, *, timeout: float
) -> sqlite3.Connection:
    """Open one caller-selected fixed database with SQLite ``mode=ro``."""

    uri = Path(database).as_uri() + "?mode=ro"
    connection = sqlite3.connect(
        uri, uri=True, timeout=timeout, isolation_level=None
    )
    connection.row_factory = sqlite3.Row
    connection.execute(f"PRAGMA busy_timeout = {int(timeout * 1000)}")
    return connection


def begin_readonly_snapshot(connection: sqlite3.Connection) -> None:
    """Start an explicit read transaction for schema and metadata checks."""

    connection.execute("PRAGMA query_only = ON")
    connection.execute("BEGIN DEFERRED")

