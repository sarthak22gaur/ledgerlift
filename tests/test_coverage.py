"""Which statements are missing, for each way banks date them."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest

from ledgerlift.accounts import Account, save_account
from ledgerlift.coverage import analyze_coverage
from ledgerlift.services.coverage import coverage_report
from ledgerlift.store import get_connection, init_db

CARD = ("chase", "credit")


@pytest.fixture
def conn(tmp_path: Path):
    init_db(tmp_path / "ledger.sqlite")
    return get_connection(tmp_path / "ledger.sqlite")


def add(conn, start: str, end: str, number: str | None = None, kind: str = "pdf", account=CARD) -> None:
    key = f"{account}{start}{end}{number}"
    with conn:
        conn.execute(
            "INSERT INTO source_files (file_hash, relative_path, institution, account_name) VALUES (?, ?, ?, ?)",
            (key, f"x/{key}.{kind}", *account),
        )
        conn.execute(
            "INSERT INTO statements (id, source_file_hash, institution, account_name, account_type, "
            "statement_start_date, statement_end_date, parser_name, parser_version, account_numbers) "
            "VALUES (?, ?, ?, ?, 'credit', ?, ?, 'x', '1', ?)",
            (key, key, *account, start, end, number),
        )


def cycles(conn, first_end: date, count: int, skip=(), number: str | None = None) -> None:
    """Statements that close on the same day of each month. Those in `skip` are missing."""
    def end(index: int) -> date:
        year, month = divmod(first_end.year * 12 + first_end.month - 1 + index, 12)
        return date(year, month + 1, first_end.day)

    for index in range(count):
        if index not in skip:
            add(conn, (end(index - 1) + timedelta(days=1)).isoformat(), end(index).isoformat(), number)


def dates(conn, opened: str | None = None, closed: str | None = None, numbers=()) -> None:
    with conn:
        save_account(conn, Account(*CARD, "chase_credit", None, opened, closed, tuple(numbers)))


def missing(conn, today: str) -> list[str]:
    [account] = coverage_report(conn, date.fromisoformat(today))
    assert not set(account["missing_months"]) & set(account["covered_months"])
    return account["missing_months"]


def test_a_statement_across_two_months_is_missed_in_the_month_it_would_close(conn) -> None:
    for start, end in (("2025-07-12", "2025-08-11"), ("2025-08-12", "2025-09-11"), ("2025-10-12", "2025-11-11")):
        add(conn, start, end)
    assert missing(conn, "2025-11-20") == ["2025-10"]


def test_several_gaps_in_mid_month_cycles(conn) -> None:
    cycles(conn, date(2025, 1, 11), 12, skip=(2, 6, 7, 8))
    assert missing(conn, "2025-12-31") == ["2025-03", "2025-07", "2025-08", "2025-09"]


def test_calendar_month_statements(conn) -> None:
    for month, last in ((1, 31), (3, 31), (4, 30), (7, 31)):
        add(conn, f"2025-{month:02d}-01", f"2025-{month:02d}-{last}")
    assert missing(conn, "2025-08-03") == ["2025-02", "2025-05", "2025-06"]


@pytest.mark.parametrize(("start", "today", "expected"), [
    ("2025-02-01", "2025-03-31", []),  # the last day of the month: nothing has closed since
    ("2025-02-01", "2025-04-06", []),  # closed, but the bank may still be preparing it
    ("2025-02-01", "2025-04-07", ["2025-03"]),
    ("2025-02-01", "2025-06-10", ["2025-03", "2025-04", "2025-05"]),
])
def test_the_newest_statement_is_missing_once_the_bank_should_have_it(conn, start, today, expected) -> None:
    add(conn, "2025-01-01", "2025-01-31")
    add(conn, start, "2025-02-28")
    assert missing(conn, today) == expected


@pytest.mark.parametrize(("today", "expected"), [
    ("2025-12-01", []), ("2025-12-17", []), ("2025-12-18", ["2025-12"]), ("2026-01-18", ["2025-12", "2026-01"]),
])
def test_the_newest_mid_month_statement(conn, today, expected) -> None:
    cycles(conn, date(2025, 9, 11), 3)
    assert missing(conn, today) == expected


def test_cycles_that_shift_by_some_days_are_complete(conn) -> None:
    for start, end in (
        ("2025-01-14", "2025-02-12"), ("2025-02-13", "2025-03-16"), ("2025-03-19", "2025-04-13"),
        ("2025-04-13", "2025-05-14"), ("2025-05-24", "2025-06-12"),
    ):
        add(conn, start, end)
    assert missing(conn, "2025-07-10") == []


@pytest.mark.parametrize(("opened", "closed", "expected"), [
    ("2025-01-08", None, ["2025-02", "2025-03"]),  # no statement for the first three days alone
    ("2025-03-12", None, []),
    ("2025-03-05", None, []),
    (None, "2025-05-20", []),  # nine days after the last statement
    (None, "2025-06-05", ["2025-06"]),
    (None, "2025-07-20", ["2025-06", "2025-07"]),
])
def test_opening_and_closing_dates_limit_what_is_expected(conn, opened, closed, expected) -> None:
    cycles(conn, date(2025, 4, 11), 2)
    dates(conn, opened, closed)
    if closed is None:
        assert missing(conn, "2025-05-30") == expected
    else:
        assert missing(conn, "2026-01-30") == expected


def test_an_account_opened_late_in_a_calendar_month(conn) -> None:
    add(conn, "2025-03-01", "2025-03-31")
    dates(conn, "2025-01-20")
    assert missing(conn, "2025-04-02") == ["2025-01", "2025-02"]


def test_two_cards_in_one_account_dont_hide_each_others_gaps(conn) -> None:
    cycles(conn, date(2025, 1, 11), 8, skip=(4,), number="1111")
    cycles(conn, date(2025, 1, 25), 8, skip=(2,), number="2222")
    assert missing(conn, "2025-08-31") == ["2025-03", "2025-05"]


def test_a_replaced_card_continues_the_old_one(conn) -> None:
    cycles(conn, date(2025, 1, 11), 4, number="1111")
    cycles(conn, date(2025, 5, 11), 4, skip=(1,), number="2222")
    assert missing(conn, "2025-08-31") == ["2025-06"]


def test_a_second_card_that_stopped_long_ago_isnt_asked_for(conn) -> None:
    cycles(conn, date(2025, 1, 11), 4, number="1111")
    cycles(conn, date(2025, 1, 25), 11, number="2222")
    assert missing(conn, "2025-11-30") == []


def test_exports_are_only_compared_by_month(conn) -> None:
    add(conn, "2025-01-20", "2025-02-03", kind="csv")
    add(conn, "2025-03-28", "2025-05-02", kind="csv")
    add(conn, "2025-07-09", "2025-07-11", kind="csv")
    assert missing(conn, "2025-09-02") == ["2025-06", "2025-08"]


def test_the_command_also_counts_the_present_month(conn) -> None:
    add(conn, "2025-01-01", "2025-01-31")
    [account] = analyze_coverage(conn, date(2025, 2, 3))
    assert account.missing_months == [(2025, 2)]
