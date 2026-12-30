"""Exports that cover the same days count each purchase once."""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

import pytest

from ledgerlift import pipeline
from ledgerlift.cli import cli
from ledgerlift.store import get_connection
from tests import v3_ledger
from tests.conftest import App
from tests.statement_files import amex, chase_card, month


def day(number: int, of: int = 1) -> date:
    return date(2025, of, number)


# January, and February with the last days of January. They share one purchase of $200.
EARLIER = [(day(3), "GROCER", 50, "1"), (day(28), "FURNITURE", 200, "2")]
LATER = [(day(28), "FURNITURE", 200, "2"), (day(9, 2), "BOOKS", 25, "3")]


def _import(app: App, *files: Path) -> dict[str, dict]:
    app.add(*files)
    return app.start()


def _amounts(app: App) -> list[float]:
    return sorted(-row[3] for row in app.ledger())


def _file(app: App, name: str) -> dict:
    return next(row for row in app.statements() if row["relative_path"].endswith(name))


def _remove(app: App, name: str) -> None:
    assert app.client.delete(f"/api/statements/{_file(app, name)['file_hash']}").status_code == 200
    app.wait()


def _reprocess(app: App, name: str) -> str | None:
    problem = app.client.post(f"/api/statements/{_file(app, name)['file_hash']}/reprocess").json()["problem"]
    app.wait()
    return problem


def _move(app: App, file: str, **account) -> None:
    response = app.client.patch(
        f"/api/statements/{_file(app, file)['file_hash']}", content=json.dumps({"account": account})
    )
    assert response.json() == {"questions": [], "covered": False}
    app.wait()


def _override(app: App, transaction_id: str, category: str = "Gifts") -> None:
    body = {"id": f"o-{transaction_id}", "transaction_id": transaction_id, "category": category}
    assert app.client.post("/api/rules/category-overrides", content=json.dumps(body)).status_code == 200
    app.wait()


def _category_of(app: App, transaction_id: str) -> str:
    rows = app.client.get("/api/transactions?pageSize=100").json()["data"]
    return next(row["category_normalized"] for row in rows if row["transaction_id"] == transaction_id)


@pytest.mark.parametrize("order", ["earlier first", "later first", "one batch"])
def test_a_purchase_in_two_exports_counts_once(app: App, tmp_path: Path, order: str) -> None:
    earlier, later = amex(tmp_path, "a.csv", EARLIER), amex(tmp_path, "b.csv", LATER)
    batches = {"earlier first": [[earlier], [later]], "later first": [[later], [earlier]], "one batch": [[later, earlier]]}
    for batch in batches[order]:
        app.add(*batch)
        previews = {name: item["counts"] for name, item in app.items().items() if item["state"] == "ready"}
        items = app.start()
        assert {name: items[name]["counts"] for name in previews} == previews

    assert _amounts(app) == [25, 50, 200]
    get = app.client.get
    assert get("/api/overview").json()["metrics"]["totalExpenses"] == 275
    furniture = "startDate=2025-01-28&endDate=2025-01-28"
    assert get(f"/api/overview?{furniture}").json()["metrics"]["totalExpenses"] == 200
    assert get("/api/monthly?month=2025-01").json()["metrics"]["totalExpenses"] == 250
    assert get("/api/monthly?month=2025-02").json()["metrics"]["totalExpenses"] == 25
    assert sum(row["amount"] for row in get("/api/categories").json()) == 275
    assert sum(row["amount"] for row in get("/api/merchants").json()["data"]) == 275
    assert [row["total_expenses"] for row in get("/api/accounts").json()] == [275]
    # Both files still have all their rows.
    assert {row["transaction_count"] for row in app.statements()} == {2}


@pytest.mark.parametrize("references", [(None, None, None), ("7", "8", "9")])
def test_identical_purchases_are_counted_not_merged(app: App, tmp_path: Path, references) -> None:
    coffee = [(day(20), "COFFEE BAR", 4, reference) for reference in references]
    _import(app, amex(tmp_path, "a.csv", coffee[:2]))
    assert _amounts(app) == [4, 4]
    items = _import(app, amex(tmp_path, "b.csv", coffee))
    assert items["b.csv"]["counts"] == {"total": 3, "new": 1, "already": 2, "missing": 0}
    assert _amounts(app) == [4, 4, 4]


@pytest.mark.parametrize("changed", [
    (day(28), "FURNITURE STORE 0042 NY", 200, "2"), (day(30), "FURNITURE", 200, "2"),
])
def test_the_same_reference_matches_a_changed_row(app: App, tmp_path: Path, changed) -> None:
    _import(app, amex(tmp_path, "a.csv", EARLIER))
    before = app.ledger()
    items = _import(app, amex(tmp_path, "b.csv", [changed, *LATER[1:]]))
    assert items["b.csv"]["counts"]["already"] == 1
    [row] = [row for row in app.ledger() if row[3] == -200]
    # The later file's version is shown under the ID the purchase already had.
    assert row[4] in {old[4] for old in before} and row[1:3] == (changed[0].isoformat(), changed[1])


