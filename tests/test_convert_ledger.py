"""The one-time conversion of a ledger with schema 4.

ledger.v4.sql was written by LedgerLift at commit 8df3c0e from the files in write_files(), without
its built-in rules. It has every type of statement, two SoFi accounts with savings, two cards in
one account, exports that overlap, corrections, a removed file, and rules that name accounts.
"""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest
from click.testing import CliRunner

from ledgerlift.accounts import list_accounts
from ledgerlift.cli import cli
from ledgerlift.paths import DB_NAME, resolve_paths
from ledgerlift.services import statements
from ledgerlift.store import get_connection
from ledgerlift.writer_lock import writer_lock
from tests import statement_files as files

SCRIPT = Path(__file__).parents[1] / "scripts" / "convert_ledger.py"
spec = importlib.util.spec_from_file_location("convert_ledger", SCRIPT)
script = importlib.util.module_from_spec(spec)
spec.loader.exec_module(script)


def day(month: int, number: int) -> date:
    return date(2025, month, number)


def month(number: int):
    return files.month(2025, number)


def write_files(raw: Path) -> Path:
    """Write the imported files where the old version put them. Returns the one it had removed."""
    def folder(account: str) -> Path:
        return raw / account / "2025"

    for m in (1, 2, 4):
        files.chase_checking(folder("chase/checking"), "5555", month(m), [
            (day(m, 3), "DIRECT DEP ACME PAYROLL", 3000), (day(m, 10), "CHASE CREDIT CRD AUTOPAY 1", -500 - m),
            (day(m, 12), "Online Transfer to SAV", -200), (day(m, 15), "Zelle payment to JANE", -40 - m),
            (day(m, 20), "CITY RENT", -1500),
        ])
    cards = folder("chase/credit")
    files.chase_card(cards, "1111", month(1), [
        (day(1, 5), "COSTCO WHSE", 20.25), (day(1, 10), "AUTOMATIC PAYMENT - THANK YOU", -501), (day(1, 11), "AMAZON MKTPL", 33.1),
    ], beginning=900)
    files.chase_card(cards, "2222", month(1), [(day(1, 5), "COSTCO WHSE", 20.25), (day(1, 9), "SHELL OIL", 44)])
    files.chase_card(cards, "2222", month(2), [
        (day(2, 5), "UNKNOWN PLACE 12", 9.99), (day(2, 10), "AUTOMATIC PAYMENT - THANK YOU", -502),
    ], beginning=900)
    files.chase_card(folder("chase/credit-7777"), "7777", month(1), [(day(1, 6), "HOTEL", 310)])
    files.capital_one(folder("capitalone/credit"), "9000", month(1), [
        (day(1, 8), "WHOLE FOODS MARKET", 85.01), (day(1, 20), "CAPITAL ONE PYMT", -50),
    ])
    files.deserve(folder("deserve/credit"), "3961", month(2), [(day(2, 8), "CAMPUS CAFE", 12.5), (day(2, 20), "PAYMENT", -30)])
    files.wealthfront_cash(folder("wealthfront/cash"), month(1), [
        (day(1, 12), "ACH Direct Deposit CHASE", 200), (day(1, 25), "INTEREST", 3.21),
    ])
    files.green_dot(folder("wealthfront/cash_greendot"), month(2), [
        (day(2, 12), "ONLINE TRANSFER CHASE", 200), (day(2, 14), "CORNER SHOP", -8),
    ])
    files.sofi(folder("sofi/bank"), "sofi-jan.pdf", month(1),
               [(day(1, 7), "GUSTO PAY", 750), (day(1, 8), "To Savings", -100)],
               [(day(1, 8), "From Checking", 100), (day(1, 31), "Interest earned", 1.5)])
    files.sofi(folder("sofi/bank"), "sofi-feb.pdf", month(2), [(day(2, 7), "GUSTO PAY", 750)], [(day(2, 28), "Interest earned", 1.75)])
    files.sofi(folder("sofi/bank-4567"), "sofi-joint.pdf", month(3), [(day(3, 7), "GUSTO PAY", 10)], [(day(3, 8), "Interest earned", 5)])
    amex = folder("amex/credit")
    files.amex(amex, "a.csv", [
        (day(1, 3), "GROCER", 50, "1"), (day(1, 20), "PENDING DINER", 40, None),
        (day(1, 22), "PENDING CAFE", 7, None), (day(1, 28), "FURNITURE", 200, "2"),
    ])
    files.amex(amex, "b.csv", [
        (day(1, 15), "BOOKS", 25, "3"), (day(1, 20), "DINER 0042 NY", 40, None), (day(1, 22), "CAFE 17", 7, None),
        (day(1, 28), "FURNITURE", 200, "2"), (day(2, 9), "SHOES", 80, "4"),
    ])
    files.amex(amex, "c.csv", [(day(2, 9), "SHOES", 80, "4"), (day(3, 1), "AUTOPAY PAYMENT", -300, "5"), (day(3, 4), "LAMP", 15, "6")])
    return files.chase_card(raw.parent / "elsewhere", "2222", month(3), [(day(3, 5), "GONE SHOP", 77)])


