"""Let only one LedgerLift process change a ledger at a time."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from ledgerlift.paths import DB_NAME


class LedgerInUseError(Exception):
    """Another LedgerLift process is using this ledger."""


def lock_path(db: Path) -> Path:
    db = db.resolve()
    if db.parent.name == "ledger" and db.name == DB_NAME:
        # A restore renames the whole ledger folder, so its lock has to sit outside it.
        return db.parent.with_name("ledger.lock")
    return db.with_name(db.name + ".lock")


@contextmanager
def writer_lock(db: Path) -> Iterator[None]:
    """Hold the ledger for writing, or raise LedgerInUseError at once.

    This is an open transaction on a separate, empty database. SQLite's own locking works
    the same on every system, and the lock goes away with the process however it ends.
    """
    path = lock_path(db)
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=0, isolation_level=None)) as conn:
        try:
            conn.execute("BEGIN EXCLUSIVE")
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode != sqlite3.SQLITE_BUSY:
                raise
            raise LedgerInUseError(
                "LedgerLift is already open with this ledger, or another command is changing it. "
                "Close it and try again."
            ) from exc
        yield
