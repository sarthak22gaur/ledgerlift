"""Upgrading a version 3 ledger keeps everything in it and gives each account one entry."""

from __future__ import annotations

import os
import random
import signal
import sqlite3
import subprocess
import sys
import textwrap
import time
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner

from ledgerlift import migrations, pipeline
from ledgerlift.accounts import Account, list_accounts, save_account
from ledgerlift.cli import cli
from ledgerlift.store import get_connection, init_db
from ledgerlift.writer_lock import writer_lock
from tests import v3_ledger
from tests.statement_files import amex, chase_card, month


def _rows(db: Path, sql: str) -> list[tuple]:
    with closing(sqlite3.connect(db)) as conn:
        return conn.execute(sql).fetchall()


def _execute(db: Path, sql: str, rows: list[tuple]) -> None:
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.executemany(sql, rows)


def _accounts(db: Path) -> dict[str, tuple]:
    with closing(get_connection(db)) as conn:
        return {a.id: (a.statement_type, a.numbers, a.opened_date, a.closed_date) for a in list_accounts(conn)}


@pytest.fixture
def ledger(paths) -> Path:
    v3_ledger.create(paths.db)
    return paths.db


def test_messy_accounts_become_one_each(ledger: Path, paths) -> None:
    _execute(ledger, "INSERT INTO accounts (institution, account_name, last4, opened_date, closed_date) VALUES (?, ?, ?, ?, ?)", [
        ("chase", "credit", "1111", "2020-05-01", "2022-01-31"),  # replaced by the next one
        ("chase", "credit", "2222", "2022-02-01", None),
        ("chase", "credit", None, None, None),
        ("chase", "credit", None, "2019-01-01", None),  # saved twice without a number
        ("capitalone", "credit", "3333", "2018-01-01", "2020-01-01"),
        ("capitalone", "credit", "4444", None, "2021-06-30"),
        ("oldbank", "savings", None, None, "2015-01-01"),
        ("amex", "credit", "", None, None),
        ("chase", "checking", "5555", None, None),
    ])
    _execute(ledger, "INSERT INTO source_files (file_hash, relative_path, institution, account_name, parse_status) VALUES (?, ?, ?, ?, ?)", [
        ("f1", "wealthfront/cash/2025/x.pdf", "wealthfront", "cash", "failed"),
        ("f2", "mybank/joint/2025/x.pdf", "mybank", "joint", "pending"),
    ])
    init_db(paths=paths)
    assert _accounts(ledger) == {
        "chase/credit": ("chase_credit", ("1111", "2222"), "2019-01-01", None),
        "chase/checking": ("chase_checking", ("5555",), None, None),
        "capitalone/credit": ("capitalone_credit", ("3333", "4444"), "2018-01-01", "2021-06-30"),
        "amex/credit": ("amex_credit", (), None, None),
        "oldbank/savings": (None, (), None, "2015-01-01"),
        "wealthfront/cash": ("wealthfront_cash", (), None, None),
        "mybank/joint": (None, (), None, None),
    }


def test_each_number_keeps_its_dates(ledger: Path, paths, tmp_path: Path) -> None:
    """Through the upgrade, accounts.yaml and an edit of the account."""
    cards = [("1111", "2020-05-01", "2022-01-31"), ("2222", "2022-02-01", None), (None, "2019-01-01", None)]
    _execute(ledger, "INSERT INTO accounts (institution, account_name, last4, opened_date, closed_date) VALUES ('chase', 'credit', ?, ?, ?)", cards)
    _execute(ledger, "INSERT INTO accounts (institution, account_name, last4, opened_date) VALUES ('amex', 'credit', ?, ?)", [(None, "2018-01-01")])
    init_db(paths=paths)

    def exported() -> list[dict]:
        assert CliRunner().invoke(cli, ["rules", "export-yaml", "--out", str(tmp_path / "out")]).exit_code == 0
        return yaml.safe_load((tmp_path / "out" / "accounts.yaml").read_text())["accounts"]

    def cards_of(entries: list[dict]) -> list[tuple]:
        return [(e.get("last4"), e.get("opened_date"), e.get("closed_date")) for e in entries if e["institution"] == "chase"]

    entries, accounts = exported(), _accounts(ledger)
    assert cards_of(entries) == cards and not any("account_opened_date" in entry for entry in entries)
    assert accounts["chase/credit"] == ("chase_credit", ("1111", "2222"), "2019-01-01", None)
    assert accounts["amex/credit"] == ("amex_credit", (), "2018-01-01", None)
    for _ in range(2):
        result = CliRunner().invoke(cli, ["rules", "import", str(tmp_path / "out"), "--all"])
        assert result.exit_code == 0, result.output
        assert exported() == entries and _accounts(ledger) == accounts

    # Closing the account says nothing about its cards, so both are kept.
    with closing(get_connection(ledger)) as conn, conn:
        save_account(conn, Account("chase", "credit", numbers=("1111", "2222"), opened_date="2020-05-01", closed_date="2024-01-01"))
    entries, accounts = exported(), _accounts(ledger)
    assert cards_of(entries) == cards[:2] and accounts["chase/credit"][2:] == ("2020-05-01", "2024-01-01")
    assert CliRunner().invoke(cli, ["rules", "import", str(tmp_path / "out"), "--all"]).exit_code == 0
    assert exported() == entries and _accounts(ledger) == accounts