class Old:
    """A home folder with the old ledger, and what the script is told about it."""

    def __init__(self, folder: Path) -> None:
        self.vault = folder / "vault"
        self.vault.mkdir(parents=True)
        self.env = {"LEDGERLIFT_HOME": str(folder), "LEDGERLIFT_VAULT": str(self.vault)}
        self.paths = resolve_paths(self.env)
        self.db = self.paths.db
        self.backups = self.paths.backups
        (self.vault / "accounts.yaml").write_text("accounts: [{last4: '1111', institution: chase, account: credit}]\n")
        self.removed_file = write_files(self.paths.raw)
        with closing(sqlite3.connect(self.db)) as conn:
            conn.executescript((Path(__file__).parent / "ledger.v4.sql").read_text(encoding="utf-8"))
            conn.execute("PRAGMA journal_mode=WAL")  # as the app leaves it

    def arguments(self, mode: str) -> list[str]:
        return [f"--{mode}", "--ledger", str(self.db), "--raw", str(self.paths.raw), "--vault", str(self.vault),
                "--backups", str(self.backups)]

    def run(self, mode: str) -> int:
        return script.main(self.arguments(mode))

    def content(self) -> list[str]:
        with closing(sqlite3.connect(self.db)) as conn:
            return list(conn.iterdump())

    def query(self, sql: str) -> list[tuple]:
        with closing(sqlite3.connect(self.db)) as conn:
            return conn.execute(sql).fetchall()

    def columns(self, table: str) -> list[str]:
        return [row[1] for row in self.query(f"PRAGMA table_info({table})")]

    def change(self, sql: str) -> None:
        with closing(sqlite3.connect(self.db)) as conn, conn:
            conn.execute(sql)


@pytest.fixture
def old(tmp_path, monkeypatch):
    monkeypatch.setattr(script.tempfile, "tempdir", str(tmp_path / "temporary"))
    (tmp_path / "temporary").mkdir()
    yield Old(tmp_path / "home")
    assert list((tmp_path / "temporary").iterdir()) == []  # no copy stays behind


def process(env: dict[str, str]) -> None:
    result = CliRunner(env=env).invoke(cli, ["run"])
    assert result.exit_code == 0, result.output


def by_id(old: Old, name: str) -> list[tuple]:
    where = "institution, account_name FROM transactions t" if name == "account_name" else (
        "institution, short_name FROM transactions t JOIN accounts a ON a.id = t.account_id"
    )
    return old.query(
        "SELECT transaction_id, transaction_date, amount, description_raw, direction, category_normalized, subcategory_normalized, "
        f"merchant_normalized, category_rule_id, merchant_rule_id, transfer_pair_id, {where} ORDER BY 1"
    )


def test_apply_changes_only_how_accounts_are_named(old, capsys):
    before, rows, corrections = by_id(old, "account_name"), old.content(), old.query("SELECT * FROM category_overrides")

    assert old.run("apply") == 0

    assert by_id(old, "short_name") == before
    assert old.query("SELECT * FROM category_overrides") == corrections
    assert old.query("SELECT version FROM schema_versions") == [(5,)]
    assert old.query("SELECT name, (SELECT COUNT(DISTINCT owner_id) FROM accounts) FROM people") == [("Me", 1)]
    assert old.query(
        "SELECT part.short_name, bank.short_name FROM accounts part JOIN accounts bank ON bank.id = part.savings_of ORDER BY 1"
    ) == [("bank-4567-savings", "bank-4567"), ("savings", "bank")]
    # The rule for "credit" at any bank stands where it did, once for each account.
    assert old.query(
        "SELECT r.id, r.when_institution, a.institution || '/' || a.short_name FROM category_rules r "
        "LEFT JOIN accounts a ON a.id = r.when_account_id WHERE r.priority = 300 ORDER BY r.rule_id"
    ) == [
        ("rent", None, "chase/checking"), ("cards", None, "chase/credit"), ("cards", None, "capitalone/credit"),
        ("cards", None, "deserve/credit"), ("cards", None, "amex/credit"), ("later", None, None),
    ]

    copy, = old.backups.iterdir()
    with closing(sqlite3.connect(copy / DB_NAME)) as conn:
        assert list(conn.iterdump()) == rows
    assert "last4: '1111'" in (copy / "accounts.yaml").read_text()
    assert len((copy / "statement-files.txt").read_text().splitlines()) == 17
    assert "account: chase/checking" in (old.vault / "accounts.yaml").read_text()

    printed = capsys.readouterr().out
    assert "FAIL" not in printed and "3 category rule(s) were added" in printed
    for private in ("ACME", "JANE", "Venture", "Travel", "Housing", "5555", "1500"):
        assert private not in printed

    assert old.run("apply") == 1
    assert "converted already" in capsys.readouterr().err


