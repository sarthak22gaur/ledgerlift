"""Rules made from a group of transactions without a category have to settle that group."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from ledgerlift.services.rule_preview import rule_text
from tests.conftest import App
from tests.statement_files import amex

GROUPS = [
    "CHK 1042 PAID",
    "COUNTER DEBIT 10/05",
    "COUNTER DEBIT 10/06 BRANCH 12",
    "SQ *ZORB COFFEE",
    "PP*QUUX ZIBBLE",
    "ZORB LUMBERYARD SPRINGFIELD IL",
    "QUUX GARDEN CENTER PORTLAND OR 97201",
    "ZORB'S (BAR) & GRILL #1234",
    "QUUX PYMNT 1234567890",
    "PLINK 0417",
    "#4417",
]


def post(app: App, path: str, body: dict):
    response = app.client.post(path, content=json.dumps(body))
    assert response.status_code == 200, response.text
    return response.json()


def groups(app: App, what: str = "categories") -> dict[str, dict]:
    listed = app.client.get("/api/review/unresolved/groups", params={"what": what}).json()["data"]
    return {group["description"]: group for group in listed}


def add(app: App, tmp_path: Path, *descriptions: str) -> None:
    rows = [(date(2025, 1, 2 + i % 25), text, 10 + i, f"R{i}") for i, text in enumerate(descriptions)]
    app.add(amex(tmp_path, "january.csv", rows))
    app.start()


def words(text: str) -> dict:
    """What the form sends for whole words."""
    escaped = "".join(f"\\{c}" if c in ".*+?^${}()|[]\\" else c for c in text)
    return {"type": "regex", "pattern": rf"(?<!\w){escaped}(?!\w)"}


def settle(app: App, group: dict, merchant: str) -> None:
    """Do what the dialog does for a group."""
    if group["match"] is None:
        post(app, "/api/rules/category-overrides", {"id": merchant, "pattern": group["exact"], "category": "Shopping"})
    else:
        match = words(group["match"])
        preview = post(app, "/api/rules/merchants/preview", {
            "match": match, "category": "Shopping", "group": group["description"],
        })
        assert preview["count"] >= group["count"]
        post(app, "/api/rules/merchants", {
            "id": merchant, "priority": preview["priority"], "match": match, "canonical_merchant": merchant,
            "category": "Shopping",
        })
    app.wait()


def test_a_rule_settles_every_kind_of_group(app: App, tmp_path: Path) -> None:
    add(app, tmp_path, *GROUPS)
    # Built-in rules can name a merchant without a category, and so can the user's own.
    with_a_name = words("plink")
    post(app, "/api/rules/merchants", {
        "id": "plink", "priority": 700, "match": with_a_name, "canonical_merchant": "Plink",
    })
    [renamed] = [
        row for row in app.client.get("/api/transactions").json()["data"] if row["description_raw"] == "CHK 1042 PAID"
    ]
    post(app, "/api/rules/merchant-overrides", {
        "id": "a", "transaction_id": renamed["transaction_id"], "merchant": "The plumber",
    })
    app.wait()
    waiting = groups(app)
    assert len(waiting) == len(GROUPS), set(GROUPS) - set(waiting)

    for number, description in enumerate(list(waiting)):
        group = groups(app).get(description)
        if group is None:
            continue  # an earlier rule covers it too
        settle(app, group, f"Merchant {number}")
        assert description not in groups(app)
        weak = [
            row["description_normalized"] for row in app.client.get("/api/review/categorization").json()["data"]
            if any(reason["kind"] == "weak-mapping" for reason in row["reviewReasons"])
        ]
        assert description not in weak
    assert groups(app) == {}
    named = {
        row["description_raw"]: row["merchant_normalized"] for row in app.client.get("/api/transactions").json()["data"]
    }
    assert named["CHK 1042 PAID"] == "The plumber"


def test_a_group_of_merchants_gets_text_that_all_of_it_has(app: App, tmp_path: Path) -> None:
    add(app, tmp_path, "ZORB MKT 1234", "ZORB MKT 5678", "ZORB MKT 1234")
    group = groups(app, "merchants")["Zorb Market"]  # a name that is in none of the descriptions
    assert group["count"] == 3 and group["match"] == "zorb mkt"
    settle(app, group, "Zorb")
    assert groups(app, "merchants") == {}


def test_the_preview_says_what_a_short_text_also_catches(app: App, tmp_path: Path) -> None:
    add(app, tmp_path, "TEA HOUSE", "STEAMWORKS PUB", "STEAMWORKS PUB", "BOOKS")
    settle(app, groups(app)["STEAMWORKS PUB"], "Steamworks")
    anywhere = post(app, "/api/rules/merchants/preview", {
        "match": {"type": "contains", "pattern": "tea"}, "category": "Dining", "priority": 999,
    })
    assert (anywhere["count"], anywhere["changed"]) == (3, 2)
    assert anywhere["examples"][0] == {
        "description": "STEAMWORKS PUB", "category": "Shopping", "merchant": None, "count": 2,
    }
    whole = post(app, "/api/rules/merchants/preview", {"match": words("tea"), "category": "Dining"})
    assert (whole["count"], whole["changed"]) == (1, 0)
    assert "STEAMWORKS PUB" not in groups(app) and "TEA HOUSE" in groups(app)  # nothing was saved


def test_the_preview_does_what_saving_does(app: App, tmp_path: Path) -> None:
    add(app, tmp_path, "ZORB WIDGETS ONLINE", "ZORB WIDGET ONLINE", "BOOKS")
    match = {"type": "contains", "pattern": "zorb widgets online"}
    preview = post(app, "/api/rules/merchants/preview", {"match": match, "category": "Shopping"})
    assert (preview["count"], preview["similar"]) == (2, 1)
    post(app, "/api/rules/merchants", {
        "id": "z", "priority": preview["priority"], "match": match, "canonical_merchant": "Z", "category": "Shopping",
    })
    app.wait()
    assert set(groups(app)) == {"BOOKS"}


def test_the_preview_applies_category_rules_for_the_new_merchant(app: App, tmp_path: Path) -> None:
    add(app, tmp_path, "ZORB CAFE", "ZORB CAFE", "BOOKS")
    for merchant, category in (("Zorb", "Dining"), ("Other", "Gifts")):
        post(app, "/api/rules/categories", {
            "id": merchant, "priority": 900, "when": {"merchant_normalized": [merchant]}, "assign": {"category": category},
        })
    rule = {"id": "z", "priority": 500, "match": words("zorb cafe"), "canonical_merchant": "Zorb"}
    post(app, "/api/rules/merchants", rule)
    app.wait()

    def preview(merchant: str | None) -> dict:
        body = {"match": words("zorb"), **({"merchant": merchant} if merchant else {})}
        return post(app, "/api/rules/merchants/preview", body)

    assert (preview("Zorb")["changed"], preview("Zorb")["renamed"]) == (0, 0)
    other = preview("Other")
    assert (other["changed"], other["renamed"]) == (2, 2)
    assert other["examples"][0] == {"description": "ZORB CAFE", "category": "Dining", "merchant": "Zorb", "count": 2}
    assert preview(None)["changed"] == 0


@pytest.mark.parametrize(("descriptions", "text"), [
    (["Card Purchase 10/04 Joes Diner Brooklyn NY Card 1234"], "joes diner brooklyn"),
    (["ATM WITHDRAWAL 10/05"], "atm withdrawal"), (["DEBIT 10/06 BRANCH 12"], "debit"), (["ZORB AIR 12", "ZORB AIRPORT"], "zorb"), (["ZORB", "BOOKS"], None),
])
def test_suggested_text(descriptions, text) -> None:
    assert rule_text(descriptions) == text
