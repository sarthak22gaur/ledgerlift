"""Recognizing statement files, and adding them from the command line."""

from __future__ import annotations

import textwrap
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest
from click.testing import CliRunner

from ledgerlift.accounts import create_account, learn_numbers, list_accounts, move_numbers
from ledgerlift.cli import cli
from ledgerlift.detection import detect
from ledgerlift.hashing import hash_file
from ledgerlift.linking import move_statement
from ledgerlift.paths import Paths
from ledgerlift.pipeline import parse_file
from ledgerlift.services.statements import remove
from ledgerlift.store import get_connection, init_db, transaction
from tests.statement_files import AMEX_HEADER, amex, chase_card, chase_checking, month, write_pdf
from tests.test_chase_credit_parser import SAMPLE_CHASE_CC_TEXT
from tests.test_sofi_parser import SAMPLE_SOFI_PAGE1, SAMPLE_SOFI_SAVINGS_PAGE

JANUARY = month(2025, 1)
SHOP = (date(2025, 1, 5), "SHOP", 9)

CAPITAL_ONE = """\
Venture X Card | Visa Infinite ending in 9000
Feb 14, 2025 - Mar 16, 2025 | 31 days in Billing Cycle
Previous Balance $100.00
New Balance $185.01
JOHN DOE #9000: Transactions
Feb 18 Feb 19 WHOLE FOODS MARKET #1234 $85.01
Total Transactions for This Period $85.01
"""
WEALTHFRONT = """\
Wealthfront Brokerage LLC
Individual Cash Account | January 1 - 31, 2026
Starting Balance $100.00
Ending Balance $145.00
Deposits/Credits to Wealthfront Brokerage
1/5/2026 ACH Direct Deposit Received EXAMPLE PAYROLL $50.00
Withdrawals/Debits from Wealthfront Brokerage
1/8/2026 ACH Direct Withdrawal Disbursed EXAMPLE SHOP -$5.00
"""
GREEN_DOT = """\
Wealthfront Cash Account, provided by Green Dot Bank
Account 1234-5678-9012-34
Jan. 06, 2026 to Feb. 05, 2026
Beginning Balance on Jan. 06, 2026 $100.00
Ending Balance on Feb. 05, 2026 $90.00
TRANSACTIONS
01/10/2026 SHOP - $10.00
Debit
SWEEP TRANSACTIONS
"""


@pytest.mark.parametrize(("text", "kind", "numbers"), [
    (SAMPLE_CHASE_CC_TEXT, "chase_credit", ("9999",)),
    (CAPITAL_ONE, "capitalone_credit", ("9000",)),
    (WEALTHFRONT, "wealthfront_cash", ()),
    (GREEN_DOT, "wealthfront_cash_greendot", ()),
    (SAMPLE_SOFI_PAGE1 + "\n" + SAMPLE_SOFI_SAVINGS_PAGE, "sofi_bank", ("4567", "8901")),
], ids=lambda value: value if isinstance(value, str) and len(value) < 30 else "")
def test_statements_are_recognized_by_their_text(tmp_path: Path, text: str, kind: str, numbers: tuple) -> None:
    file = write_pdf(tmp_path / "download (3).pdf", textwrap.dedent(text))
    detected = detect(file, hash_file(file))
    assert list(detected.reads) == [kind], detected.reason
    assert detected.numbers == numbers and detected.reads[kind].parsed.raw_transactions


def test_an_export_without_details_says_what_is_missing(tmp_path: Path) -> None:
    file = tmp_path / "activity.csv"
    file.write_text("Date,Description,Amount,Extended Details,Appears On Your Statement As,Category\n01/02/2025,X,1,,,\n")
    assert "Some columns are missing" in detect(file, "h").reason
    file.write_text(",".join(AMEX_HEADER) + "\n")
    assert detect(file, "h").reason == "This file has no transactions."
    file.write_text("Posted,Payee,Value\n01/02/2025,X,1\n")
    assert not detect(file, "h").supported


def _run(*command: str, answers: str = "") -> str:
    result = CliRunner().invoke(cli, list(command), input=answers)
    assert result.exit_code == 0, result.output
    return result.output


