"""Rows get the right year in files that cross a new year."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from ledgerlift.accounts import Account
from ledgerlift.models import Direction, ParsedStatement, RawTransaction, StatementMetadata
from ledgerlift.normalize import normalize_rows
from ledgerlift.parsers import get_parser
from tests.conftest import App
from tests.statement_files import amex, chase_card, chase_checking

CARD = Account(1, 1, "chase", "credit")
NEW_YEAR = (date(2024, 12, 5), date(2025, 1, 4))


@pytest.mark.parametrize(("text", "period", "expected"), [
    # A stated year counts, whatever the period (Amex, Wealthfront, SoFi, Deserve).
    ("08/20/2024", ("2023-08-10", "2024-08-25"), "2024-08-20"),
    ("08/20/2023", ("2023-08-10", "2024-08-25"), "2023-08-20"),
    ("02/29/2024", ("2023-02-01", "2024-03-05"), "2024-02-29"),
    ("Aug 20, 2024", ("2023-08-10", "2024-08-25"), "2024-08-20"),
    ("12/28/24", ("2024-12-05", "2025-01-04"), "2024-12-28"),
    ("01/02/25", ("2024-12-05", "2025-01-04"), "2025-01-02"),
    ("02/29/2023", ("2023-02-01", "2024-03-05"), None),  # there is no such day
    # Without one, the period decides (Chase, Capital One).
    ("12/20", ("2024-12-05", "2025-01-04"), "2024-12-20"),
    ("01/03", ("2024-12-05", "2025-01-04"), "2025-01-03"),
    ("11/30", ("2024-12-05", "2025-01-04"), "2024-11-30"),  # made before the statement began
    ("12/31", ("2025-01-03", "2025-02-02"), "2024-12-31"),
    ("01/05", ("2024-12-05", "2025-01-04"), "2025-01-05"),  # a day after it ended
    ("01/01", ("2024-12-02", "2024-12-31"), "2025-01-01"),
    ("Dec 30 | Jan 2", ("2024-12-05", "2025-01-04"), "2024-12-30"),
    ("Jan 2 | Jan 3", ("2024-12-05", "2025-01-04"), "2025-01-02"),
    ("02/29", ("2024-02-05", "2024-03-04"), "2024-02-29"),
    ("Feb 29", ("2024-02-05", "2024-03-04"), "2024-02-29"),
])
def test_the_year_of_a_row(text: str, period: tuple[str, str], expected: str | None) -> None:
    start, end = map(date.fromisoformat, period)
    parsed = ParsedStatement(
        source_file_hash="hash", source_file_path="x.pdf", extracted_text="", parser_name="p", parser_version="1",
        metadata=StatementMetadata(statement_start_date=start, statement_end_date=end),
        raw_transactions=[RawTransaction(date_str=text, description="SHOP", amount_str="5", direction=Direction.DEBIT)],
    )
    [txn] = normalize_rows(parsed, CARD)
    assert (txn and txn.transaction_date.isoformat()) == expected


@pytest.mark.parametrize(("kind", "build"), [("chase_credit", chase_card), ("chase_checking", chase_checking)])
def test_a_statement_over_the_new_year(tmp_path: Path, kind: str, build) -> None:
    days = [date(2024, 12, 5), date(2024, 12, 31), date(2025, 1, 1), date(2025, 1, 4)]
    file = build(tmp_path, "1234", NEW_YEAR, [(day, f"SHOP {n}", 10 + n) for n, day in enumerate(days)])
    assert [txn.transaction_date for txn in normalize_rows(get_parser(kind).parse(file, "hash"), CARD)] == days


def test_an_export_of_a_year_with_a_leap_day_can_be_imported(app: App, tmp_path: Path) -> None:
    rows = [(date(2023, 2, 10), "SHOP", 5), (date(2024, 2, 29), "LEAP", 6), (date(2024, 3, 1), "END", 7)]
    app.add(amex(tmp_path, "year.csv", rows))
    assert app.start()["year.csv"]["state"] == "imported"
    assert [row[1] for row in app.ledger()] == ["2023-02-10", "2024-02-29", "2024-03-01"]
