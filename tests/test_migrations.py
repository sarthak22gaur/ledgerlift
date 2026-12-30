"""Schema upgrades keep every row or leave the file alone."""

import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from ledgerlift import migrations
from ledgerlift.migrations import SchemaError
from ledgerlift.paths import read_resource
from ledgerlift.store import get_connection, init_db


def dump(db: Path) -> list[str]:
    with closing(sqlite3.connect(db)) as conn:
        return list(conn.iterdump())


def digest(db: Path) -> str:
    return hashlib.sha256(db.read_bytes()).hexdigest()


@pytest.fixture
def ledger(tmp_path: Path) -> Path:
    """A version 3 ledger with rows in every table that refers to another."""
    db = tmp_path / "ledger.sqlite"
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(read_resource("resources/schema.v3.sql"))
        conn.execute("INSERT INTO schema_versions VALUES (3)")
        conn.commit()
    with closing(get_connection(db)) as conn, conn:
        conn.execute(
            "INSERT INTO source_files (file_hash, relative_path, institution, account_name)"
            " VALUES ('f1', 'chase/checking/2026/a.pdf', 'chase', 'checking')"
        )
        conn.execute(
            "INSERT INTO statements (id, source_file_hash, institution, account_name, account_type,"
            " parser_name, parser_version) VALUES ('s1', 'f1', 'chase', 'checking', 'checking', 'p', '1')"
        )
        conn.execute("INSERT INTO raw_transactions (statement_id, description) VALUES ('s1', 'Café')")
        conn.execute(
            "INSERT INTO transactions (transaction_id, source_file_hash, statement_id, institution,"
            " account_name, account_type, transaction_date, description_raw, description_normalized,"
            " amount, direction, parser_name, parser_version, import_timestamp) VALUES ('t1', 'f1',"
            " 's1', 'chase', 'checking', 'checking', '2026-01-05', 'Café', 'Café', -4.5, 'debit',"
            " 'p', '1', '2026-02-01')"
        )
        conn.execute("INSERT INTO category_overrides (id, transaction_id, category) VALUES ('o1', 't1', 'Dining')")
        conn.execute("INSERT INTO accounts (last4, institution, account_name) VALUES ('1234', 'chase', 'checking')")
    return db


def add_note(conn: sqlite3.Connection) -> None:
    conn.execute("ALTER TABLE transactions ADD COLUMN note TEXT")
    conn.execute("UPDATE transactions SET note = 'kept ' || transaction_id")


def rows(db: Path) -> dict[str, list[tuple]]:
    with closing(sqlite3.connect(db)) as conn:
        names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        return {n: conn.execute(f"SELECT * FROM {n}").fetchall() for n in names if n != "schema_versions"}


def test_upgrade_keeps_every_row_and_saves_a_copy(ledger: Path, tmp_path: Path) -> None:
    before, before_dump = rows(ledger), dump(ledger)
    migrations.upgrade(ledger, tmp_path / "backups", steps=[add_note])

    after = rows(ledger)
    assert after.pop("transactions") == [(*before.pop("transactions")[0], "kept t1")]
    assert after == before
    with closing(sqlite3.connect(ledger)) as conn:
        assert conn.execute("SELECT version FROM schema_versions").fetchall() == [(4,)]
    [copy] = (tmp_path / "backups").iterdir()
    assert dump(copy) == before_dump


def test_copy_includes_writes_still_in_the_wal(ledger: Path, tmp_path: Path) -> None:
    with closing(get_connection(ledger)) as writer:
        writer.execute("INSERT INTO internal_counterparties VALUES ('Late write')")
        writer.commit()
        assert ledger.with_name("ledger.sqlite-wal").stat().st_size > 0
        migrations.upgrade(ledger, tmp_path / "backups", steps=[add_note])
    [copy] = (tmp_path / "backups").iterdir()
    assert rows(copy)["internal_counterparties"] == [("Late write",)]