QUESTIONS = {
    "different references": ((day(20), "COFFEE", 4, "1"), (day(20), "COFFEE", 4, "2")),
    "an added tip": ((day(20), "DINER", 40, "1"), (day(20), "DINER", 48, "1")),
    "another description": ((day(20), "PENDING DINER", 40, None), (day(20), "DINER 0042 NY", 40, None)),
    "another date": ((day(20), "DINER", 40, None), (day(22), "DINER", 40, None)),
}


@pytest.mark.parametrize("answer", ["same", "different"])
@pytest.mark.parametrize("case", QUESTIONS)
def test_uncertain_rows_ask_and_the_answer_is_kept(app: App, tmp_path: Path, case: str, answer: str) -> None:
    around = [(day(15), "GROCER", 50, "a"), (day(25), "SHELL", 30, "b")]
    old, new = QUESTIONS[case]
    _import(app, amex(tmp_path, "a.csv", [old, *around]))
    before = {row[-1] for row in app.ledger()}
    item = app.add(amex(tmp_path, "b.csv", [new, *around, (day(26), "BOOKS", 9, "c")]))["b.csv"]
    assert item["state"] == "needs_answer"
    [question] = item["questions"]
    [pair] = question["pairs"]
    assert (pair["ledger"]["amount"], pair["file"]["amount"]) == (-old[2], -new[2])
    assert app.start()["b.csv"]["state"] == "needs_answer"  # nothing is imported without an answer

    items = app.change(item, answers={question["id"]: answer})
    assert items["b.csv"]["counts"]["already"] == (3 if answer == "same" else 2)
    app.start()
    expected = [9, 30, 50, new[2]] + ([old[2]] if answer == "different" else [])
    after = app.ledger()
    assert _amounts(app) == sorted(expected) and before < {row[-1] for row in after}
    for name in ("a.csv", "b.csv", "a.csv"):
        assert _reprocess(app, name) is None
    assert app.ledger() == after


def test_answers_are_per_purchase(app: App, tmp_path: Path) -> None:
    around = [(day(1), "START", 1, "a"), (day(30), "END", 2, "b")]
    _import(app, amex(tmp_path, "a.csv", [*around, (day(10), "ONE X", 10, None), (day(20), "TWO X", 20, None)]))
    new = [*around, (day(10), "FIRST", 10, None), (day(20), "SECOND", 20, None)]
    item = app.add(amex(tmp_path, "b.csv", new))["b.csv"]
    first, second = sorted(item["questions"], key=lambda question: -question["pairs"][0]["file"]["amount"])
    item = app.change(item, answers={first["id"]: "same"})["b.csv"]
    assert [question["id"] for question in item["questions"]] == [second["id"]]
    app.change(item, answers={second["id"]: "different"})
    app.start()
    assert _amounts(app) == [1, 2, 10, 20, 20]


def test_reprocessing_either_file_changes_nothing(app: App, tmp_path: Path) -> None:
    _import(app, amex(tmp_path, "a.csv", EARLIER), amex(tmp_path, "b.csv", LATER))
    before = app.ledger()
    for name in ("a.csv", "b.csv", "b.csv", "a.csv"):
        assert _reprocess(app, name) is None
        assert app.ledger() == before
    assert app.client.post("/api/reprocess").status_code == 202
    app.wait()
    assert app.ledger() == before and len(app.statements()) == 2


def test_removing_files_keeps_what_another_one_has(app: App, tmp_path: Path) -> None:
    earlier, later = amex(tmp_path, "a.csv", EARLIER), amex(tmp_path, "b.csv", LATER)
    _import(app, earlier)
    _import(app, later)
    before = {row[-1]: row for row in app.ledger()}
    shared = next(key for key, row in before.items() if row[3] == -200)
    _override(app, shared)
    url = f"/api/statements/{_file(app, 'a.csv')['file_hash']}/removal"
    assert app.client.get(url).json() == {"deleted": 1, "kept": 1, "overrides": 0}

    _remove(app, "a.csv")
    after = {row[-1]: row for row in app.ledger()}
    assert after == {key: row for key, row in before.items() if row[3] != -50}
    assert _category_of(app, shared) == "Gifts"

    _import(app, earlier)
    assert _amounts(app) == [25, 50, 200] and _category_of(app, shared) == "Gifts"
    _remove(app, "b.csv")
    assert _amounts(app) == [50, 200] and _category_of(app, shared) == "Gifts"
    _remove(app, "a.csv")
    assert app.ledger() == [] and app.statements() == []