def test_the_converted_ledger_works_as_before(old):
    before = by_id(old, "account_name")
    assert old.run("apply") == 0
    process(old.env)
    result = {row[0]: row for row in by_id(old, "short_name")}
    # The dump has no built-in rules, so those are added again here. They gave the same results before.
    assert result == {row[0]: row for row in before}

    # Removing files and adding them again gives the same IDs, and corrections apply again.
    assert [row[5] for row in before if row[3] == "SHELL OIL"] == ["Gifts"]
    with closing(get_connection(old.db)) as conn:
        for name in ("sofi/bank/2025/sofi-jan.pdf", "amex/credit/2025/c.csv", "chase/credit/2025/20250131-statements-2222-.pdf"):
            path = old.paths.raw / name
            content = path.read_bytes()
            file_hash, = conn.execute("SELECT file_hash FROM source_files WHERE relative_path LIKE ?", (f"%{name}",)).fetchone()
            statements.remove(conn, old.paths, file_hash)
            path.write_bytes(content)
    process(old.env)
    assert {row[0]: row for row in by_id(old, "short_name")} == {row[0]: row for row in before}

    # The old version removed this one. Its correction waited for it.
    shutil.copy2(old.removed_file, old.paths.raw / "chase/credit/2025" / old.removed_file.name)
    process(old.env)
    gone, = (row for row in by_id(old, "short_name") if row[3] == "GONE SHOP")
    assert gone[5] == "Oddities"
    with closing(get_connection(old.db)) as conn:
        assert len(list_accounts(conn)) == 13


@pytest.mark.parametrize("mode", ["check", "try"])
def test_check_and_try_change_nothing(old, mode):
    before = {path: path.read_bytes() for path in old.paths.home.rglob("*") if path.is_file()}
    assert old.run(mode) == 0
    after = {path: path.read_bytes() for path in old.paths.home.rglob("*") if path.is_file()}
    assert after == before  # not even a lock file is new


def raw_file(old: Old, name: str) -> Path:
    return next(old.paths.raw.rglob(name))


SOME_FILE = "(SELECT file_hash FROM source_files WHERE relative_path LIKE '%/c.csv')"


@pytest.mark.parametrize(
    ("spoil", "reason"),
    [
        (lambda old: old.change("UPDATE schema_versions SET version = 3"), "has schema 3"),
        (lambda old: old.change("DELETE FROM schema_versions"), "has no schema version"),
        (lambda old: old.change("UPDATE statements SET parser_version = '' WHERE institution = 'deserve'"), "wrong dates"),
        (lambda old: old.change("INSERT INTO pipeline_meta VALUES ('unchecked_accounts', '[]')"), "cover the same days"),
        (lambda old: old.change("UPDATE raw_transactions SET transaction_id = NULL WHERE statement_id IN "
                                f"(SELECT id FROM statements WHERE source_file_hash = {SOME_FILE})"), "1 statement file(s) have rows without a link"),
        (lambda old: old.change("UPDATE raw_transactions SET transaction_id = NULL WHERE id = 1"), "1 statement file(s) have rows without a link"),
        (lambda old: old.change("UPDATE raw_transactions SET transaction_id = 'gone' WHERE id = 1"), "1 statement file(s) have rows without a link"),
        (lambda old: old.change("INSERT INTO statements SELECT 'second', " + ", ".join(old.columns("statements")[1:]) + " FROM statements LIMIT 1"),
         "1 statement file(s) have rows without a link"),
        (lambda old: old.change("UPDATE transactions SET account_name = 'lost' WHERE institution = 'deserve'"), "row(s) of transactions"),
        (lambda old: old.change(f"UPDATE source_files SET account_name = 'lost' WHERE file_hash = {SOME_FILE}"), "row(s) of source_files"),
        (lambda old: old.change("INSERT INTO source_files (file_hash, relative_path, institution, account_name, parse_status) "
                                "VALUES ('x', 'chase/lost/x.pdf', 'chase', 'lost', 'failed')"),
         "1 of these files could never be read, which can be why the account is missing. Remove them"),
        (lambda old: old.change(f"UPDATE statements SET account_name = 'lost' WHERE source_file_hash = {SOME_FILE}"), "another account"),
        (lambda old: old.change("UPDATE category_rules SET when_account_name = 'lost' WHERE id = 'cards'"), "1 category rule(s)"),
        (lambda old: old.change("UPDATE category_rules SET when_institution = 'amex' WHERE id = 'rent'"), "1 category rule(s)"),
        (lambda old: old.change("ALTER TABLE accounts ADD COLUMN note TEXT"), "didn't make"),
        (lambda old: old.change("INSERT INTO account_numbers (account_id, last4) VALUES (999, '0000')"), "1 broken references"),
        (lambda old: raw_file(old, "c.csv").unlink(), "1 statement file(s) are missing"),
        (lambda old: raw_file(old, "c.csv").write_text("changed"), "1 statement file(s) have changed"),
    ],
)
def test_reasons_to_stop(old, capsys, spoil, reason):
    spoil(old)
    before = old.content()
    for mode in ("check", "apply"):
        assert old.run(mode) == 1
        assert reason in capsys.readouterr().err
    assert old.content() == before
    assert not old.backups.exists()


