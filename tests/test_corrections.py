"""The user's latest choice for one transaction wins over every earlier correction."""

from __future__ import annotations

import json
from contextlib import closing
from datetime import date
from pathlib import Path

import pytest

from ledgerlift.store import get_connection, mark_rules_changed
from tests.conftest import App
from tests.statement_files import amex

CATEGORY, MERCHANT = "category-overrides", "merchant-overrides"


@pytest.fixture
def shop(app: App, tmp_path: Path) -> App:
    rows = [(date(2025, 1, 2 + i), "ZORB SHOP", 10 + i, f"R{i}") for i in range(2)]
    app.add(amex(tmp_path, "january.csv", rows))
    app.start()
    return app


def rows(app: App) -> list[dict]:
    found = app.client.get("/api/transactions").json()["data"]
    return sorted(found, key=lambda row: row["transaction_date"])


def save(app: App, kind: str, override_id: str, **entry) -> None:
    response = app.client.post(f"/api/rules/{kind}", content=json.dumps({"id": override_id, **entry}))
    assert response.status_code == 200, response.text
    app.wait()


def existing(app: App, *entries: tuple) -> None:
    """Corrections as an earlier version saved them, oldest first."""
    with closing(get_connection(app.paths.db)) as conn, conn:
        for table, *values in entries:
            conn.execute(
                f"INSERT INTO {table} (id, pattern, transaction_id, merchant, category) VALUES (?, ?, ?, ?, ?)", values
            )
        mark_rules_changed(conn)
    save(app, CATEGORY, "unrelated", pattern="no such text", category="Pets")  # starts a refresh


def result(app: App) -> tuple:
    return rows(app)[0]["merchant_normalized"], rows(app)[0]["category_normalized"]


def ids(app: App, kind: str = "categoryOverrides") -> set[str]:
    return {entry["id"] for entry in app.client.get("/api/rules").json()[kind]} - {"unrelated"}


def test_changing_one_transaction_again_replaces_the_first_choice(shop: App) -> None:
    txn = rows(shop)[0]["transaction_id"]
    for new_id, category in (("dining-1", "Dining"), ("gifts-2", "Gifts"), (f"category-review:{txn}", "Travel")):
        save(shop, CATEGORY, new_id, transaction_id=txn, category=category)
        assert result(shop)[1] == category
        assert ids(shop) == {f"category-review:{txn}"}
    save(shop, CATEGORY, "gifts-3", transaction_id=txn, category="Gifts")
    assert result(shop)[1] == "Gifts" and rows(shop)[1]["category_normalized"] != "Gifts"


def test_one_transaction_wins_over_its_group(shop: App) -> None:
    txn = rows(shop)[0]["transaction_id"]
    save(shop, CATEGORY, "group", pattern="^(?:ZORB SHOP)$", category="Shopping")
    save(shop, MERCHANT, "group", pattern="ZORB", merchant="Zorb", category="Home")
    assert result(shop) == ("Zorb", "Home")
    save(shop, CATEGORY, "x", transaction_id=txn, category="Gifts")
    assert result(shop) == ("Zorb", "Gifts")  # the name still comes from the group
    assert rows(shop)[1]["category_normalized"] == "Home"
    assert ids(shop) == {"group", f"category-review:{txn}"} and ids(shop, "merchantOverrides") == {"group"}


def test_a_new_choice_wins_over_several_old_ones_and_keeps_them(shop: App, tmp_path: Path) -> None:
    txn = rows(shop)[0]["transaction_id"]
    existing(
        shop, ("merchant_overrides", "m", None, txn, "Zorb", "Home"), ("category_overrides", "a", None, txn, None, "Dining"),
        ("category_overrides", "b", None, txn, None, "Pets"),
    )
    assert result(shop) == ("Zorb", "Home")  # as before
    save(shop, CATEGORY, "new", transaction_id=txn, category="Gifts")
    assert result(shop) == ("Zorb", "Gifts")
    assert ids(shop) == {"a", "b", f"category-review:{txn}"} and ids(shop, "merchantOverrides") == {"m"}

    # Exported and imported again, in whichever order the file has them, the choice stays.
    exported = shop.client.get("/api/rules/export").content
    archive = shop.client.post("/api/rules/import?name=rules.zip", content=exported)
    assert archive.status_code == 200, archive.text
    shop.wait()
    assert result(shop) == ("Zorb", "Gifts") and ids(shop) == {"a", "b", f"category-review:{txn}"}

    # Editing an old one is a new choice too. It moves, and the others stay.
    save(shop, CATEGORY, "b", transaction_id=txn, category="Travel")
    assert result(shop)[1] == "Travel" and ids(shop) == {"a", f"category-review:{txn}"}


def test_a_later_merchant_correction_with_a_category_wins(shop: App) -> None:
    txn = rows(shop)[0]["transaction_id"]
    save(shop, CATEGORY, "x", transaction_id=txn, category="Gifts")
    save(shop, MERCHANT, "m", transaction_id=txn, merchant="Zorb", category="Home")
    assert result(shop) == ("Zorb", "Home")
    save(shop, CATEGORY, "x", transaction_id=txn, category="Gifts")
    save(shop, MERCHANT, "m", transaction_id=txn, merchant="Zorb Ltd", category="Home")  # only the name is new
    assert result(shop) == ("Zorb Ltd", "Gifts")


def test_a_choice_that_becomes_a_pattern_is_kept_by_the_next_choice(shop: App) -> None:
    txn = rows(shop)[0]["transaction_id"]
    save(shop, CATEGORY, "x", transaction_id=txn, category="Gifts")
    save(shop, CATEGORY, f"category-review:{txn}", pattern="ZORB", category="Shopping")
    save(shop, CATEGORY, "y", transaction_id=txn, category="Travel")
    assert [row["category_normalized"] for row in rows(shop)] == ["Travel", "Shopping"]


@pytest.mark.parametrize(("entries", "expected"), [
    # Several patterns: the oldest one, and only that one.
    ([("merchant_overrides", "a", "ZORB", None, "A", None), ("merchant_overrides", "b", "SHOP", None, "B", "Home")], ("A", None)),
    ([("category_overrides", "a", "ZORB", None, None, "Dining"), ("category_overrides", "b", "SHOP", None, None, "Home")], (None, "Dining")),
    # What a correction for one transaction doesn't say still comes from the older pattern.
    ([("merchant_overrides", "a", "ZORB", None, "A", "Home"), ("merchant_overrides", "b", None, "txn", "B", None)], ("B", "Home")),
])
def test_existing_corrections_without_a_conflict_do_what_they_did(shop: App, entries, expected) -> None:
    merchant, category = result(shop)
    txn = rows(shop)[0]["transaction_id"]
    existing(shop, *[tuple(txn if value == "txn" else value for value in entry) for entry in entries])
    assert result(shop) == (expected[0] or merchant, expected[1] or category)