@pytest.mark.parametrize("name", ["a.csv", "b.csv"])
def test_moving_one_of_two_files_leaves_both_accounts_correct(app: App, tmp_path: Path, name: str) -> None:
    _import(app, amex(tmp_path, "a.csv", EARLIER))
    _import(app, amex(tmp_path, "b.csv", LATER))
    before = {row[3]: row[-1] for row in app.ledger()}
    _override(app, before[-200])
    response = app.client.patch(
        f"/api/statements/{_file(app, name)['file_hash']}",
        content=json.dumps({"account": {"statement_type": "amex_credit", "name": "Second card"}}),
    )
    assert response.json() == {"questions": [], "covered": False}
    app.wait()
    stayed, moved = ([-200, -25], [-200, -50]) if name == "a.csv" else ([-200, -50], [-200, -25])
    ledger = app.ledger()
    assert [row[3] for row in sorted(ledger, key=lambda r: r[3]) if row[0] == "credit"] == stayed
    assert [row[3] for row in sorted(ledger, key=lambda r: r[3]) if row[0] != "credit"] == moved
    ids = {(row[0] == "credit", row[3]): row[-1] for row in ledger}
    assert ids[True, -200] == before[-200] != ids[False, -200]
    assert ids[False, moved[1]] == before[moved[1]]
    for file in ("a.csv", "b.csv"):
        assert _reprocess(app, file) is None
    assert app.ledger() == ledger

    # Moved back, the shared purchase is one again and its override survives.
    response = app.client.patch(
        f"/api/statements/{_file(app, name)['file_hash']}",
        content=json.dumps({"account": {"institution": "amex", "account": "credit"}}),
    )
    assert response.json() == {"questions": [], "covered": False}
    app.wait()
    assert {row[3]: row[-1] for row in app.ledger()} == before and len(app.ledger()) == 3
    assert _category_of(app, before[-200]) == "Gifts"


def test_statements_that_share_a_boundary_day_are_never_merged(app: App, tmp_path: Path) -> None:
    """Two equal purchases on the day where periods meet can both be real."""
    coffee = (day(31), "COFFEE BAR", 4)
    first = chase_card(tmp_path, "1234", (day(1), day(31)), [coffee])
    second = chase_card(tmp_path, "1234", (day(31), day(28, 2)), [coffee])
    items = app.add(first, second)
    assert {item["state"] for item in items.values()} == {"ready"}
    app.start()
    assert _amounts(app) == [4, 4]
    assert all(row["balance_check"]["matches"] for row in app.statements())

    # More than that one day in common is probably a second download.
    third = chase_card(tmp_path, "1234", (day(30), day(27, 2)), [coffee], beginning=7)
    item = app.add(third)[third.name]
    assert item["state"] == "overlap"
    assert app.change(item, import_anyway=True)[third.name]["counts"]["new"] == 1
    app.start()
    assert _amounts(app) == [4, 4, 4]


def test_rows_missing_from_a_newer_export_are_kept_and_counted(app: App, tmp_path: Path) -> None:
    _import(app, amex(tmp_path, "a.csv", [*EARLIER, (day(29), "CANCELLED", 7, "9")]))
    item = app.add(amex(tmp_path, "b.csv", [*LATER, (day(30), "SHOE SHOP", 60, "4")]))["b.csv"]
    assert item["counts"] == {"total": 3, "new": 2, "already": 1, "missing": 1}
    app.start()
    assert _amounts(app) == [7, 25, 50, 60, 200]


def test_a_changed_ledger_sends_a_file_back_for_another_look(app: App, tmp_path: Path) -> None:
    """The preview is a promise. Importing never does something else."""
    app.add(amex(tmp_path, "b.csv", LATER))
    assert app.items()["b.csv"]["counts"]["new"] == 2
    copied = amex(app.paths.raw / "amex" / "credit" / "2025", "a.csv", EARLIER)
    with closing(get_connection(app.paths.db)) as conn:
        assert pipeline.parse_file(conn, app.paths, copied, "amex", "credit")
    item = app.start()["b.csv"]
    assert item["state"] == "ready" and item["counts"] == {"total": 2, "new": 1, "already": 1, "missing": 0}
    assert item["changed"]
    assert _amounts(app) == [50, 200]
    app.start()
    assert _amounts(app) == [25, 50, 200]


def test_reprocessing_that_needs_an_answer_keeps_the_earlier_version(app: App, tmp_path: Path) -> None:
    _import(app, amex(tmp_path, "a.csv", [(day(20), "COFFEE", 4, "1"), (day(28), "END", 1, "e")]))
    _import(app, amex(tmp_path, "b.csv", [(day(20), "COFFEE", 4, "1"), (day(29), "LATE", 2, "l")]))
    with closing(get_connection(app.paths.db)) as conn, conn:
        # As if an earlier version of the parser had read this row differently.
        conn.execute(
            "UPDATE raw_transactions SET description = 'COFEE', reference_number = NULL WHERE description = 'COFFEE' "
            "AND statement_id = ?", (_file(app, "a.csv")["statement_id"],),
        )
        conn.execute("UPDATE raw_transactions SET reference_number = '77' WHERE description = 'COFFEE'")
        conn.execute("UPDATE transactions SET reference_number = '77' WHERE description_normalized = 'COFFEE'")
    before = app.ledger()
    assert "needs an answer" in _reprocess(app, "a.csv")
    assert app.ledger() == before
    item = app.items()["a.csv"]
    [question] = item["questions"]
    app.change(item, answers={question["id"]: "same"})
    app.start()
    assert app.ledger() == before
    assert _reprocess(app, "a.csv") is None and app.ledger() == before