def test_stops_while_the_app_is_open(old, capsys):
    with writer_lock(old.db):
        assert old.run("apply") == 1
    assert "not changed" in capsys.readouterr().err


def failing_connection(fail):
    """A connection that calls fail() before each statement while a transaction is open."""
    class Connection(sqlite3.Connection):
        def execute(self, sql, *args):
            if self.in_transaction and sql != "ROLLBACK":
                fail(sql)
            return super().execute(sql, *args)

    return Connection


def convert_with(old: Old, monkeypatch, fail) -> None:
    connect = sqlite3.connect
    with monkeypatch.context() as patch:
        patch.setattr(script.sqlite3, "connect", lambda *args, **kwargs: connect(*args, **kwargs, factory=failing_connection(fail)))
        script.convert_and_compare(old.db, lambda text: None)


def test_a_failure_at_any_statement_changes_nothing(old, monkeypatch, tmp_path):
    before = old.content()
    executed = []
    original = old.db
    old.db = tmp_path / "copy.sqlite"
    shutil.copy2(original, old.db)
    convert_with(old, monkeypatch, executed.append)
    assert executed[-1] == "COMMIT" and len(executed) > 100

    old.db = original
    for number in range(len(executed)):
        left = iter(range(number))

        def fail(sql, left=left):
            if next(left, None) is None:
                raise sqlite3.OperationalError("disk I/O error")

        with pytest.raises(sqlite3.OperationalError):
            convert_with(old, monkeypatch, fail)
        assert old.query("SELECT version FROM schema_versions") == [(4,)]
    assert old.content() == before


@pytest.mark.parametrize(
    "damage",
    [
        "UPDATE transactions SET amount = amount + 0.01 WHERE description_raw = 'LAMP'",
        "UPDATE transactions SET account_id = 1 WHERE description_raw = 'LAMP'",
        "UPDATE transactions SET transfer_pair_id = NULL",
        "UPDATE statements SET ending_balance = 1 WHERE rowid = 3",
        "UPDATE raw_transactions SET transaction_id = NULL WHERE id = 9",
        "UPDATE accounts SET display_name = 'x' WHERE short_name = 'cash'",
        "UPDATE accounts SET savings_of = NULL",
        "UPDATE category_rules SET rule_id = 999 WHERE id = 'rent'",
        "DELETE FROM category_overrides WHERE category = 'Oddities'",
        "DELETE FROM different_transactions",
        "DELETE FROM removed_files",
        "UPDATE source_files SET relative_path = 'x' WHERE rowid = 2",
        "INSERT INTO people (name) VALUES ('Someone')",
        "DROP INDEX idx_txn_account",
    ],
)
def test_any_difference_rolls_everything_back(old, monkeypatch, capsys, damage):
    before, convert = old.content(), script.convert

    def damaged(conn):
        convert(conn)
        conn.execute(damage)

    monkeypatch.setattr(script, "convert", damaged)
    with pytest.raises(script.Stop, match="check"):
        script.convert_and_compare(old.db, print)
    assert "FAIL" in capsys.readouterr().out
    assert old.content() == before


