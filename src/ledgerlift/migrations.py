"""Schema versions: create, check and upgrade ledger databases without losing data."""

from __future__ import annotations

import logging
import os
import sqlite3
from collections.abc import Callable, Sequence
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from ledgerlift.paths import read_resource

logger = logging.getLogger(__name__)

CURRENT_SCHEMA_VERSION = 3
OLDEST_UPGRADABLE_VERSION = 3

AUTOMATIC_COPIES_KEPT = 5

# STEPS[i] upgrades version OLDEST_UPGRADABLE_VERSION + i to the next one. Steps run
# inside one open transaction and can't begin, commit or roll back. That rules out
# executescript(), which commits first.
Step = Callable[[sqlite3.Connection], None]
STEPS: tuple[Step, ...] = ()


class SchemaError(Exception):
    """The database cannot be used by this version of LedgerLift."""


def timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def _table_shapes(conn: sqlite3.Connection) -> dict[str, list[tuple]]:
    names = [
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\'"
        )
    ]
    return {name: [tuple(c) for c in conn.execute(f'PRAGMA table_info("{name}")')] for name in names}


def read_version(conn: sqlite3.Connection) -> int | None:
    """Return the schema version, or None for a database with no tables.

    Earlier dashboards could create the tables without recording a version, so an
    unversioned database with exactly the version 3 tables counts as version 3.
    """
    shapes = _table_shapes(conn)
    if not shapes:
        return None
    if "schema_versions" in shapes:
        row = conn.execute("SELECT version FROM schema_versions LIMIT 1").fetchone()
        if row is not None:
            return row[0]
    # The packaged DDL describes version 3 only while that is the current version.
    with closing(sqlite3.connect(":memory:")) as reference:
        reference.executescript(read_resource("schema.sql"))
        if shapes == _table_shapes(reference):
            return CURRENT_SCHEMA_VERSION
    raise SchemaError(
        "This database has no schema version and its tables don't match a LedgerLift ledger. "
        "It was not changed."
    )


def check_supported(version: int, target: int = CURRENT_SCHEMA_VERSION) -> None:
    if version in range(OLDEST_UPGRADABLE_VERSION, target + 1):
        return
    if isinstance(version, int) and version > target:
        raise SchemaError(
            f"This ledger was saved by a newer LedgerLift (schema {version}; this version "
            f"supports {target}). Update LedgerLift and try again. The ledger was not changed."
        )
    raise SchemaError(
        f"This ledger uses schema {version}, which has no upgrade path to schema {target}. "
        "It was not changed. Move it aside to start a new ledger from your statement files."
    )


def open_for_reading(db: Path) -> sqlite3.Connection:
    """Open an existing database without leaving anything behind next to it.

    A read-only connection can't remove the -wal and -shm files it has to create, while a
    normal one removes them on close. When a -wal file is already there, a normal connection
    could merge it into the database on close, so that case is opened read-only.
    """
    mode = "ro" if db.with_name(db.name + "-wal").exists() else "rw"
    conn = sqlite3.connect(f"{db.resolve().as_uri()}?mode={mode}", uri=True, timeout=30)
    conn.execute("PRAGMA query_only=ON")
    return conn


def snapshot(source: Path, dest: Path) -> None:
    """Copy a live database, including uncheckpointed writes, and verify the copy."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    partial = dest.with_name(dest.name + ".partial")
    partial.unlink(missing_ok=True)
    try:
        with (
            closing(open_for_reading(source)) as src,
            closing(sqlite3.connect(partial)) as dst,
        ):
            src.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")
            check_integrity(dst)
        os.replace(partial, dest)
    finally:
        partial.unlink(missing_ok=True)


def check_integrity(conn: sqlite3.Connection) -> None:
    result = conn.execute("PRAGMA integrity_check").fetchone()[0]
    if result != "ok":
        raise SchemaError(f"The database failed its integrity check: {result}")


def _save_automatic_copy(db: Path, backups: Path, version: int) -> Path:
    copy = backups / f"auto-{timestamp()}-v{version}.sqlite"
    snapshot(db, copy)
    for old in sorted(backups.glob("auto-*.sqlite"))[:-AUTOMATIC_COPIES_KEPT]:
        old.unlink()
    return copy


def _deny_transaction_control(action: int, *_: str | None) -> int:
    return sqlite3.SQLITE_DENY if action == sqlite3.SQLITE_TRANSACTION else sqlite3.SQLITE_OK


def upgrade(db: Path, backups: Path | None, steps: Sequence[Step] = STEPS) -> None:
    """Bring an existing database up to date, or refuse and leave it unchanged.

    A verified copy is saved to `backups` first. All steps commit together or not at all.
    """
    target = OLDEST_UPGRADABLE_VERSION + len(steps)
    with closing(sqlite3.connect(db, timeout=30, isolation_level=None)) as conn:
        version = read_version(conn)
        if version is None:
            return
        check_supported(version, target)
        if version == target:
            return

        conn.execute("PRAGMA foreign_keys=OFF")
        # Lock before copying, so no write can fall between the copy and the upgrade.
        conn.execute("BEGIN IMMEDIATE")
        try:
            version = read_version(conn)  # another process may have upgraded meanwhile
            check_supported(version, target)
            if version < target:
                if backups is not None:
                    copy = _save_automatic_copy(db, backups, version)
                    logger.info("Saved a copy of the ledger to %s before upgrading", copy)
                conn.set_authorizer(_deny_transaction_control)
                try:
                    for step in steps[version - OLDEST_UPGRADABLE_VERSION:]:
                        step(conn)
                finally:
                    conn.set_authorizer(None)
                conn.execute("DELETE FROM schema_versions")
                conn.execute("INSERT INTO schema_versions(version) VALUES (?)", (target,))
                broken = conn.execute("PRAGMA foreign_key_check").fetchall()
                if broken:
                    raise SchemaError(f"The upgrade would leave {len(broken)} broken reference(s)")
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        logger.info("Upgraded the ledger from schema %s to %s", version, target)


def create_schema(conn: sqlite3.Connection) -> None:
    """Create any missing tables and record the version, all in one transaction."""
    try:
        conn.executescript(
            "BEGIN IMMEDIATE;\n"
            + read_resource("schema.sql")
            + "\nINSERT INTO schema_versions(version) "
            f"SELECT {CURRENT_SCHEMA_VERSION} WHERE NOT EXISTS (SELECT 1 FROM schema_versions);\n"
            "COMMIT;"
        )
    except BaseException:
        conn.rollback()
        raise