def test_the_command_line_reports_a_file_that_needs_an_answer(paths, tmp_path: Path) -> None:
    from click.testing import CliRunner

    amex(paths.statements, "a.csv", [(day(20), "PENDING DINER", 40, None), (day(21), "SHOP", 5, "1")])
    run = CliRunner().invoke(cli, ["e2e"])
    assert run.exit_code == 0, run.output
    amex(paths.statements, "b.csv", [(day(20), "DINER 0042 NY", 40, None), (day(21), "SHOP", 5, "1")])
    amex(paths.statements, "c.csv", [(day(21), "SHOP", 5, "1"), (day(5, 3), "BOOKS", 9, "2")])
    run = CliRunner().invoke(cli, ["e2e"])
    assert run.exit_code == 1
    assert "might already be in your ledger" in run.output and "Exported 3 transactions" in run.output


# --- Every combination ----------------------------------------------------------


@pytest.mark.parametrize("seed", range(12))
def test_any_order_of_overlapping_exports_gives_the_true_purchases(app: App, tmp_path: Path, seed: int) -> None:
    """Exports of the same history, added, read again and removed in any order."""
    import random

    rng = random.Random(seed)
    with_references = seed % 2 == 0
    history = [
        (day(1 + rng.randrange(28), 1 + rng.randrange(3)), rng.choice(["COFFEE", "GROCER", "SHELL"]), rng.choice([4, 9, 30]),
         str(1000 + n) if with_references else None)
        for n in range(40)
    ]
    history.sort(key=lambda row: row[0])
    spans = [(month(2025, 1)[0], day(14, 2)), (day(25), day(10, 3)), (day(3, 2), month(2025, 3)[1])]
    files = [
        amex(tmp_path, f"{n}.csv", [row for row in history if start <= row[0] <= end])
        for n, (start, end) in enumerate(spans)
    ]

    def true(kept) -> Counter:
        return Counter(
            (row[0].isoformat(), row[1], -float(row[2])) for row in history
            if any(spans[n][0] <= row[0] <= spans[n][1] for n in kept)
        )

    def saved() -> Counter:
        return Counter(row[1:4] for row in app.ledger())

    order = rng.sample(range(3), 3)
    for position, n in enumerate(order):
        _import(app, files[n])
        assert saved() == true(order[: position + 1])
    ids = app.ledger()
    for n in rng.sample(range(3), 3):
        assert _reprocess(app, f"{n}.csv") is None
        assert app.ledger() == ids
    for position, n in enumerate(rng.sample(range(3), 3), 1):
        _remove(app, f"{n}.csv")
        left = {int(Path(row["relative_path"]).stem) for row in app.statements()}
        assert len(left) == 3 - position and saved() == true(left)
        assert {row[-1] for row in app.ledger()} <= {row[-1] for row in ids}


# --- Ledgers from before files were compared ------------------------------------


@pytest.fixture
def doubled(paths, tmp_path: Path) -> list[Path]:
    """A version 3 ledger that counts January 28 twice."""
    v3_ledger.create(paths.db)
    files = [amex(tmp_path, "a.csv", EARLIER), amex(tmp_path, "b.csv", LATER)]
    for file in files:
        v3_ledger.add_file(paths, file, "amex_credit")
    return files


def _shared_ids(paths) -> list[str]:
    """The IDs of the purchase that is there twice, the one imported first in front."""
    with closing(sqlite3.connect(paths.db)) as conn:
        return [r[0] for r in conn.execute("SELECT transaction_id FROM transactions WHERE amount = -200 ORDER BY rowid")]


def _override_v3(paths, transaction_id: str, category: str) -> None:
    with closing(sqlite3.connect(paths.db)) as conn, conn:
        conn.execute("INSERT INTO category_overrides (id, transaction_id, category) VALUES (?, ?, ?)",
                     (category, transaction_id, category))