def test_without_a_safety_copy_nothing_is_converted(old, monkeypatch, capsys):
    before = old.content()

    def full(*args):
        raise OSError("No space left on device")

    monkeypatch.setattr(script.shutil, "copy2", full)
    assert old.run("apply") == 1
    assert old.content() == before
    assert [path.name.endswith("-incomplete") for path in old.backups.iterdir()] == [True]
    assert "not changed" in capsys.readouterr().err


def test_rule_files_that_cannot_be_written_are_written_at_the_next_refresh(old, monkeypatch, capsys):
    write, before = script._write_vault, (old.vault / "accounts.yaml").read_text()

    def fail(db, vault):
        if vault == old.vault:
            raise OSError("read-only")
        write(db, vault)

    monkeypatch.setattr(script, "_write_vault", fail)
    assert old.run("apply") == 0
    assert "couldn't be written" in capsys.readouterr().out
    assert old.query("SELECT version FROM schema_versions") == [(5,)]
    assert (old.vault / "accounts.yaml").read_text() == before

    process(old.env)
    assert "account: chase/checking" in (old.vault / "accounts.yaml").read_text()


@pytest.mark.skipif(not hasattr(signal, "SIGKILL"), reason="needs SIGKILL")
@pytest.mark.parametrize("moment", [r"DROP TABLE main\.transactions", "UPDATE schema_versions", "COMMIT"])
def test_a_killed_conversion_changes_nothing(old, moment):
    before = old.content()
    code = f"""
import os, re, runpy, signal, sqlite3, sys
connect = sqlite3.connect
class Connection(sqlite3.Connection):
    def execute(self, sql, *args):
        if self.live and re.match({moment!r}, sql):
            super().execute("PRAGMA cache_size=1")
            os.kill(os.getpid(), signal.SIGKILL)
        return super().execute(sql, *args)
def opened(path, *args, **kwargs):
    conn = connect(path, *args, **kwargs, factory=Connection)
    conn.live = str(path) == {str(old.db)!r}
    return conn
sqlite3.connect = opened
sys.argv = {["convert", *old.arguments("apply")]!r}
runpy.run_path({str(SCRIPT)!r}, run_name="__main__")
"""
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env={**os.environ, "TMPDIR": str(old.paths.home)})
    assert result.returncode == -signal.SIGKILL, result.stderr
    assert "Converting the ledger:" in result.stdout
    assert old.content() == before
    assert old.run("apply") == 0  # and it can simply be run again


def test_the_next_run_deletes_only_what_a_killed_one_left(old, tmp_path, capsys):
    temporary = tmp_path / "temporary"
    killed, in_use, foreign = (temporary / f"ledgerlift-try-{name}" for name in ("killed", "used", "foreign"))
    for folder in (killed, in_use):
        folder.mkdir()
        with writer_lock(folder / "copy.sqlite"):
            (folder / "copy.sqlite").write_text("private")
            (folder / "vault").mkdir()
    foreign.mkdir()
    (foreign / "copy.sqlite").write_text("not from this script")
    with writer_lock(in_use / "copy.sqlite"):
        assert old.run("check") == 0
    assert not killed.exists() and (in_use / "copy.sqlite").exists() and (foreign / "copy.sqlite").exists()
    assert str(killed) in capsys.readouterr().out
    assert old.run("check") == 0
    assert not in_use.exists()
    shutil.rmtree(foreign)


@pytest.mark.skipif(not hasattr(signal, "SIGKILL"), reason="needs SIGKILL")
def test_a_killed_trial_is_cleaned_up_by_the_next_run(old, tmp_path):
    code = f"""
import os, runpy, signal, sys
script = runpy.run_path({str(SCRIPT)!r})
script["try_conversion"].__globals__["convert_and_compare"] = lambda *args: os.kill(os.getpid(), signal.SIGKILL)
script["main"]({old.arguments("try")!r})
"""
    temporary = tmp_path / "temporary"
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env={**os.environ, "TMPDIR": str(temporary)})
    assert result.returncode == -signal.SIGKILL, result.stderr
    left, = temporary.iterdir()
    assert (left / "copy.sqlite").exists() and str(left) in result.stdout
    assert old.run("check") == 0
    assert not left.exists()


def test_the_app_refuses_the_old_ledger_and_changes_nothing(old):
    before = {path: path.read_bytes() for path in old.paths.home.rglob("*") if path.is_file()}
    for command in (["run"], ["status"], ["app", "--no-browser"], ["backup-zip"], ["export"], []):
        result = CliRunner(env=old.env).invoke(cli, command)
        assert result.exit_code != 0
        assert re.search(r"older|earlier", result.output), result.output
    assert {path: path.read_bytes() for path in old.paths.home.rglob("*") if path.is_file()} == before