def test_references_that_were_broken_before_do_not_stop_the_upgrade(ledger: Path, paths, tmp_path: Path) -> None:
    v3_ledger.add_file(paths, chase_card(tmp_path, "1234", month(2025, 1), [(date(2025, 1, 5), "SHOP", 9)]), "chase_credit")
    _execute(ledger, "DELETE FROM source_files WHERE parse_status = ?", [("parsed",)])
    before = _rows(ledger, "PRAGMA foreign_key_check")
    init_db(paths=paths)
    assert before and _rows(ledger, "PRAGMA foreign_key_check") == before
    assert len(_rows(ledger, "SELECT 1 FROM transactions")) == 1


@pytest.mark.parametrize("missing", ["DELETE FROM statements", "UPDATE transactions SET statement_id = 'gone'"])
def test_a_transaction_of_a_missing_statement_does_not_stop_the_upgrade(ledger: Path, paths, tmp_path: Path, missing: str) -> None:
    v3_ledger.add_file(paths, chase_card(tmp_path, "1234", month(2025, 1), [(date(2025, 1, 5), "SHOP", 9)]), "chase_credit")
    with closing(sqlite3.connect(ledger)) as conn, conn:  # without foreign keys, so nothing cascades
        conn.execute(missing)
    before = _rows(ledger, "SELECT transaction_id, transaction_date, amount FROM transactions")
    broken = _rows(ledger, "PRAGMA foreign_key_check")
    init_db(paths=paths)
    assert broken and _rows(ledger, "PRAGMA foreign_key_check") == broken
    assert _rows(ledger, "SELECT institution, account_name FROM source_files") == [("chase", "credit")]
    result = CliRunner().invoke(cli, ["parse", "--force"])  # which repairs it
    assert result.exit_code == 0, result.output
    assert _rows(ledger, "PRAGMA foreign_key_check") == []
    assert _rows(ledger, "SELECT transaction_id, transaction_date, amount FROM transactions") == before


@pytest.mark.parametrize("command", [["rules", "import", "{}", "--all"], ["accounts", "import", "{}/accounts.yaml"]])
@pytest.mark.parametrize("closed", [True, False])
def test_accounts_listed_twice_without_a_number_are_combined(paths, tmp_path: Path, command: list[str], closed: bool) -> None:
    """As the upgrade does it: the first opening date, and closed only if every entry is."""
    entry = {"institution": "chase", "account_name": "credit"}
    entries = [
        {**entry, "opened_date": "2018-01-01", "closed_date": "2020-01-01"},
        {**entry, "opened_date": "2020-02-01", **({"closed_date": "2024-01-01"} if closed else {})},
    ]
    folder = tmp_path / "yaml"
    folder.mkdir()
    (folder / "accounts.yaml").write_text(yaml.safe_dump({"accounts": entries}))
    init_db(paths=paths)
    for _ in range(2):
        result = CliRunner().invoke(cli, [part.format(folder) for part in command])
        assert result.exit_code == 0, result.output
        assert _accounts(paths.db)["chase/credit"][2:] == ("2018-01-01", "2024-01-01" if closed else None)
        assert _rows(paths.db, "SELECT opened_date FROM account_numbers ORDER BY 1") == [("2018-01-01",), ("2020-02-01",)]