@pytest.mark.parametrize("overridden", [None, 0, 1])
def test_the_overlap_check_fixes_a_doubled_ledger(paths, doubled, start_app, overridden: int | None) -> None:
    ids = _shared_ids(paths)
    if overridden is not None:
        _override_v3(paths, ids[overridden], "Gifts")
    with start_app() as client:
        app = App(paths, client)
        app.wait()
        assert _amounts(app) == [25, 50, 200, 200]  # upgrading alone changes no totals
        [found] = client.get("/api/statements/overlaps").json()["accounts"]
        assert (found["institution"], found["account"], found["questions"]) == ("amex", "credit", [])
        assert [row["description"] for row in found["repeated"]] == ["FURNITURE"]
        assert _amounts(app) == [25, 50, 200, 200]  # and neither does looking

        assert client.post("/api/statements/overlaps", content="{}").status_code == 200
        app.wait()
        assert _amounts(app) == [25, 50, 200]
        assert [row[-1] for row in app.ledger() if row[3] == -200] == [ids[overridden or 0]]
        if overridden is not None:
            assert _category_of(app, ids[overridden]) == "Gifts"
        assert client.get("/api/statements/overlaps").json() == {"accounts": []}
        fixed = app.ledger()
        for name in ("a.csv", "b.csv"):
            assert _reprocess(app, name) is None and app.ledger() == fixed


@pytest.mark.parametrize("answer", ["first", "second"])
def test_the_overlap_check_asks_which_override_to_keep(paths, doubled, start_app, answer: str) -> None:
    ids = _shared_ids(paths)
    _override_v3(paths, ids[0], "Gifts")
    _override_v3(paths, ids[1], "Home")
    with start_app() as client:
        app = App(paths, client)
        app.wait()
        [found] = client.get("/api/statements/overlaps").json()["accounts"]
        [question] = found["questions"]
        assert question["kind"] == "override"
        assert [(p["ledger"]["override"], p["file"]["override"]) for p in question["pairs"]] == [("Gifts", "Home")]
        client.post("/api/statements/overlaps", content=json.dumps({"answers": {question["id"]: answer}}))
        app.wait()
        kept = ids[answer == "second"]
        assert [row[-1] for row in app.ledger() if row[3] == -200] == [kept]
        assert _category_of(app, kept) == ("Gifts" if answer == "first" else "Home")
        with closing(get_connection(paths.db)) as conn:
            assert conn.execute("SELECT COUNT(*) FROM category_overrides").fetchone()[0] == 2


def test_files_added_after_the_upgrade_are_not_checked_again(paths, doubled, start_app, tmp_path: Path) -> None:
    """Their questions were answered when they were added."""
    with start_app() as client:
        app = App(paths, client)
        app.wait()
        file = amex(tmp_path, "c.csv", [(day(9, 2), "BOOK SHOP", 25, None), (day(10, 2), "SHOES", 80, "8")])
        item = app.add(file)["c.csv"]
        [question] = item["questions"]
        app.change(item, answers={question["id"]: "different"})
        app.start()
        [found] = client.get("/api/statements/overlaps").json()["accounts"]
        assert found["files"] == 3 and not found["questions"]
        client.post("/api/statements/overlaps", content="{}")
        assert _amounts(app) == [25, 25, 50, 80, 200]


# January 28 is in all three. This one is added after the upgrade.
LATEST = [(day(28), "FURNITURE", 200, "2"), (day(9, 2), "BOOKS", 25, "3"), (day(20, 2), "SHOES", 80, "4")]


def _overlaps(app: App, answers: dict | None = None) -> list[dict]:
    """What the overlap check finds. With answers, even empty ones, it also merges."""
    url = "/api/statements/overlaps"
    response = app.client.get(url) if answers is None else app.client.post(url, content=json.dumps({"answers": answers}))
    assert response.status_code == 200, response.text
    app.wait()
    return response.json()["accounts"]


@pytest.mark.parametrize("change", [None, "remove a.csv", "remove b.csv", "move a.csv", "move b.csv"])
def test_a_later_file_takes_part_in_the_overlap_check(paths, doubled, start_app, tmp_path: Path, change: str | None) -> None:
    """It can own a repeated purchase, or be the only file left that has it."""
    with start_app() as client:
        app = App(paths, client)
        app.wait()
        app.add(amex(tmp_path, "c.csv", LATEST))
        app.start()
        action, _, name = (change or "").partition(" ")
        if action == "remove":
            _remove(app, name)
        elif action == "move":
            _move(app, name, statement_type="amex_credit", name="Second card")
        _overlaps(app)
        assert all(not account["questions"] for account in _overlaps(app, {}))
        expected = [25, 80, 200] + ([50] if change not in ("remove a.csv", "move a.csv") else [])
        assert sorted(-row[3] for row in app.ledger() if row[0] == "credit") == sorted(expected)
        assert _overlaps(app) == []


def test_different_purchases_are_not_asked_about_again(paths, doubled, start_app, tmp_path: Path) -> None:
    """Whether that was said when a file was added or in the check itself."""
    with start_app() as client:
        app = App(paths, client)
        app.wait()
        item = app.add(amex(tmp_path, "c.csv", [(day(9, 2), "BOOK SHOP", 25, None), (day(20, 2), "SHOES", 80, "8")]))["c.csv"]
        app.change(item, answers={question["id"]: "different" for question in item["questions"]})
        app.start()
        _remove(app, "a.csv")
        assert _overlaps(app) == []
        assert _amounts(app) == [25, 25, 80, 200]