def _accounts(paths: Paths) -> dict[str, tuple[str, ...]]:
    with closing(get_connection(paths.db)) as conn:
        return {account.slug: account.numbers for account in list_accounts(conn)}


def test_intake_asks_which_account_an_unknown_card_is(paths: Paths) -> None:
    chase_card(paths.statements, "1234", JANUARY, [SHOP])
    _run("e2e")
    chase_card(paths.statements, "7777", month(2025, 2), [(date(2025, 2, 5), "SHOP", 9)])
    unattended = CliRunner().invoke(cli, ["e2e"])
    assert unattended.exit_code == 1 and "It isn't clear which account" in unattended.output
    assert _accounts(paths) == {"chase/credit": ("1234",)}

    assert "A new account" in _run("intake", "--dry-run", answers="2\n")
    assert _accounts(paths) == {"chase/credit": ("1234",)}
    _run("intake", answers="2\n")
    _run("run")
    assert _accounts(paths) == {"chase/credit": ("1234",), "chase/credit-7777": ("7777",)}
    chase_card(paths.statements, "7777", month(2025, 3), [(date(2025, 3, 5), "SHOP", 9)])
    _run("e2e")  # nothing left to ask
    assert len(list((paths.raw / "chase" / "credit-7777").rglob("*.pdf"))) == 2


def test_a_bad_file_does_not_hold_up_the_others(paths: Paths) -> None:
    chase_card(paths.statements, "1234", JANUARY, [SHOP], off_by=3)
    chase_checking(paths.statements, "5555", JANUARY, [(date(2025, 1, 3), "PAYROLL", 100)])
    write_pdf(paths.statements / "letter.pdf", "Dear customer")
    result = CliRunner().invoke(cli, ["e2e"])
    assert result.exit_code == 1 and "off by $3.00" in result.output
    assert "Exported 1 transactions" in result.output and "2 statement(s) could not be imported" in result.output
    assert "letter.pdf — LedgerLift can't read this bank yet." in result.output


def test_a_statement_for_the_same_days_is_skipped(paths: Paths) -> None:
    chase_card(paths.statements, "1234", JANUARY, [SHOP])
    _run("e2e")
    chase_card(paths.statements, "1234", JANUARY, [SHOP], beginning=50, name="again.pdf")
    for command in (["e2e"], ["intake", "--no-interactive"]):
        result = CliRunner().invoke(cli, command)
        assert result.exit_code == 1 and "again.pdf" in result.output
        assert "already have a statement covering these dates" in result.output
    assert "Exported 1 transactions" in _run("run")
    assert "again.pdf -> raw/" in _run("intake", answers="y\n")


def _transactions(paths: Paths) -> int:
    with closing(get_connection(paths.db)) as conn:
        return conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]


@pytest.mark.parametrize("together", [True, False])
def test_two_cards_in_one_account_can_cover_the_same_days(paths: Paths, together: bool) -> None:
    init_db(paths=paths)
    with closing(get_connection(paths.db)) as conn, conn:
        create_account(conn, 1, "chase_credit", None, ("1111", "2222"))
    chase_card(paths.statements, "1111", JANUARY, [SHOP])
    if not together:
        _run("e2e")
    chase_card(paths.statements, "2222", JANUARY, [SHOP])
    _run("e2e")
    assert _transactions(paths) == 2


@pytest.mark.parametrize("commands", [["e2e"], ["intake", "e2e"]])
def test_two_downloads_of_one_statement_are_not_both_added(paths: Paths, commands: list[str]) -> None:
    """Even when the first one was copied but not read into the ledger yet."""
    chase_card(paths.statements, "1111", JANUARY, [SHOP], name="first.pdf")
    if len(commands) > 1:
        _run(commands[0])
    chase_card(paths.statements, "1111", JANUARY, [SHOP], beginning=7, name="second.pdf")
    result = CliRunner().invoke(cli, commands[-1:])
    assert result.exit_code == 1 and "Not added: second.pdf" in result.output
    assert _transactions(paths) == 1


