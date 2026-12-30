"""Schema versions: create, check and upgrade ledger databases without losing data."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from contextlib import closing
from datetime import date, datetime, timezone
from pathlib import Path

from ledgerlift.paths import read_resource
from ledgerlift.utils.dates import date_in_statement

logger = logging.getLogger(__name__)

CURRENT_SCHEMA_VERSION = 4
OLDEST_UPGRADABLE_VERSION = 3

AUTOMATIC_COPIES_KEPT = 5

# STEPS[i] upgrades version OLDEST_UPGRADABLE_VERSION + i to the next one. Steps run
# inside one open transaction and can't begin, commit or roll back. That rules out
# executescript(), which commits first.
Step = Callable[[sqlite3.Connection], None]


def _to_v4(conn: sqlite3.Connection) -> None:
    """Give each account one row, and link every source row to its transaction."""
    # A file moved to another folder by hand kept its first account here, while its
    # statement and transactions have the one it was read as.
    conn.execute(
        """
        WITH saved AS (
            SELECT f.file_hash, COALESCE(
                (SELECT s.id FROM transactions t JOIN statements s ON s.id = t.statement_id
                 WHERE t.source_file_hash = f.file_hash LIMIT 1),
                (SELECT s.id FROM statements s WHERE s.source_file_hash = f.file_hash
                 ORDER BY s.rowid DESC LIMIT 1)
            ) AS statement_id
            FROM source_files f
        )
        UPDATE source_files SET (institution, account_name) = (
            SELECT s.institution, s.account_name FROM saved JOIN statements s ON s.id = saved.statement_id
            WHERE saved.file_hash = source_files.file_hash
        )
        WHERE file_hash IN (SELECT file_hash FROM saved WHERE statement_id IS NOT NULL)
        """
    )
    _rebuild_accounts(conn)
    for table in ("merchant_overrides", "category_overrides"):
        _name_overrides(conn, table)
    conn.execute("ALTER TABLE raw_transactions ADD COLUMN transaction_id TEXT")
    conn.execute("CREATE INDEX idx_raw_txn_transaction ON raw_transactions(transaction_id)")
    _link_source_rows(conn)
    _mark_wrong_years(conn)
    _note_card_numbers(conn)
    conn.execute(
        """
        CREATE TABLE different_transactions (
            first_id  TEXT NOT NULL REFERENCES transactions(transaction_id) ON DELETE CASCADE,
            second_id TEXT NOT NULL REFERENCES transactions(transaction_id) ON DELETE CASCADE,
            PRIMARY KEY (first_id, second_id)
        )
        """
    )
    conn.execute("CREATE INDEX idx_different_second ON different_transactions(second_id)")
    conn.execute(
        "CREATE TABLE removed_files (file_hash TEXT PRIMARY KEY, removed_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )

    # Until now, exports covering the same days counted the same purchases twice.
    unchecked = conn.execute(
        """
        SELECT f.institution, f.account_name FROM source_files f
        WHERE LOWER(f.relative_path) LIKE '%.csv'
        AND EXISTS (SELECT 1 FROM transactions t WHERE t.source_file_hash = f.file_hash)
        GROUP BY f.institution, f.account_name HAVING COUNT(*) > 1 ORDER BY 1, 2
        """
    ).fetchall()
    if unchecked:
        conn.execute(
            "INSERT OR REPLACE INTO pipeline_meta (key, value) VALUES ('unchecked_accounts', ?)",
            (json.dumps(unchecked),),
        )


_V3_STATEMENT_TYPES = {
    ("chase", "checking"), ("chase", "credit"), ("capitalone", "credit"), ("amex", "credit"),
    ("wealthfront", "cash"), ("wealthfront", "cash_greendot"), ("sofi", "bank"), ("deserve", "credit"),
}


def _rebuild_accounts(conn: sqlite3.Connection) -> None:
    groups: dict[tuple[str, str], list[tuple]] = defaultdict(list)
    for institution, name, *details in conn.execute(
        "SELECT institution, account_name, last4, opened_date, closed_date FROM accounts ORDER BY id"
    ):
        groups[institution, name].append(tuple(details))
    for table in ("source_files", "transactions"):
        for institution, name in conn.execute(
            f"SELECT DISTINCT institution, account_name FROM {table} ORDER BY 1, 2"
        ):
            groups[institution, name]  # an account that only has data

    conn.execute("DROP TABLE accounts")
    conn.execute(
        """
        CREATE TABLE accounts (
            id             INTEGER PRIMARY KEY AUTOINCREMENT,
            institution    TEXT NOT NULL,
            account_name   TEXT NOT NULL,
            statement_type TEXT,
            display_name   TEXT,
            opened_date    TEXT,
            closed_date    TEXT,
            UNIQUE(institution, account_name)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE account_numbers (
            account_id  INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
            last4       TEXT,
            opened_date TEXT,
            closed_date TEXT,
            UNIQUE(account_id, last4)
        )
        """
    )
    for (institution, name), rows in groups.items():
        opened = [row[1] for row in rows if row[1]]
        closed = [row[2] for row in rows if row[2]]
        key = (institution.lower(), name.lower())
        account_id = conn.execute(
            "INSERT INTO accounts (institution, account_name, statement_type, opened_date, closed_date) "
            "VALUES (?, ?, ?, ?, ?)",
            (
                institution,
                name,
                "_".join(key) if key in _V3_STATEMENT_TYPES else None,
                min(opened, default=None),
                max(closed) if closed and len(closed) == len(rows) else None,
            ),
        ).lastrowid
        numbers = [(str(last4 or "").strip() or None, *dates) for last4, *dates in rows]
        conn.executemany(
            "INSERT OR IGNORE INTO account_numbers (account_id, last4, opened_date, closed_date) VALUES (?, ?, ?, ?)",
            # One entry without a number says nothing that the account doesn't.
            [(account_id, *row) for row in numbers if row[0] or (len(rows) > 1 and any(row))],
        )


_V3_NUMBERED_NAMES = {
    "chase": r"\d{8}-statements-(\d{4})-?\.pdf",
    "capitalone": r"Statement_\d{6}_(\d{4})\.pdf",
}


def _note_card_numbers(conn: sqlite3.Connection) -> None:
    """Some banks put the number in the file's name. The other files say it when next read."""
    conn.execute("ALTER TABLE statements ADD COLUMN account_numbers TEXT")
    for statement_id, institution, path in conn.execute(
        "SELECT s.id, s.institution, f.relative_path FROM statements s "
        "JOIN source_files f ON f.file_hash = s.source_file_hash"
    ).fetchall():
        pattern = _V3_NUMBERED_NAMES.get(institution)
        match = pattern and re.fullmatch(pattern, path.split("/")[-1], re.IGNORECASE)
        if match:
            conn.execute("UPDATE statements SET account_numbers = ? WHERE id = ?", (match[1], statement_id))


def _name_overrides(conn: sqlite3.Connection, table: str) -> None:
    """Give overrides without an ID one, because they can't be edited or deleted without it."""
    for rowid, *fields in conn.execute(
        f"SELECT rowid, pattern, transaction_id, merchant, category, subcategory FROM {table} "
        "WHERE id IS NULL OR id = '' ORDER BY rowid"
    ).fetchall():
        digest = hashlib.sha256(json.dumps([rowid, *fields], default=str).encode()).hexdigest()
        conn.execute(f"UPDATE {table} SET id = ? WHERE rowid = ?", (f"upgrade:{digest[:16]}", rowid))


def _link_source_rows(conn: sqlite3.Connection) -> None:
    """Both tables were filled in the same order, so a file's rows pair up by position.

    A file whose rows don't agree keeps its data without links until it is read again.
    """
    saved: dict[str, list[tuple]] = defaultdict(list)
    for statement_id, *row in conn.execute(
        "SELECT statement_id, transaction_id, description_raw, amount, direction FROM transactions "
        "WHERE statement_id IS NOT NULL ORDER BY rowid"
    ):
        saved[statement_id].append(tuple(row))
    source: dict[str, list[tuple]] = defaultdict(list)
    for statement_id, *row in conn.execute(
        "SELECT statement_id, id, description, amount, direction FROM raw_transactions ORDER BY id"
    ):
        source[statement_id].append(tuple(row))

    unlinked = 0
    for statement_id, rows in saved.items():
        raw_rows = source.get(statement_id, [])
        if len(rows) == len(raw_rows) and all(
            raw[1] == row[1]
            and raw[2] is not None
            and abs(abs(raw[2]) - abs(row[2])) < 0.005
            and (raw[3] or "debit") == row[3]
            for row, raw in zip(rows, raw_rows)
        ):
            conn.executemany(
                "UPDATE raw_transactions SET transaction_id = ? WHERE id = ?",
                [(row[0], raw[0]) for row, raw in zip(rows, raw_rows)],
            )
        else:
            unlinked += 1
    if unlinked:
        logger.info("%d statement(s) will be linked to their source rows when next read", unlinked)


def _mark_wrong_years(conn: sqlite3.Connection) -> None:
    """Have the files read again that were saved with a wrong year in some dates.

    In files that cross a new year, rows of the later year could get the earlier one. Without
    a parser version a file counts as outdated, so the next run reads it. That includes files
    over a new year that don't have all their source rows, because those can't be checked.
    """
    saved: dict[str, Counter[str]] = defaultdict(Counter)
    for statement_id, day in conn.execute(
        "SELECT statement_id, transaction_date FROM transactions WHERE statement_id IS NOT NULL"
    ):
        saved[statement_id][day] += 1
    source: dict[str, Counter[str]] = defaultdict(Counter)
    periods = {
        row[0]: row[1:] for row in conn.execute(
            "SELECT id, statement_start_date, statement_end_date FROM statements WHERE statement_end_date IS NOT NULL"
        )
    }
    for statement_id, text in conn.execute("SELECT statement_id, transaction_date FROM raw_transactions"):
        if statement_id in periods:
            day = date_in_statement(text or "", date.fromisoformat(periods[statement_id][1]))
            source[statement_id][day.isoformat() if day else ""] += 1

    wrong = []
    for statement_id, (start, end) in periods.items():
        unexplained, unused = saved[statement_id] - source[statement_id], source[statement_id] - saved[statement_id]
        over_new_year = start is not None and start[:4] < end[:4]
        if unexplained and (over_new_year or {day[5:] for day in unexplained} & {day[5:] for day in unused}):
            wrong.append((statement_id,))
    conn.executemany("UPDATE statements SET parser_version = '' WHERE id = ?", wrong)
    if wrong:
        logger.info("%d statement(s) can have dates with a wrong year, and will be corrected when next read", len(wrong))


STEPS: tuple[Step, ...] = (_to_v4,)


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
    with closing(sqlite3.connect(":memory:")) as reference:
        reference.executescript(read_resource("resources/schema.v3.sql"))
        if shapes == _table_shapes(reference):
            return 3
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


def needs_upgrade(db: Path) -> bool:
    """Say whether opening this database would change its schema."""
    if not db.exists():
        return False
    with closing(open_for_reading(db)) as conn:
        version = read_version(conn)
    return isinstance(version, int) and version < CURRENT_SCHEMA_VERSION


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
        logger.error("The database failed its integrity check: %s", result)
        raise SchemaError("This ledger is damaged: its database failed the integrity check.")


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
                # Broken references from before aren't the upgrade's doing, and don't get in its way.
                already_broken = {tuple(row) for row in conn.execute("PRAGMA foreign_key_check")}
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
                broken = {tuple(row) for row in conn.execute("PRAGMA foreign_key_check")} - already_broken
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