def test_an_answer_holds_for_a_purchase_merged_in_the_same_check(paths, start_app, tmp_path: Path) -> None:
    """"Different" was said about b's diner. The check merges that into a's, which is then not c's either."""
    diner = (day(20), "DINER", 40, None)
    v3_ledger.create(paths.db)
    v3_ledger.add_file(paths, amex(tmp_path, "a.csv", [(day(1), "ONE", 1, None), diner]), "amex_credit")
    v3_ledger.add_file(paths, amex(tmp_path, "b.csv", [(day(10), "TWO", 2, None), diner, (day(28), "THREE", 3, None)]), "amex_credit")
    with start_app() as client:
        app = App(paths, client)
        app.wait()
        # a.csv ends before this day, so the question is only about b's.
        item = app.add(amex(tmp_path, "c.csv", [(day(15), "FOUR", 4, None), (day(22), "DINER", 40, None), (day(30), "FIVE", 5, None)]))["c.csv"]
        [question] = item["questions"]
        assert len(question["pairs"]) == 1
        app.change(item, answers={question["id"]: "different"})
        app.start()
        [found] = _overlaps(app, {})
        assert found["questions"] == [] and len(found["repeated"]) == 1
        assert _amounts(app) == [1, 2, 3, 4, 5, 40, 40] and _overlaps(app) == []


@pytest.mark.parametrize("with_both", [True, False])
def test_an_answer_given_in_the_check_is_remembered(paths, start_app, tmp_path: Path, with_both: bool) -> None:
    """For the files after it, and in the next check. Another file can have both purchases."""
    v3_ledger.create(paths.db)
    one, other = (day(20), "PENDING DINER", 40, None), (day(20), "DINER 0042", 40, None)
    for number, rows in enumerate([[one], [other], *([[one, other]] if with_both else [])]):
        v3_ledger.add_file(paths, amex(tmp_path, f"{number}.csv", [(day(1 + number), "START", 1 + number, None), *rows, (day(28), "END", 9, None)]), "amex_credit")
    v3_ledger.add_file(paths, amex(tmp_path, "later.csv", [(day(1, 5), "LATER", 7, None)]), "amex_credit")
    _unlink(paths, "LATER", "later.csv")  # so that the check isn't finished after this
    with start_app() as client:
        app = App(paths, client)
        app.wait()
        [found] = _overlaps(app, {})
        [question] = found["questions"]
        assert [account["questions"] for account in _overlaps(app, {question["id"]: "different"})] == [[]]
        assert _amounts(app) == [1, 2, *([3] if with_both else []), 7, 9, 40, 40]
        [left] = _overlaps(app)
        assert left["unlinked"] and not left["questions"] and not left["repeated"]


def test_nothing_is_merged_while_a_question_is_open(paths, start_app, tmp_path: Path) -> None:
    v3_ledger.create(paths.db)
    rows = [*EARLIER, (day(20), "PENDING DINER", 40, None)], [*EARLIER, (day(20), "DINER 0042", 40, None), (day(30), "END", 1, "9")]
    for name, content in zip(("a.csv", "b.csv"), rows):
        v3_ledger.add_file(paths, amex(tmp_path, name, content), "amex_credit")
    with start_app() as client:
        app = App(paths, client)
        app.wait()
        before = app.ledger()
        [found] = _overlaps(app, {})
        [question] = found["questions"]
        assert app.ledger() == before
        assert [a["questions"] for a in _overlaps(app, {question["id"]: "different"})] == [[]]
        assert _amounts(app) == [1, 40, 40, 50, 200] and _overlaps(app) == []


def _unlink(paths, description: str, name: str) -> None:
    """Lose a source row, so that the upgrade can't tell which row is which transaction."""
    with closing(sqlite3.connect(paths.db)) as conn, conn:
        assert conn.execute(
            "DELETE FROM raw_transactions WHERE description = ? AND statement_id IN (SELECT s.id FROM statements s "
            "JOIN source_files f ON f.file_hash = s.source_file_hash WHERE f.relative_path LIKE '%' || ?)", (description, name),
        ).rowcount == 1


@pytest.mark.parametrize("name", ["a.csv", "b.csv"])
def test_a_file_without_links_is_read_again_before_it_is_compared(paths, doubled, start_app, name: str) -> None:
    _unlink(paths, "FURNITURE", name)
    with start_app() as client:
        app = App(paths, client)
        app.wait()
        before = app.ledger()
        [found] = _overlaps(app)
        assert [file["name"] for file in found["unlinked"]] == [name] and not found["repeated"]
        _overlaps(app, {})
        assert app.ledger() == before
        assert _reprocess(app, name) is None and app.ledger() == before
        [found] = _overlaps(app, {})
        assert len(found["repeated"]) == 1 and _amounts(app) == [25, 50, 200]
        _remove(app, "a.csv" if name == "b.csv" else "b.csv")
        assert -200 in {row[3] for row in app.ledger()}


