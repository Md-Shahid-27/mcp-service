"""Short-lived SQLite connections restricted to read operations."""

import sqlite3
from contextlib import closing
from pathlib import Path

from settings import get_settings


def query(file: str, sql: str, params: tuple = ()) -> list[tuple]:
    """Run a service-defined SQL statement with bound data parameters."""
    uri = Path(file).resolve().as_uri() + "?mode=ro"
    timeout = get_settings().tools.SQLITE_TIMEOUT
    with closing(sqlite3.connect(uri, uri=True, timeout=timeout)) as db:
        db.execute("PRAGMA query_only=ON")
        return db.execute(sql, params).fetchall()