def test_failed_step_leaves_the_file_unchanged(ledger: Path, tmp_path: Path) -> None:
    def fail(conn: sqlite3.Connection) -> None:
        conn.execute("DELETE FROM transactions")
        raise RuntimeError("synthetic failure")

    before = digest(ledger)
    with pytest.raises(RuntimeError, match="synthetic failure"):
        migrations.upgrade(ledger, tmp_path / "backups", steps=[add_note, fail])
    assert digest(ledger) == before


def _commit_with_script(conn: sqlite3.Connection) -> None:
    conn.executescript("CREATE TABLE extra (x)")


def _commit_then_begin(conn: sqlite3.Connection) -> None:
    conn.execute("COMMIT")
    conn.execute("BEGIN")


@pytest.mark.parametrize("step", [_commit_with_script, _commit_then_begin, sqlite3.Connection.commit])
def test_step_cannot_commit(ledger: Path, tmp_path: Path, step) -> None:
    before = digest(ledger)
    with pytest.raises(sqlite3.DatabaseError, match="not authorized"):
        migrations.upgrade(ledger, tmp_path / "backups", steps=[add_note, step])
    assert digest(ledger) == before


def test_step_that_breaks_references_is_rolled_back(ledger: Path, tmp_path: Path) -> None:
    before = digest(ledger)
    with pytest.raises(SchemaError, match="broken reference"):
        migrations.upgrade(ledger, tmp_path / "backups", steps=[lambda c: c.execute("DELETE FROM source_files")])
    assert digest(ledger) == before


def test_no_upgrade_without_a_safety_copy(ledger: Path, tmp_path: Path) -> None:
    blocked = tmp_path / "backups"
    blocked.write_text("a file where the folder should be")
    before = digest(ledger)
    with pytest.raises(OSError):
        migrations.upgrade(ledger, blocked, steps=[add_note])
    assert digest(ledger) == before


def test_only_the_newest_automatic_copies_are_kept(ledger: Path, tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    backups.mkdir()
    for day in range(1, 7):
        (backups / f"auto-2026010{day}T000000000000Z-v3.sqlite").touch()
    (backups / "ledger-20250101T000000000000Z").mkdir()
    migrations.upgrade(ledger, backups, steps=[add_note])
    kept = sorted(p.name for p in backups.glob("auto-*"))
    assert len(kept) == 5 and kept[0].startswith("auto-20260103")
    assert (backups / "ledger-20250101T000000000000Z").exists()


@pytest.mark.parametrize(("version", "message"), [(5, "newer LedgerLift"), (2, "no upgrade path"), (1, "no upgrade path")])
def test_unsupported_versions_are_refused_untouched(ledger: Path, version: int, message: str) -> None:
    with closing(sqlite3.connect(ledger)) as conn, conn:
        conn.execute("UPDATE schema_versions SET version = ?", (version,))
    with closing(sqlite3.connect(ledger)) as conn:
        conn.execute("PRAGMA journal_mode=DELETE")
    before = digest(ledger)
    with pytest.raises(SchemaError, match=message):
        init_db(ledger)
    assert digest(ledger) == before


def test_unversioned_database_needs_the_exact_tables(tmp_path: Path) -> None:
    created_by_dashboard = tmp_path / "dashboard.sqlite"
    with closing(sqlite3.connect(created_by_dashboard)) as conn:
        conn.executescript(read_resource("resources/schema.v3.sql"))
        conn.execute("INSERT INTO internal_counterparties VALUES ('Kept')")
        conn.commit()
    init_db(created_by_dashboard)
    assert rows(created_by_dashboard)["internal_counterparties"] == [("Kept",)]
    with closing(sqlite3.connect(created_by_dashboard)) as conn:
        assert conn.execute("SELECT version FROM schema_versions").fetchall() == [(4,)]

    changed = tmp_path / "changed.sqlite"
    with closing(sqlite3.connect(changed)) as conn:
        conn.executescript(read_resource("resources/schema.v3.sql"))
        conn.execute("ALTER TABLE accounts ADD COLUMN surprise TEXT")
        conn.commit()
    before = digest(changed)
    with pytest.raises(SchemaError, match="no schema version"):
        init_db(changed)
    assert digest(changed) == before