def test_moving_to_a_file_without_links_asks_to_read_that_one_first(paths, doubled, start_app, tmp_path: Path) -> None:
    _unlink(paths, "GROCER", "a.csv")
    with start_app() as client:
        app = App(paths, client)
        app.wait()
        item = app.add(amex(tmp_path, "c.csv", LATEST))["c.csv"]
        app.change(item, account={"statement_type": "amex_credit", "name": "Second card"})
        app.start()
        _remove(app, "b.csv")
        before, file = app.ledger(), _file(app, "c.csv")
        response = app.client.patch(f"/api/statements/{file['file_hash']}", content=json.dumps(
            {"account": {"institution": "amex", "account": "credit"}}
        ))
        assert response.status_code == 409 and "Read a.csv again first" in response.json()["error"]["message"]
        assert app.ledger() == before
        assert _reprocess(app, "a.csv") is None
        _move(app, "c.csv", institution="amex", account="credit")
        assert _amounts(app) == [25, 50, 80, 200]


COFFEE = (day(20), "COFFEE", 4)


@pytest.mark.parametrize(("first", "second", "later"), [
    ([None, "15"], ["7", "15"], [None, None]),  # the owner of a purchase doesn't say its reference
    (["13", None], ["13", None], [None, None]),  # two transactions with one reference are one purchase
], ids=["hidden reference", "shared reference"])
def test_references_from_every_file_count(paths, start_app, tmp_path: Path, first, second, later) -> None:
    v3_ledger.create(paths.db)
    for name, references, end in (("a.csv", first, 27), ("b.csv", second, 26)):
        rows = [*((*COFFEE, r) for r in references), (day(end), f"END {end}", 1, None)]
        v3_ledger.add_file(paths, amex(tmp_path, name, rows), "amex_credit")
    with start_app() as client:
        app = App(paths, client)
        app.wait()
        app.add(amex(tmp_path, "c.csv", [*((*COFFEE, r) for r in later), (day(28), "END 28", 1, None)]))
        app.start()
        _overlaps(app, {})
        assert _amounts(app) == [1, 1, 1, 4, 4]


@pytest.mark.parametrize("seed", range(24))
def test_any_history_of_an_upgraded_ledger_ends_with_the_true_purchases(paths, tmp_path: Path, seed: int) -> None:
    """Files added, moved, removed and read again in any order, with the check in between.

    Some have references and some don't, and some lost their links. The answers are true.
    """
    import random

    from ledgerlift.accounts import create_account
    from ledgerlift.hashing import hash_file
    from ledgerlift.linking import NeedsAnswers
    from ledgerlift.services import NotPossible, imports, statements
    from ledgerlift.store import init_db, transaction

    rng = random.Random(seed)
    history = sorted((day(1 + rng.randrange(20)), rng.choice(["COFFEE", "GROCER"]), rng.choice([4, 9]), str(n)) for n in range(25))
    files: dict[str, tuple[Path, set[int]]] = {}
    for number in range(5):
        start = rng.randrange(1, 12)
        held = {n for n, row in enumerate(history) if start <= row[0].day <= start + 8}
        rows = [(*history[n][:3], history[n][3] if rng.random() < 0.6 else None) for n in sorted(held)]
        file = amex(tmp_path, f"{number}.csv", [*rows, (day(start + 8), f"ONLY {number}", 100 + number, None)])
        files[hash_file(file)] = file, held
    v3_ledger.create(paths.db)
    accounts = dict.fromkeys(list(files)[:3], "credit")
    for file_hash in accounts:
        v3_ledger.add_file(paths, files[file_hash][0], "amex_credit")
    if seed % 2:
        _unlink(paths, "ONLY 1", "1.csv")
    init_db(paths=paths)

    def answer(questions) -> dict[str, str]:
        def same(row, known) -> bool:
            return row.reference == known.reference if row.reference and known.reference else row.looks == known.looks

        return {q.id: "same" if all(map(same, q.rows, q.known)) else "different" for q in questions}

    with closing(get_connection(paths.db)) as conn:
        with transaction(conn):
            other = create_account(conn, "amex_credit", "Other").name

        def saved() -> Counter:
            return Counter(tuple(row) for row in conn.execute(
                "SELECT account_name, transaction_date, description_normalized, -amount FROM transactions"
            ))

        def true() -> Counter:
            result: Counter = Counter()
            for account in ("credit", other):
                held = [files[file][1] for file, name in accounts.items() if name == account]
                result.update((account, history[n][0].isoformat(), *history[n][1:3]) for n in set().union(*held))
            return result

        def purchases() -> Counter:
            return Counter({row: n for row, n in saved().items() if not row[2].startswith("ONLY")})

        def check_overlaps() -> None:
            given: dict[str, str] = {}
            while questions := [q for found in statements.merge_repeats(conn, given) for q in found.questions]:
                assert not {q.id for q in questions} & given.keys()
                given |= answer(questions)

        def move(file_hash: str, target: str) -> None:
            given: dict[str, str] = {}
            while True:
                try:
                    return statements.change_account(conn, paths, file_hash, ("amex", target), answers=given)
                except NeedsAnswers as exc:
                    given |= answer(exc.questions)
                except NotPossible as exc:
                    assert "again first" in str(exc)
                    statements.reprocess(conn, paths, next(f for f in files if files[f][0].name == "1.csv"))

        for _ in range(12):
            action = rng.choice(["add", "add", "move", "remove", "read again", "check"])
            waiting = [file for file in files if file not in accounts]
            if action == "add" and waiting:
                inbox, file_hash = imports.Inbox(paths), rng.choice(waiting)
                account = rng.choice(["credit", other])
                item = inbox.add_copy(files[file_hash][0])
                inbox.check(conn)
                inbox.change(conn, item.id, account=("amex", account))
                assert item.state == "ready" and inbox.import_ready(conn, only=item.id) == 1
                accounts[file_hash] = account
            elif action == "check":
                check_overlaps()
            elif accounts and action != "add":
                file_hash = rng.choice(sorted(accounts))
                if action == "move":
                    accounts[file_hash] = other if accounts[file_hash] == "credit" else "credit"
                    move(file_hash, accounts[file_hash])
                elif action == "remove":
                    statements.remove(conn, paths, file_hash)
                    del accounts[file_hash]
                else:
                    before = saved()
                    statements.reprocess(conn, paths, file_hash)
                    assert saved() == before
            assert not true() - purchases()  # nothing real is ever lost
        for file_hash in accounts:
            statements.reprocess(conn, paths, file_hash)
        check_overlaps()
        assert purchases() == true()


