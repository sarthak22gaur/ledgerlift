"""Rows get the right year in files that cross a new year, also in ledgers from before that worked."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest
from click.testing import CliRunner

from ledgerlift.cli import cli
from ledgerlift.models import Direction, ParsedStatement, RawTransaction, StatementMetadata
from ledgerlift.normalize import normalize_statement
from ledgerlift.parsers import get_parser
from ledgerlift.store import get_connection, init_db
from tests import v3_ledger
from tests.conftest import App
from tests.statement_files import amex, chase_card, chase_checking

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
        metadata=StatementMetadata(institution="chase", account_name="credit", statement_start_date=start, statement_end_date=end),
        raw_transactions=[RawTransaction(date_str=text, description="SHOP", amount_str="5", direction=Direction.DEBIT)],
    )
    assert [txn.transaction_date.isoformat() for txn in normalize_statement(parsed)] == ([expected] if expected else [])


@pytest.mark.parametrize(("kind", "build"), [("chase_credit", chase_card), ("chase_checking", chase_checking)])
def test_a_statement_over_the_new_year(tmp_path: Path, kind: str, build) -> None:
    days = [date(2024, 12, 5), date(2024, 12, 31), date(2025, 1, 1), date(2025, 1, 4)]
    file = build(tmp_path, "1234", NEW_YEAR, [(day, f"SHOP {n}", 10 + n) for n, day in enumerate(days)])
    assert [txn.transaction_date for txn in normalize_statement(get_parser(kind).parse(file, "hash"))] == days


def test_an_export_of_a_year_with_a_leap_day_can_be_imported(app: App, tmp_path: Path) -> None:
    rows = [(date(2023, 2, 10), "SHOP", 5), (date(2024, 2, 29), "LEAP", 6), (date(2024, 3, 1), "END", 7)]
    app.add(amex(tmp_path, "year.csv", rows))
    assert app.start()["year.csv"]["state"] == "imported"
    assert [row[1] for row in app.ledger()] == ["2023-02-10", "2024-02-29", "2024-03-01"]


# --- Ledgers with wrong years ---------------------------------------------------

# The same subscription in both years. Version 3 saved both on 2023-08-20.
GYM_2023, GYM_2024 = (date(2023, 8, 20), "GYM", 30), (date(2024, 8, 20), "GYM", 30)
YEAR = [(date(2023, 8, 10), "START", 1), GYM_2023, (date(2024, 2, 3), "BOOKS", 9), GYM_2024, (date(2024, 8, 25), "END", 2)]
RECENT = [(date(2024, 8, 18), "SHOES", 80), GYM_2024, (date(2024, 8, 25), "END", 2), (date(2024, 9, 9), "LAMP", 40)]
BOTH = sorted({*YEAR, *RECENT})


def _old(paths, folder: Path, **files) -> None:
    v3_ledger.create(paths.db)
    for name, rows in files.items():
        v3_ledger.add_file(paths, amex(folder, f"{name}.csv", rows), "amex_credit")


def _query(paths, sql: str, *values) -> list[tuple]:
    with closing(sqlite3.connect(paths.db)) as conn, conn:
        return conn.execute(sql, values).fetchall()


def _override_wrong_gym(paths, name: str = "year") -> str:
    """Give the wrong one a category of its own. It is the later of the two rows."""
    [_, (transaction_id,)] = _query(
        paths, "SELECT transaction_id FROM transactions t JOIN source_files f ON f.file_hash = source_file_hash "
        "WHERE description_raw = 'GYM' AND relative_path LIKE ? AND transaction_date = '2023-08-20' ORDER BY t.rowid", f"%/{name}.csv",
    )
    _query(paths, "INSERT INTO category_overrides (id, transaction_id, category) VALUES ('mine', ?, 'Gifts')", transaction_id)
    return transaction_id


def _purchases(paths) -> list[tuple]:
    return [
        (date.fromisoformat(day), text, -amount)
        for day, text, amount in _query(paths, "SELECT transaction_date, description_raw, amount FROM transactions ORDER BY 1, 2")
    ]


def _category(paths, day: str) -> list[str]:
    return [r[0] for r in _query(paths, "SELECT category_normalized FROM transactions WHERE description_raw = 'GYM' AND transaction_date = ?", day)]


def _file(app: App, name: str) -> dict:
    return next(row for row in app.statements() if row["relative_path"].endswith(f"/{name}.csv"))


def _read_again(app: App, name: str) -> str | None:
    problem = app.client.post(f"/api/statements/{_file(app, name)['file_hash']}/reprocess").json()["problem"]
    app.wait()
    return problem


def _check_overlaps(app: App) -> None:
    result = app.client.post("/api/statements/overlaps", content=json.dumps({"answers": {}})).json()
    assert all(not account["questions"] for account in result["accounts"])
    app.wait()


def test_only_files_with_wrong_years_are_read_again(paths, tmp_path: Path) -> None:
    """The next run does it by itself. The override goes with the row it was made for."""
    quiet = [(date(2023, 11, 3), "TEA", 3), (date(2024, 2, 3), "BOOKS", 9)]  # crosses a new year too
    _old(paths, tmp_path, year=YEAR, other=quiet)
    card = [(date(2024, 11, 30), "EARLY", 6), (date(2024, 12, 20), "SHOP", 7), (date(2025, 1, 3), "SHOP", 8)]
    v3_ledger.add_file(paths, chase_card(tmp_path, "1234", NEW_YEAR, card), "chase_credit")
    v3_ledger.add_file(paths, chase_card(tmp_path, "1234", (date(2025, 1, 5), date(2025, 2, 4)), [(date(2025, 1, 9), "SHOP", 9)]), "chase_credit")
    changed = _override_wrong_gym(paths)
    dates = "SELECT transaction_id, transaction_date FROM transactions ORDER BY 1"
    before = dict(_query(paths, dates))
    init_db(paths=paths)
    assert dict(_query(paths, dates)) == before  # upgrading changes nothing yet
    wrong = "SELECT relative_path FROM source_files JOIN statements ON file_hash = source_file_hash WHERE parser_version = '' ORDER BY 1"
    assert [Path(row[0]).name for row in _query(paths, wrong)] == ["year.csv", "20250104-statements-1234-.pdf"]

    result = CliRunner().invoke(cli, ["parse"])
    assert result.exit_code == 0 and "2 parsed, 2 skipped, 0 failed" in result.output, result.output
    after = dict(_query(paths, dates))
    assert after.keys() == before.keys()
    moved = {(before[key], after[key]) for key in after if after[key] != before[key]}
    assert moved == {("2023-08-20", "2024-08-20"), ("2023-08-25", "2024-08-25"), ("2025-11-30", "2024-11-30")}
    assert after[changed] == "2024-08-20" and _query(paths, wrong) == []
    assert CliRunner().invoke(cli, ["run"]).exit_code == 0
    assert _category(paths, "2024-08-20") == ["Gifts"] != _category(paths, "2023-08-20")
    assert "0 parsed, 4 skipped" in CliRunner().invoke(cli, ["parse"]).output


def test_the_page_names_them_until_they_are_read_again(paths, start_app, tmp_path: Path) -> None:
    _old(paths, tmp_path, year=YEAR)
    changed = _override_wrong_gym(paths)
    with start_app() as client:
        app = App(paths, client)
        app.wait()
        assert _file(app, "year")["wrong_dates"] is True
        assert _read_again(app, "year") is None
        assert _file(app, "year")["wrong_dates"] is False
        assert _purchases(paths) == YEAR and _category(paths, "2024-08-20") == ["Gifts"]
        assert [row[-1] for row in app.ledger() if row[1:3] == ("2024-08-20", "GYM")] == [changed]


@pytest.mark.parametrize("first", ["read again", "check"])
@pytest.mark.parametrize("overridden", [False, True])
def test_wrong_years_do_not_hide_an_overlap(paths, start_app, tmp_path: Path, first: str, overridden: bool) -> None:
    _old(paths, tmp_path, year=YEAR, recent=RECENT)
    if overridden:
        _override_wrong_gym(paths)
    with start_app() as client:
        app = App(paths, client)
        app.wait()
        for step in (first, "check" if first == "read again" else "read again"):
            if step == "check":
                _check_overlaps(app)
            else:
                assert _read_again(app, "year") is None
        assert _purchases(paths) == BOTH
        assert (_category(paths, "2024-08-20") == ["Gifts"]) is overridden
        assert client.get("/api/statements/overlaps").json() == {"accounts": []}


@pytest.mark.parametrize("read_first", [False, True])
@pytest.mark.parametrize("rows", [RECENT, [GYM_2023, (date(2023, 8, 22), "SOCKS", 4)]], ids=["repeats 2024", "repeats 2023"])
def test_a_new_file_is_compared_with_the_right_years(paths, start_app, tmp_path: Path, rows, read_first: bool) -> None:
    _old(paths, tmp_path, year=YEAR)
    _override_wrong_gym(paths)
    with start_app() as client:
        app = App(paths, client)
        app.wait()
        if read_first:
            assert _read_again(app, "year") is None
        app.add(amex(tmp_path, "new.csv", rows))
        assert app.start()["new.csv"]["state"] == "imported"
        if not read_first:
            assert _read_again(app, "year") is None
        app.wait()
        assert _purchases(paths) == sorted({*YEAR, *rows})
        assert _category(paths, "2024-08-20") == ["Gifts"] != _category(paths, "2023-08-20")


@pytest.mark.parametrize("lost", ["description = 'BOOKS'", "transaction_date = '08/20/2024'", "TRUE"])
def test_wrong_years_in_a_file_without_links(paths, start_app, tmp_path: Path, lost: str) -> None:
    """Nothing says which transaction a row has, so the file is read before others are added."""
    _old(paths, tmp_path, year=YEAR)
    changed = _override_wrong_gym(paths)
    _query(paths, f"DELETE FROM raw_transactions WHERE {lost}")
    with start_app() as client:
        app = App(paths, client)
        app.wait()
        item = app.add(amex(tmp_path, "new.csv", RECENT))["new.csv"]
        assert item["state"] == "unreadable" and "Read year.csv again first" in item["message"]
        assert _read_again(app, "year") is None
        assert _purchases(paths) == YEAR
        assert [row[-1] for row in app.ledger() if row[1:3] == ("2024-08-20", "GYM")] == [changed]
        app.change(item, again=True)
        app.wait()
        assert app.start()["new.csv"]["state"] == "imported"
        assert _purchases(paths) == BOTH and _category(paths, "2024-08-20") == ["Gifts"]


def test_two_overrides_for_one_purchase_ask_which_to_keep(paths, start_app, tmp_path: Path) -> None:
    _old(paths, tmp_path, year=YEAR, recent=RECENT)
    _override_wrong_gym(paths)
    _query(paths, "INSERT INTO category_overrides (id, transaction_id, category) SELECT 'other', transaction_id, 'Health' "
                  "FROM transactions WHERE description_raw = 'GYM' AND transaction_date = '2024-08-20'")
    with start_app() as client:
        app = App(paths, client)
        app.wait()
        assert _read_again(app, "year") is None  # which doesn't need the answer
        [found] = client.get("/api/statements/overlaps").json()["accounts"]
        [question] = found["questions"]
        assert question["kind"] == "override"
        client.post("/api/statements/overlaps", content=json.dumps({"answers": {question["id"]: "first"}}))
        app.wait()
        assert _purchases(paths) == BOTH and len(_category(paths, "2024-08-20")) == 1
        with closing(get_connection(paths.db)) as conn:
            assert conn.execute("SELECT COUNT(*) FROM category_overrides").fetchone()[0] == 2