def test_the_card_number_in_a_file_name_is_noted(ledger: Path, paths, tmp_path: Path) -> None:
    rows = [(date(2025, 1, 5), "SHOP", 9)]
    v3_ledger.add_file(paths, chase_card(tmp_path, "1234", month(2025, 1), rows), "chase_credit")
    v3_ledger.add_file(paths, chase_card(tmp_path, "1234", month(2025, 2), [(date(2025, 2, 5), "SHOP", 9)], name="x.pdf"), "chase_credit")
    init_db(paths=paths)
    numbers = "SELECT account_numbers FROM statements ORDER BY statement_start_date"
    assert _rows(ledger, numbers) == [("1234",), (None,)]
    with closing(get_connection(ledger)) as conn:
        pipeline.parse_all(conn, paths, force=True)
    assert _rows(ledger, numbers) == [("1234",), ("1234",)]


def test_overrides_without_an_id_can_be_deleted_afterwards(ledger: Path, paths) -> None:
    rows = [(None, "SHOP", None, "A"), (None, "SHOP", None, "A"), ("", None, "t1", "B"), ("named", "X", None, "C")]
    _execute(ledger, "INSERT INTO category_overrides (id, pattern, transaction_id, category) VALUES (?, ?, ?, ?)", rows)
    init_db(paths=paths)
    after = _rows(ledger, "SELECT id, pattern, transaction_id, category FROM category_overrides ORDER BY rowid")
    assert [row[1:] for row in after] == [row[1:] for row in rows]
    assert len({row[0] for row in after}) == 4 and all(row[0] for row in after) and after[3][0] == "named"


CONTENT = {
    "transactions": "SELECT * FROM transactions ORDER BY transaction_id",
    "statements": "SELECT id, source_file_hash, institution, account_name, account_type, statement_start_date, "
                  "statement_end_date, beginning_balance, ending_balance, total_credits, total_debits, parser_name, "
                  "parser_version, imported_at FROM statements ORDER BY id",
    "source rows": "SELECT id, statement_id, line_number, raw_text, posted_date, transaction_date, description, amount, "
                   "direction, category_raw, reference_number FROM raw_transactions ORDER BY id",
    "files": "SELECT * FROM source_files ORDER BY file_hash",
    "merchant rules": "SELECT * FROM merchant_rules ORDER BY rule_id",
    "category rules": "SELECT * FROM category_rules ORDER BY rule_id",
    "named overrides": "SELECT * FROM category_overrides WHERE id IS NOT NULL AND id NOT LIKE 'upgrade:%' ORDER BY id",
    "override targets": "SELECT pattern, transaction_id, merchant, category, subcategory FROM category_overrides ORDER BY rowid",
    "counterparties": "SELECT * FROM internal_counterparties ORDER BY name",
}


def _content(db: Path) -> dict[str, list[tuple]]:
    return {name: _rows(db, sql) for name, sql in CONTENT.items()}


def _large_ledger(paths, folder: Path, seed: int) -> None:
    rng = random.Random(seed)
    v3_ledger.create(paths.db)
    for number in range(1, 13):
        start, end = month(2024, number)
        days = [start + timedelta(days=rng.randrange((end - start).days + 1)) for _ in range(rng.randrange(5, 60))]
        rows = [(day, rng.choice(["COSTCO WHSE", "SHELL OIL", "CAFE"]), rng.randrange(1, 9999) / 100) for day in sorted(days)]
        v3_ledger.add_file(paths, chase_card(folder, "1234", (start, end), rows), "chase_credit")
        activity = [(*row, str(n) if rng.random() < 0.8 else None) for n, row in enumerate(rows)]
        v3_ledger.add_file(paths, amex(folder, f"activity {number}.csv", activity), "amex_credit")
    with closing(sqlite3.connect(paths.db)) as conn, conn:
        ids = [row[0] for row in conn.execute("SELECT transaction_id FROM transactions ORDER BY rowid")]
        for number, transaction_id in enumerate(rng.sample(ids, 40)):
            conn.execute("INSERT INTO category_overrides (id, transaction_id, category) VALUES (?, ?, 'Gifts')",
                         (f"o{number}" if number % 3 else None, transaction_id))
        for number, (one, other) in enumerate(zip(ids[::25], ids[13::25])):
            conn.execute("UPDATE transactions SET transfer_pair_id = ? WHERE transaction_id IN (?, ?)", (f"p{number}", one, other))
        conn.execute("UPDATE transactions SET category_normalized = 'Dining', merchant_normalized = 'Cafe' WHERE description_raw = 'CAFE'")
        conn.execute("UPDATE source_files SET parse_status = 'failed', parse_error = 'x' WHERE rowid % 5 = 0")