def test_stopping_intake_halfway_keeps_what_was_decided(paths: Paths) -> None:
    chase_card(paths.statements, "1111", JANUARY, [SHOP])
    _run("e2e")
    chase_card(paths.statements, "2222", JANUARY, [SHOP], name="a.pdf")
    chase_card(paths.statements, "3333", JANUARY, [SHOP], name="b.pdf")
    stopped = CliRunner().invoke(cli, ["intake"], input="2\n")  # no answer for the second file
    assert stopped.exit_code == 1 and "Which account is b.pdf" in stopped.output
    assert _accounts(paths) == {"chase/credit": ("1111",), "chase/credit-2222": ("2222",)}
    _run("run")
    assert _transactions(paths) == 2


def test_a_removed_statement_does_not_come_back_from_the_drop_folder(paths: Paths) -> None:
    file = chase_card(paths.statements, "1111", JANUARY, [SHOP])
    _run("e2e")
    with closing(get_connection(paths.db)) as conn:
        remove(conn, paths, hash_file(file))
    _run("e2e")
    assert _transactions(paths) == 0
    assert "You removed" in _run("intake", answers="y\n")  # unless the user says so
    _run("e2e")
    assert _transactions(paths) == 1


def test_a_number_that_is_new_for_the_account_is_printed(paths: Paths) -> None:
    init_db(paths=paths)
    with closing(get_connection(paths.db)) as conn, conn:
        create_account(conn, 1, "sofi_bank", "Joint")
    write_pdf(paths.statements / "a.pdf", SAMPLE_SOFI_PAGE1 + "\n" + SAMPLE_SOFI_SAVINGS_PAGE)
    assert "a.pdf: its account number ends in 4567 and 8901, new for Joint" in _run("e2e")


def test_two_files_with_one_name_are_both_kept(paths: Paths, tmp_path: Path) -> None:
    amex(paths.statements, "activity.csv", [(date(2025, 1, 3), "A", 1, "1")])
    _run("e2e")
    amex(paths.statements, "activity.csv", [(date(2025, 1, 9), "B", 2, "2")])
    assert "Exported 2 transactions" in _run("e2e")
    assert {path.name for path in paths.raw.rglob("*.csv")} == {"activity.csv", "activity (2).csv"}


def test_numbers_follow_the_account_a_file_was_moved_to(tmp_db) -> None:
    _, conn = tmp_db
    first = create_account(conn, 1, "chase_credit", None, ("1234", "7777"))
    second = create_account(conn, 1, "chase_credit", None)
    move_numbers(conn, first.id, second.id, ["7777"])
    learn_numbers(conn, first.id, ["7777", "5678"])  # an older file of that card is read again
    assert {a.short_name: a.numbers for a in list_accounts(conn)} == {
        "credit": ("1234", "5678"), "credit-2": ("7777",),
    }


def test_savings_in_a_sofi_statement_move_with_it(paths: Paths, tmp_path: Path) -> None:
    init_db(paths=paths)
    file = write_pdf(
        paths.raw / "sofi" / "bank" / "2025" / "a.pdf", SAMPLE_SOFI_PAGE1 + "\n" + SAMPLE_SOFI_SAVINGS_PAGE
    )

    def saved(conn) -> dict[str, set[str]]:
        result: dict[str, set[str]] = {}
        for name, transaction_id in conn.execute("SELECT short_name, transaction_id FROM transactions JOIN accounts ON id = account_id"):
            result.setdefault(name, set()).add(transaction_id)
        return result

    with closing(get_connection(paths.db)) as conn:
        assert parse_file(conn, paths, file, "sofi", "bank")
        before = saved(conn)
        assert set(before) == {"bank", "savings"}
        with transaction(conn):
            target = create_account(conn, 1, "sofi_bank", "Joint")
            move_statement(conn, hash_file(file), target)
        expected = {"bank-2": before["bank"], "bank-2-savings": before["savings"]}
        assert saved(conn) == expected
        assert parse_file(conn, paths, file, "sofi", "bank", force=True)
        assert saved(conn) == expected
        assert {"sofi/bank-2", "sofi/bank-2-savings"} <= {account.slug for account in list_accounts(conn)}