def test_exports_that_share_nothing_leave_nothing_to_check(paths, start_app, tmp_path: Path) -> None:
    v3_ledger.create(paths.db)
    for name, rows in (("a.csv", EARLIER[:1]), ("b.csv", LATER[1:])):
        v3_ledger.add_file(paths, amex(tmp_path, name, rows), "amex_credit")
    with start_app() as client:
        assert client.get("/api/statements/overlaps").json() == {"accounts": []}


# --- A normal year --------------------------------------------------------------


def _year_of_purchases(seed: int) -> list[tuple[date, str, float]]:
    """A household's card: subscriptions, commutes and coffees at fixed prices, and the rest."""
    import random

    rng = random.Random(seed)
    rows = []
    for number in range(366):
        today = date(2024, 1, 1) + timedelta(days=number)
        weekday = today.weekday()
        if today.day == 3:
            rows.append((today, "NETFLIX.COM", 15.49))
        if today.day == 14:
            rows.append((today, "SPOTIFY USA", 11.99))
        if today.day == 27:
            rows.append((today, "GYM MEMBERSHIP", 39.0))
        if weekday < 5:
            rows += [(today, "CITY TRANSIT", 2.75)] * 2
        if weekday in (0, 2, 4):
            rows.append((today, "BLUE DOOR CAFE", 4.5))
        if weekday == 5:
            rows.append((today, "GROCER", rng.randrange(4000, 18000) / 100))
        if rng.random() < 0.4:
            rows.append((today, rng.choice(["AMAZON MKTPL", "SHELL OIL", "TARGET", "NOODLE HOUSE"]), rng.randrange(500, 9000) / 100))
    return rows


@pytest.mark.parametrize("newest_first", [False, True])
@pytest.mark.parametrize("references", [True, False])
@pytest.mark.parametrize("overlap", [3, 10])
def test_a_year_of_monthly_exports_asks_nothing(
    app: App, tmp_path: Path, references: bool, overlap: int, newest_first: bool
) -> None:
    """Each export repeats the last days of the one before, and was made before its last day ended."""
    history = [(*row, str(10_000 + n) if references else None) for n, row in enumerate(_year_of_purchases(1))]
    files = []
    for number in range(1, 13):
        start, end = month(2024, number)
        rows = [row for row in history if start - timedelta(days=overlap) <= row[0] <= end]
        files.append(amex(tmp_path, f"{number:02}.csv", rows if number == 12 else rows[:-1]))
    questions = 0
    for file in reversed(files) if newest_first else files:
        item = app.add(file)[file.name]
        questions += len(item.get("questions", []))
        assert item["state"] == "ready", item.get("questions")
        app.start()
    assert questions == 0
    assert Counter(row[1:4] for row in app.ledger()) == Counter((r[0].isoformat(), r[1], -r[2]) for r in history)