@pytest.mark.parametrize("seed", range(4))
def test_a_large_ledger_keeps_every_row(paths, tmp_path: Path, seed: int) -> None:
    _large_ledger(paths, tmp_path, seed)
    before = _content(paths.db)
    init_db(paths=paths)
    after = _content(paths.db)
    # The built-in rules are filled in when a ledger opens, as they always were.
    assert {k: v for k, v in after.items() if not k.endswith("rules")} == {
        k: v for k, v in before.items() if not k.endswith("rules")
    }
    assert _rows(paths.db, "SELECT COUNT(*) FROM raw_transactions WHERE transaction_id IS NULL") == [(0,)]
    assert _rows(
        paths.db, "SELECT COUNT(*) FROM raw_transactions r JOIN transactions t USING (transaction_id) "
        "WHERE r.description != t.description_raw OR r.statement_id != t.statement_id"
    ) == [(0,)]
    [copy] = paths.backups.glob("auto-*-v3.sqlite")
    assert _content(copy) == before

    # Reading every file again changes no ID, whatever state it was in.
    with closing(get_connection(paths.db)) as conn:
        assert pipeline.parse_all(conn, paths, force=True)["failed"] == 0
    identity = "SELECT transaction_id, transaction_date, description_raw, amount, source_file_hash FROM transactions ORDER BY 1"
    assert _rows(paths.db, identity) == _rows(copy, identity)


def test_a_file_whose_rows_do_not_line_up_is_linked_when_read_again(paths, tmp_path: Path) -> None:
    v3_ledger.create(paths.db)
    rows = [(date(2025, 1, 3), "SHOP", 5, "1"), (date(2025, 1, 4), "CAFE", 6, "2")]
    file_hash = v3_ledger.add_file(paths, amex(tmp_path, "a.csv", rows), "amex_credit")
    _execute(paths.db, "DELETE FROM raw_transactions WHERE description = ?", [("SHOP",)])
    before = _rows(paths.db, "SELECT * FROM transactions ORDER BY 1")
    init_db(paths=paths)
    assert _rows(paths.db, "SELECT * FROM transactions ORDER BY 1") == before
    assert _rows(paths.db, "SELECT transaction_id FROM raw_transactions") == [(None,)]
    with closing(get_connection(paths.db)) as conn:
        assert pipeline.parse_all(conn, paths, force=True)["parsed"] == 1
    linked = _rows(paths.db, "SELECT transaction_id FROM raw_transactions ORDER BY 1")
    assert linked == [(row[0],) for row in before]
    assert _rows(paths.db, "SELECT source_file_hash FROM transactions") == [(file_hash,)] * 2


def test_a_file_in_another_folder_keeps_the_account_of_its_data(paths, tmp_path: Path) -> None:
    """The database decides, not the folder."""
    v3_ledger.create(paths.db)
    v3_ledger.add_file(paths, chase_card(tmp_path, "1234", month(2025, 1), [(date(2025, 1, 5), "SHOP", 9)]), "chase_credit")
    _execute(paths.db, "UPDATE source_files SET account_name = ?", [("checking",)])
    before = _rows(paths.db, "SELECT * FROM transactions")
    init_db(paths=paths)
    assert _rows(paths.db, "SELECT account_name FROM source_files") == [("credit",)]
    [file] = paths.raw.rglob("*.pdf")
    moved = paths.raw / "chase" / "checking" / "2025" / file.name
    moved.parent.mkdir(parents=True)
    file.rename(moved)
    with closing(get_connection(paths.db)) as conn:
        assert pipeline.parse_all(conn, paths, force=True) | {"warnings": 0} == {
            "parsed": 1, "skipped": 0, "failed": 0, "warnings": 0, "total": 1,
        }
    [after] = _rows(paths.db, "SELECT transaction_id, account_name FROM transactions")
    assert after == (before[0][0], "credit") and len(_rows(paths.db, "SELECT 1 FROM statements")) == 1


@pytest.mark.skipif(not hasattr(signal, "SIGKILL"), reason="needs SIGKILL")
def test_a_kill_during_the_upgrade_leaves_the_original(paths, tmp_path: Path) -> None:
    _large_ledger(paths, tmp_path, 1)
    before = _content(paths.db)
    script = textwrap.dedent("""
        import sys, time
        from pathlib import Path
        from ledgerlift import migrations
        def pause(conn):
            migrations._to_v4(conn)
            print("upgraded", flush=True)
            time.sleep(60)
        migrations.upgrade(Path(sys.argv[1]), Path(sys.argv[2]), steps=[pause])
    """)
    process = subprocess.Popen(
        [sys.executable, "-c", script, str(paths.db), str(paths.backups)], stdout=subprocess.PIPE, env=os.environ
    )
    assert process.stdout.readline() == b"upgraded\n"
    process.send_signal(signal.SIGKILL)
    process.wait()
    process.stdout.close()
    assert _content(paths.db) == before and _rows(paths.db, "SELECT version FROM schema_versions") == [(3,)]
    [copy] = paths.backups.glob("auto-*.sqlite")
    assert _content(copy) == before and _rows(copy, "PRAGMA integrity_check") == [("ok",)]
    init_db(paths=paths)
    assert _rows(paths.db, "SELECT version FROM schema_versions") == [(migrations.CURRENT_SCHEMA_VERSION,)]


# --- Commands while the app is open ---------------------------------------------


READING = (["status"], ["transfers"], ["reconcile"], ["coverage"], ["unresolved", "merchants"], ["rules", "export-yaml", "--out", "OUT"])


@pytest.mark.parametrize("command", READING, ids=" ".join)
def test_no_command_upgrades_a_ledger_that_is_open(ledger: Path, tmp_path: Path, command: list[str]) -> None:
    command = [str(tmp_path / "out") if part == "OUT" else part for part in command]
    with writer_lock(ledger):
        result = CliRunner().invoke(cli, command)
        assert result.exit_code == 1 and "already open" in result.output
        assert _rows(ledger, "SELECT version FROM schema_versions") == [(3,)]
    result = CliRunner().invoke(cli, command)
    assert "already open" not in result.output
    assert _rows(ledger, "SELECT version FROM schema_versions") == [(4,)]
    with writer_lock(ledger):  # up to date, so reading is fine again
        assert "already open" not in CliRunner().invoke(cli, command).output


# --- accounts.yaml --------------------------------------------------------------


def _import_accounts(path: Path, entries: list[dict]) -> str:
    path.write_text(yaml.safe_dump({"accounts": entries}))
    result = CliRunner().invoke(cli, ["rules", "import", str(path)])
    assert result.exit_code == 0, result.output
    return result.output


def test_importing_accounts_again_does_not_double_them(paths, tmp_path: Path) -> None:
    init_db(paths=paths)
    old_format = [{"institution": "amex", "account": "credit", "opened_date": "2020-01-01"},
                  {"institution": "chase", "account": "credit", "last4": 1111}]
    for _ in range(3):
        _import_accounts(tmp_path / "accounts.yaml", old_format)
    assert _accounts(paths.db) == {
        "amex/credit": ("amex_credit", (), "2020-01-01", None), "chase/credit": ("chase_credit", ("1111",), None, None),
    }


def test_accounts_round_trip_through_yaml(paths, tmp_path: Path) -> None:
    init_db(paths=paths)
    entries = [
        {"institution": "chase", "account_name": "credit-7777", "last4": number, "statement_type": "chase_credit",
         "display_name": "Travel card"} for number in ("7777", "8888")
    ]
    _import_accounts(tmp_path / "accounts.yaml", entries)
    before = _accounts(paths.db)
    assert CliRunner().invoke(cli, ["rules", "export-yaml", "--out", str(tmp_path / "out")]).exit_code == 0
    assert yaml.safe_load((tmp_path / "out" / "accounts.yaml").read_text())["accounts"] == entries
    with closing(get_connection(paths.db)) as conn, conn:
        conn.execute("DELETE FROM accounts")
    result = CliRunner().invoke(cli, ["rules", "import", str(tmp_path / "out"), "--all"])
    assert result.exit_code == 0, result.output
    assert _accounts(paths.db) == before
