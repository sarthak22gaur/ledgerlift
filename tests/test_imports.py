"""Adding statements in the app, from the upload to the saved transactions."""

from __future__ import annotations

import json
import os
import re
import signal
import sqlite3
import subprocess
import sys
import textwrap
import threading
import time
from collections.abc import Callable
from contextlib import closing
from datetime import date
from pathlib import Path

import httpx2 as httpx
import pytest

from ledgerlift import pipeline, store
from ledgerlift.coverage import analyze_coverage
from ledgerlift.services import imports
from ledgerlift.store import get_connection
from tests.conftest import App
from tests.statement_files import amex, chase_card, chase_checking, month, write_pdf
from tests.test_sofi_parser import SAMPLE_SOFI_PAGE1, SAMPLE_SOFI_SAVINGS_PAGE

JANUARY, FEBRUARY = month(2025, 1), month(2025, 2)


def _card(folder: Path, last4: str = "1234", period=JANUARY, amount: float = 20.0, **kwargs) -> Path:
    return chase_card(folder, last4, period, [(period[0].replace(day=5), "COSTCO WHSE", amount)], **kwargs)


# --- One batch, every outcome ---------------------------------------------------


def test_each_file_of_a_mixed_batch_ends_correctly(app: App, tmp_path: Path) -> None:
    saved = _card(tmp_path, amount=11)
    app.add(saved)
    app.start()
    app.add(amex(tmp_path, "december.csv", [(date(2024, 12, 30), "CAFE", 4, "1"), (date(2025, 1, 3), "SHOP", 30, "2")]))
    app.start()
    ids = {row[-1] for row in app.ledger()}

    corrupt = tmp_path / "corrupt.pdf"
    corrupt.write_bytes(b"%PDF-1.4\nnothing else")
    batch = {
        "good": _card(tmp_path, period=FEBRUARY),
        "corrupt": corrupt,
        "duplicate": saved,
        "overlapping": amex(tmp_path, "january.csv", [
            (date(2025, 1, 3), "SHOP", 30, "2"), (date(2025, 1, 9), "BOOKS", 12, "3"),
        ]),
        "unsupported": write_pdf(tmp_path / "other bank.pdf", "First Example Bank\nStatement\nJanuary"),
        "unbalanced": _card(tmp_path, off_by=12.40, name="unbalanced.pdf"),
        "download again": _card(tmp_path, amount=11, name="again.pdf", beginning=200),
        "another card": _card(tmp_path, last4="7777"),
    }
    items = app.add(*batch.values())
    states = {key: items[path.name]["state"] for key, path in batch.items()}
    assert states == {
        "good": "ready", "corrupt": "unreadable", "duplicate": "duplicate", "overlapping": "ready",
        "unsupported": "unsupported", "unbalanced": "unreadable", "download again": "overlap",
        "another card": "needs_account",
    }
    assert items["january.csv"]["counts"] == {"total": 2, "new": 1, "already": 1, "missing": 0}
    assert [row["description"] for row in items["january.csv"]["matched"]] == ["SHOP"]
    assert items["unbalanced.pdf"]["message"] == "The balances don't add up: off by $12.40"
    assert "can't be opened" in items["corrupt.pdf"]["message"]
    good = items[batch["good"].name]
    assert good["balance"]["matches"] and good["account"]["name"] == "Chase credit card ••1234"
    assert good["period"] == {"start": "2025-02-01", "end": "2025-02-28"}

    items = app.start()
    assert {key: items[path.name]["state"] for key, path in batch.items()} == states | {
        "good": "imported", "overlapping": "imported",
    }
    ledger = app.ledger()
    assert ids < {row[-1] for row in ledger} and len(ledger) == len(ids) + 2
    # What could not be imported still waits, and nothing of it is in the ledger's folder.
    raw = {path.name for path in app.paths.raw.rglob("*") if path.is_file()}
    assert raw == {saved.name, "december.csv", batch["good"].name, "january.csv"}
    waiting = {path.name for path in app.paths.inbox.rglob("*") if path.is_file()}
    assert waiting == {batch[key].name for key in batch if key not in ("good", "overlapping")}


def test_one_refresh_follows_a_batch(app: App, tmp_path: Path) -> None:
    app.add(*(_card(tmp_path, period=month(2025, number)) for number in range(1, 5)))
    before = app.wait()["refreshes"]
    app.start()
    assert app.wait()["refreshes"] == before + 1
    assert {row["enrich_status"] for row in app.statements()} == {"enriched"}


@pytest.mark.parametrize("name", [
    "../../escape.pdf", "..\\..\\escape.pdf", "/etc/escape.pdf", "C:\\x\\escape.PDF", "a\x00b<>:?.pdf", "CON.pdf",
    "x" * 300 + ".pdf", ".pdf", "...pdf",
])
def test_names_cannot_leave_the_inbox(app: App, tmp_path: Path, name: str) -> None:
    response = app.upload(_card(tmp_path), name)
    if response.status_code == 201:
        [file] = [path for path in app.paths.inbox.rglob("*") if path.is_file()]
        assert file.parent.parent == app.paths.inbox and file.suffix == ".pdf"
        assert not set(file.name) & set('\x00<>:"|?*\\/') and len(file.name) < 110
        app.wait()
        app.start()
        [raw] = [path for path in app.paths.raw.rglob("*") if path.is_file()]
        assert raw.parent == app.paths.raw / "chase" / "credit" / "2025"
    else:
        assert response.json()["error"]["message"]
        assert not list(app.paths.inbox.rglob("*"))


@pytest.mark.parametrize(("name", "content", "message"), [
    ("a.txt", b"hello", "PDF and CSV"),
    ("a.pdf", b"PK\x03\x04zip", "isn't a PDF"),
    ("a.csv", b"%PDF-1.4", "isn't a CSV"),
    ("a.csv", b"a,b\x00", "isn't a CSV"),
    ("a.pdf", b"", "empty"),
    ("a.pdf", b"%PDF-" + b"x" * 5000, "larger than"),
])
def test_files_that_cannot_be_statements_are_refused(app: App, monkeypatch, name, content, message) -> None:
    monkeypatch.setattr(imports, "MAX_FILE_SIZE", 4000)
    response = app.client.post("/api/imports/files", params={"name": name}, content=content)
    assert response.status_code == 409 and message in response.json()["error"]["message"]
    chunks = app.client.post("/api/imports/files", params={"name": name}, content=iter([content]))
    assert chunks.status_code == 409  # without a length in advance
    assert not [path for path in app.paths.inbox.rglob("*") if path.is_file()]


def test_the_same_file_twice_is_one_item(app: App, tmp_path: Path) -> None:
    file = _card(tmp_path)
    app.upload(file)
    app.upload(file, "copy.pdf")
    app.wait()
    assert list(app.items()) == [file.name]


def _start_one(app: App, name: str) -> dict:
    assert app.client.post("/api/imports/start", params={"id": app.items()[name]["id"]}).status_code == 200
    app.wait()
    return app.items()[name]


def test_one_file_can_be_imported_before_the_others(app: App, tmp_path: Path) -> None:
    first, second = _card(tmp_path), _card(tmp_path, period=FEBRUARY)
    app.add(first, second)  # the preview expects the first one to create the account
    assert _start_one(app, second.name)["state"] == "imported"
    assert app.items()[first.name]["state"] == "ready" and len(app.ledger()) == 1


def test_a_file_that_adds_something_else_on_its_own_says_so_once(app: App, tmp_path: Path) -> None:
    shared = (date(2025, 2, 5), "BOOKS", 6, "3")
    earlier = amex(tmp_path, "a.csv", [(date(2025, 2, 1), "CAFE", 5, "2"), shared])
    later = amex(tmp_path, "b.csv", [shared, (date(2025, 2, 9), "SHOP", 7, "4")])
    assert app.add(earlier, later)["b.csv"]["counts"]["new"] == 1
    item = _start_one(app, "b.csv")
    assert (item["state"], item["counts"]["new"], item["changed"], item["alone"]) == ("ready", 2, True, True)
    assert app.ledger() == []
    assert _start_one(app, "b.csv")["state"] == "imported" and len(app.ledger()) == 2
    assert app.items()["a.csv"]["counts"] == {"total": 2, "new": 1, "already": 1, "missing": 0}


def test_all_files_can_be_imported_after_one_was_tried_alone(app: App, tmp_path: Path) -> None:
    shared = (date(2025, 2, 5), "BOOKS", 6, "3")
    app.add(amex(tmp_path, "a.csv", [(date(2025, 2, 1), "CAFE", 5, "2"), shared]),
            amex(tmp_path, "b.csv", [shared, (date(2025, 2, 9), "SHOP", 7, "4")]))
    _start_one(app, "b.csv")
    assert {item["state"] for item in app.start().values()} == {"imported"} and len(app.ledger()) == 3


def test_a_new_file_only_has_files_of_its_kind_checked_again(app: App, tmp_path: Path, monkeypatch) -> None:
    app.add(*(_card(tmp_path, period=month(2025, number)) for number in range(1, 5)))
    looked_at = []
    real = imports.Inbox._save
    monkeypatch.setattr(imports.Inbox, "_save", lambda self, conn, item, path: looked_at.append(item.name) or real(self, conn, item, path))
    app.add(amex(tmp_path, "a.csv", [(date(2025, 1, 3), "SHOP", 30, "2")]))
    assert looked_at == ["a.csv"]


# --- Accounts -------------------------------------------------------------------


def test_two_cards_of_one_type_stay_separate(app: App, tmp_path: Path) -> None:
    """Through import, coverage, filters, reprocessing and transfer matching."""
    first, second = (
        chase_card(tmp_path, last4, JANUARY, [
            (date(2025, 1, 5), "COSTCO WHSE", 20), (date(2025, 1, day), "AUTOMATIC PAYMENT - THANK YOU", -500),
        ], beginning=900)
        for last4, day in (("1234", 10), ("7777", 13))
    )
    checking = chase_checking(tmp_path, "5555", JANUARY, [
        (date(2025, 1, 10), "CHASE CREDIT CRD AUTOPAY 1", -500), (date(2025, 1, 13), "CHASE CREDIT CRD AUTOPAY 2", -500),
    ])
    app.add(first, checking)
    app.start()
    items = app.add(second)
    item = items[second.name]
    assert item["state"] == "needs_account"
    assert [a["name"] for a in item["accounts"]] == ["Chase credit card ••1234"]
    [suggested] = item["new_accounts"]
    assert suggested["name"] == "Chase credit card ••7777"
    app.change(item, account={"statement_type": suggested["statement_type"], "name": "Travel card"})
    app.start()

    # The next statement of either card is recognized by its number.
    third = _card(tmp_path, last4="7777", period=month(2025, 3))
    assert app.add(third)[third.name]["account"]["name"] == "Travel card"
    app.start()

    assert {(row["account"]["name"], row["statement_start_date"]) for row in app.statements()} == {
        ("Chase checking ••5555", "2025-01-01"), ("Chase credit card ••1234", "2025-01-01"),
        ("Travel card", "2025-01-01"), ("Travel card", "2025-03-01"),
    }
    options = app.client.get("/api/filter-options").json()
    credit, travel = app.account("chase/credit"), app.account("chase/credit-7777")
    assert [account["id"] for account in options["accounts"]] == [app.account("chase/checking"), credit, travel]
    assert options["accounts"][2] == {"id": travel, "name": "Travel card", "institution": "chase", "ownerId": 1}

    def total(*accounts: int) -> int:
        named = ",".join(map(str, accounts))
        return app.client.get("/api/transactions", params={"accounts": named}).json()["total"]

    assert (total(credit), total(travel), total(credit, travel)) == (2, 3, 5)
    with closing(get_connection(app.paths.db)) as conn:
        assert len(analyze_coverage(conn)) == 3
        paid = conn.execute(
            "SELECT card.account_id, bank.transaction_date FROM transactions card "
            "JOIN transactions bank ON bank.transfer_pair_id = card.transfer_pair_id "
            "WHERE card.account_type = 'credit' AND bank.account_type = 'checking' ORDER BY 1"
        ).fetchall()
        assert [tuple(row) for row in paid] == [(credit, "2025-01-10"), (travel, "2025-01-13")]
    assert app.client.post("/api/reprocess").status_code == 202
    before = app.ledger()
    app.wait()
    assert app.ledger() == before and len(app.statements()) == 4


def test_an_unknown_card_can_belong_to_a_known_account(app: App, tmp_path: Path) -> None:
    """A replaced card has a new number, and its account keeps both."""
    app.add(_card(tmp_path))
    app.start()
    renewed = _card(tmp_path, last4="8888", period=FEBRUARY)
    item = app.add(renewed)[renewed.name]
    app.change(item, account={"id": app.account("chase/credit")})
    assert app.start()[renewed.name]["state"] == "imported"
    [account] = app.client.get("/api/rules").json()["accounts"]
    assert account["numbers"] == ["1234", "8888"]


def test_two_new_cards_in_one_batch_ask_once(app: App, tmp_path: Path) -> None:
    files = [_card(tmp_path), _card(tmp_path, last4="7777")]
    items = app.add(*files)
    assert sorted(item["state"] for item in items.values()) == ["needs_account", "ready"]
    item = next(item for item in items.values() if item["state"] == "needs_account")
    items = app.change(item, account={"statement_type": "chase_credit", "name": ""})
    assert {item["state"] for item in items.values()} == {"ready"}
    app.start()
    assert len({row["account"]["id"] for row in app.statements()}) == 2


def test_two_cards_in_one_account_can_cover_the_same_days(app: App, tmp_path: Path) -> None:
    _save_account(app, statement_type="chase_credit", numbers=["1111", "2222"])
    first, second = _card(tmp_path, last4="1111"), _card(tmp_path, last4="2222")
    assert {item["state"] for item in app.add(first, second).values()} == {"ready"}
    app.start()
    assert len(app.ledger()) == 2
    again = _card(tmp_path, last4="2222", beginning=7, name="again.pdf")
    assert app.add(again)["again.pdf"]["state"] == "overlap"


def test_a_number_that_is_new_for_the_account_is_shown(app: App, tmp_path: Path) -> None:
    _save_account(app, statement_type="sofi_bank")
    file = write_pdf(tmp_path / "statement.pdf", SAMPLE_SOFI_PAGE1 + "\n" + SAMPLE_SOFI_SAVINGS_PAGE)
    item = app.add(file)[file.name]
    assert item["state"] == "ready" and item["new_numbers"] == ["4567", "8901"]
    app.start()
    [account] = [a for a in app.client.get("/api/rules/accounts").json()["accounts"] if a["id"] == app.account("sofi/bank")]
    assert account["numbers"] == ["4567", "8901"]


def _save_account(app: App, **entry):
    response = app.client.post("/api/rules/accounts", content=json.dumps(entry))
    return response.status_code, response.json()


def test_accounts_are_edited_as_a_whole(app: App) -> None:
    status, body = _save_account(
        app, statement_type="chase_credit", display_name="Travel", numbers=["1234", "8888", "1234"],
        opened_date="2020-01-31",
    )
    assert status == 200
    [account] = body["accounts"]
    assert account == {
        "id": account["id"], "name": "Travel", "institution": "chase", "ownerId": 1, "statement_type": "chase_credit",
        "display_name": "Travel", "numbers": ["1234", "8888"], "opened_date": "2020-01-31", "statements": 0,
    }
    key = {"id": account["id"]}
    for _ in range(3):  # saving again adds nothing, with or without a number
        status, body = _save_account(app, **key, display_name="Trips", numbers=[])
        assert status == 200 and len(body["accounts"]) == 1
    [account] = body["accounts"]
    assert account["numbers"] == [] and account["display_name"] == "Trips" and "opened_date" not in account
    assert account["statement_type"] == "chase_credit"  # which can't be lost
    assert _save_account(app, **key, statement_type="chase_checking")[0] == 409
    _, body = _save_account(app, statement_type="chase_credit", numbers=["7777"])
    assert [(a["name"], a["display_name"]) for a in body["accounts"]] == [
        ("Trips", "Trips"), ("Chase credit card ••7777", "Chase credit card ••7777"),
    ]


@pytest.mark.parametrize("entry", [
    {}, {"id": "1"}, {"statement_type": "unknown"}, {"institution": "chase"},
    {"statement_type": "chase_credit", "opened_date": "31.1.2020"},
    {"statement_type": "chase_credit", "numbers": ["12 34"]}, {"statement_type": "chase_credit", "numbers": "1234"},
])
def test_incomplete_accounts_are_refused(app: App, entry: dict) -> None:
    status, body = _save_account(app, **entry)
    assert status == 400 and body["error"]["message"]
    assert app.client.get("/api/rules").json()["accounts"] == []


def test_only_an_account_without_statements_can_be_deleted(app: App, tmp_path: Path) -> None:
    app.add(_card(tmp_path))
    app.start()
    _save_account(app, statement_type="amex_credit")
    in_use = app.client.delete(f"/api/rules/accounts?id={app.account('chase/credit')}")
    assert in_use.status_code == 409 and "has statements" in in_use.json()["error"]["message"]
    left = app.client.delete(f"/api/rules/accounts?id={app.account('amex/credit')}").json()["accounts"]
    assert [account["id"] for account in left] == [app.account("chase/credit")] and len(app.ledger()) == 1


# --- Statements without transactions --------------------------------------------


def _quiet_card(path: Path, previous: str, new: str, *totals: str) -> Path:
    return write_pdf(path, "\n".join([
        "Account Number: XXXX XXXX XXXX 1234", f"Previous Balance ${previous}", *totals, f"New Balance ${new}",
        "Opening/Closing Date 01/01/25 - 01/31/25", "www.chase.com", "AACCCCOOUUNNTT AACCTTIIVVIITTYY",
    ]))


@pytest.mark.parametrize(("previous", "new", "totals", "state"), [
    ("0.00", "0.00", [], "ready"),
    ("50.00", "50.00", ["Payment, Credits $0.00", "Purchases $0.00", "Fees Charged $0.00"], "ready"),
    ("50.00", "75.00", [], "unreadable"),
    ("50.00", "50.00", ["Payment, Credits -$50.00", "Purchases +$50.00"], "unreadable"),
])
def test_a_statement_without_transactions_has_to_be_inactive(
    app: App, tmp_path: Path, previous: str, new: str, totals: list[str], state: str
) -> None:
    file = _quiet_card(tmp_path / "quiet.pdf", previous, new, *totals)
    item = app.add(file)[file.name]
    assert item["state"] == state
    if state == "unreadable":
        assert item["message"] == "This statement shows activity, but no transactions could be read from it."
    app.start()
    assert len(app.statements()) == (state == "ready") and app.ledger() == []


# --- Changing, reading again and removing ---------------------------------------


def _move(app: App, statement: dict, **account) -> dict:
    response = app.client.patch(f"/api/statements/{statement['file_hash']}", content=json.dumps({"account": account}))
    assert response.status_code == 200, response.text
    app.wait()
    return response.json()


def test_changing_an_account_and_reprocessing_keeps_one_statement_and_the_ids(app: App, tmp_path: Path) -> None:
    app.add(_card(tmp_path))
    app.start()
    [statement] = app.statements()
    before = app.ledger()
    assert _move(app, statement, statement_type="chase_credit", name="Other card") == {"questions": [], "covered": False}
    moved = app.ledger()
    assert [row[1:] for row in moved] == [row[1:] for row in before] and moved[0][0] != "credit"

    response = app.client.post(f"/api/statements/{statement['file_hash']}/reprocess")
    assert response.json() == {"problem": None}
    app.client.post("/api/reprocess")
    app.wait()
    [after] = app.statements()
    assert after["account"]["name"] == "Other card" and app.ledger() == moved
    assert after["statement_id"] == statement["statement_id"]


def test_a_statement_only_moves_to_an_account_of_its_kind(app: App, tmp_path: Path) -> None:
    app.add(_card(tmp_path), chase_checking(tmp_path, "5555", JANUARY, [(date(2025, 1, 2), "PAYROLL", 100)]))
    app.start()
    statement = next(row for row in app.statements() if row["account"]["id"] == app.account("chase/credit"))
    response = app.client.patch(
        f"/api/statements/{statement['file_hash']}",
        content=json.dumps({"account": {"id": app.account("chase/checking")}}),
    )
    assert response.status_code == 409 and "kind of account" in response.json()["error"]["message"]


def test_moving_a_statement_to_days_that_are_covered_has_to_be_confirmed(app: App, tmp_path: Path) -> None:
    app.add(_card(tmp_path))
    app.start()
    second = _card(tmp_path, beginning=7, name="again.pdf")
    app.change(app.add(second)["again.pdf"], account={"statement_type": "chase_credit", "name": "Two"})
    app.start()
    before = app.ledger()
    statement = next(row for row in app.statements() if row["account"]["name"] == "Two")
    target = {"id": app.account("chase/credit")}
    assert _move(app, statement, **target) == {"questions": [], "covered": True} and app.ledger() == before
    response = app.client.patch(
        f"/api/statements/{statement['file_hash']}", content=json.dumps({"account": target, "anyway": True})
    )
    assert response.json() == {"questions": [], "covered": False}
    assert [row[0] for row in app.ledger()] == ["credit", "credit"]


def test_reading_everything_again_names_the_files_that_are_lost(app: App, tmp_path: Path) -> None:
    gone, changed, good = (_card(tmp_path, period=month(2025, number)) for number in (1, 2, 3))
    app.add(gone, changed, good)
    app.start()
    before = app.ledger()
    for path in app.paths.raw.rglob("*.pdf"):
        if path.name == gone.name:
            path.unlink()
        elif path.name == changed.name:
            path.write_bytes(b"%PDF-1.4")
    response = app.client.post("/api/reprocess")
    assert response.status_code == 202 and response.json() == {"lost": [gone.name, changed.name]}
    app.wait()
    assert app.ledger() == before


def test_an_original_file_that_changed_or_is_gone_is_not_read_again(app: App, tmp_path: Path) -> None:
    app.add(chase_card(tmp_path, "1234", month(2025, 1), [(date(2025, 1, 3), "COSTCO WHSE", 20.5)]))
    app.start()
    [statement], ledger = app.statements(), app.ledger()
    path = app.paths.raw / statement["relative_path"]
    for damage, reason in ((lambda: path.write_bytes(b"%PDF-1.4"), "has changed"), (path.unlink, "is gone")):
        damage()
        response = app.client.post(f"/api/statements/{statement['file_hash']}/reprocess")
        assert response.status_code == 409 and reason in response.json()["error"]["message"]
        assert app.statements() == [statement] and app.ledger() == ledger


def test_a_failed_reprocess_keeps_the_rows_and_later_rule_changes_still_apply(
    app: App, tmp_path: Path, monkeypatch
) -> None:
    app.add(_card(tmp_path))
    app.start()
    [statement] = app.statements()
    before = app.ledger()

    def fail(*args):
        raise pipeline.ParseError("The balances don't add up: off by $1.00")

    with monkeypatch.context() as patch:
        patch.setattr(pipeline, "read_statement", fail)
        response = app.client.post(f"/api/statements/{statement['file_hash']}/reprocess")
    assert response.json() == {"problem": "The balances don't add up: off by $1.00"}
    [failed] = app.statements()
    assert failed["parse_status"] == "failed" and failed["transaction_count"] == 1
    assert app.ledger() == before

    rule = {"id": "r", "priority": 999, "match": {"type": "contains", "pattern": "costco"},
            "canonical_merchant": "Costco", "category": "Bulk buying"}
    assert app.client.post("/api/rules/merchants", content=json.dumps(rule)).status_code == 200
    app.wait()
    [row] = app.client.get("/api/transactions").json()["data"]
    assert row["category_normalized"] == "Bulk buying"

    # Reading it again is all it takes to recover.
    assert app.client.post(f"/api/statements/{statement['file_hash']}/reprocess").json() == {"problem": None}
    assert app.statements()[0]["parse_status"] == "parsed" and app.ledger() == before


def test_adding_a_failed_file_again_keeps_the_earlier_version(app: App, tmp_path: Path, monkeypatch) -> None:
    file = _card(tmp_path)
    app.add(file)
    app.start()
    before = app.ledger()
    with closing(get_connection(app.paths.db)) as conn:
        store.mark_source_file_failed(conn, app.statements()[0]["file_hash"], "failed before", "2025-01-01")

    def fail(*args):
        raise pipeline.ParseError("Still wrong")

    with monkeypatch.context() as patch:
        patch.setattr("ledgerlift.detection.read_statement", fail)
        item = app.add(file)[file.name]
    assert (item["state"], item["message"]) == ("kept_previous", "Still wrong")
    items = app.change(item, again=True)
    assert items[file.name]["state"] == "ready"
    app.start()
    assert app.ledger() == before and app.statements()[0]["parse_status"] == "parsed"


def test_removing_a_statement_moves_its_file_away(app: App, tmp_path: Path) -> None:
    file = _card(tmp_path)
    app.add(file, _card(tmp_path, period=FEBRUARY))
    app.start()
    before = app.ledger()
    first = app.statements()[0]
    with closing(get_connection(app.paths.db)) as conn, conn:
        conn.execute("INSERT INTO category_overrides (id, transaction_id, category) VALUES ('o', ?, 'Gifts')", (before[0][-1],))
    url = f"/api/statements/{first['file_hash']}"
    assert app.client.get(f"{url}/removal").json() == {"deleted": 1, "kept": 0, "overrides": 1}
    assert app.client.delete(url).status_code == 200
    app.wait()
    assert app.ledger() == before[1:] and len(app.statements()) == 1
    [removed] = app.paths.removed.iterdir()
    assert removed.read_bytes() == file.read_bytes()
    assert app.client.post("/api/scan").json() == {"waiting": 0, "imported": 0, "failed": 0, "removed": 0}
    assert len(app.statements()) == 1

    # Added again, it has the same IDs, so its override applies again.
    app.add(file)
    app.start()
    assert app.ledger() == before
    assert app.client.get("/api/transactions?categories=Gifts").json()["total"] == 1


def test_every_copy_of_a_removed_file_goes_with_it(app: App, tmp_path: Path) -> None:
    """It can be there under two names, or have been moved to another folder by hand."""
    file, other = _card(tmp_path), _card(tmp_path, period=FEBRUARY)
    app.add(file, other)
    app.start()
    [original] = app.paths.raw.rglob(file.name)
    copy = app.paths.raw / "chase" / "credit" / "2024" / "copy.PDF"
    copy.parent.mkdir()
    copy.write_bytes(original.read_bytes())
    original.rename(original.with_name("renamed.pdf"))
    statement = next(row for row in app.statements() if row["relative_path"].endswith(file.name))
    assert app.client.delete(f"/api/statements/{statement['file_hash']}").status_code == 200
    app.wait()
    assert {path.name for path in app.paths.removed.iterdir()} == {"copy.PDF", "renamed.pdf"}
    assert app.client.post("/api/scan").json()["imported"] == 0 and len(app.statements()) == 1


def test_a_removed_file_in_the_drop_folder_only_returns_when_it_is_added_again(app: App, tmp_path: Path) -> None:
    dropped = _card(app.paths.statements)
    app.client.post("/api/scan")
    app.start()
    app.client.delete(f"/api/statements/{app.statements()[0]['file_hash']}")
    app.wait()
    assert app.client.post("/api/scan").json() == {"waiting": 0, "imported": 0, "failed": 0, "removed": 1}
    assert app.add(dropped)[dropped.name]["state"] == "ready"
    app.start()
    assert len(app.ledger()) == 1
    # It is a file like any other again.
    assert app.client.post("/api/scan").json() == {"waiting": 0, "imported": 0, "failed": 0, "removed": 0}


def test_a_removal_that_fails_puts_the_file_back(app: App, tmp_path: Path) -> None:
    app.add(_card(tmp_path))
    app.start()
    [statement] = app.statements()
    with closing(get_connection(app.paths.db)) as conn, conn:
        conn.execute("CREATE TRIGGER keep BEFORE DELETE ON source_files BEGIN SELECT RAISE(ABORT, 'synthetic'); END")
    with pytest.raises(sqlite3.IntegrityError):
        app.client.delete(f"/api/statements/{statement['file_hash']}")
    assert (app.paths.raw / statement["relative_path"]).is_file() and not list(app.paths.removed.iterdir())
    assert len(app.ledger()) == 1


def test_files_copied_in_by_hand_are_found(app: App, tmp_path: Path) -> None:
    _card(app.paths.raw / "chase" / "credit" / "2025")
    dropped = _card(app.paths.statements, period=FEBRUARY)
    assert app.client.post("/api/scan").json() == {"waiting": 1, "imported": 1, "failed": 0, "removed": 0}
    app.wait()
    assert app.items()[dropped.name]["state"] == "ready" and dropped.is_file()
    assert len(app.statements()) == 1


# --- Interruptions --------------------------------------------------------------


def test_waiting_files_are_still_there_after_a_restart(paths, start_app, tmp_path: Path) -> None:
    files = [_card(tmp_path), _card(tmp_path, off_by=5, name="wrong.pdf")]
    with start_app() as client:
        before = App(paths, client).add(*files)
    (paths.inbox / ".incoming-unfinished").write_bytes(b"%PDF-")
    with start_app() as client:
        app = App(paths, client)
        app.wait()
        assert app.items() == before
        assert not (paths.inbox / ".incoming-unfinished").exists()
        assert app.start()[files[0].name]["state"] == "imported"


# Each stops the import at one point and says so, after which the process is killed.
_PAUSES = {
    "before saving": "stop_in(imports.Inbox, '_import', before=True)",
    "before committing": "stop_in(imports.Inbox, '_copy_to_raw')",
    "after committing": "imports.shutil.rmtree = lambda *_, **__: None; stop_in(imports.Inbox, '_import')",
}


@pytest.mark.skipif(not hasattr(signal, "SIGKILL"), reason="needs SIGKILL")
@pytest.mark.parametrize("moment", _PAUSES)
def test_killing_the_app_mid_import_recovers(paths, start_app, tmp_path: Path, moment: str) -> None:
    """Whenever the process dies, the next start has all of the file's rows or none."""
    script = textwrap.dedent("""
        import inspect, sys, time
        from ledgerlift.cli import cli
        from ledgerlift.services import imports

        def stop_in(owner, name, before=False):
            static = isinstance(inspect.getattr_static(owner, name), staticmethod)
            real = getattr(owner, name)
            def pause(*args, **kwargs):
                if not before:
                    real(*args, **kwargs)
                print("paused", flush=True)
                time.sleep(60)
            setattr(owner, name, staticmethod(pause) if static else pause)

        exec(sys.argv[1])
        cli(["app", "--no-browser", "--port", "0"])
    """)
    process = subprocess.Popen(
        [sys.executable, "-c", script, _PAUSES[moment]], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
        env={**os.environ, "LEDGERLIFT_DB": "", "LEDGERLIFT_VAULT": ""},
    )
    file = _card(tmp_path)
    try:
        url = re.search(r"http://127\.0\.0\.1:\d+", process.stdout.readline())[0]
        with httpx.Client(base_url=url, headers={"Origin": url}, timeout=20) as client:
            app = App(paths, client)
            assert app.add(file)[file.name]["state"] == "ready"
            assert client.post("/api/imports/start").status_code == 200
            assert "paused\n" in iter(process.stdout.readline, "")
    finally:
        process.kill()
        assert process.wait() == -signal.SIGKILL
        process.stdout.close()

    with start_app() as client:
        app = App(paths, client)
        app.wait()
        saved = moment == "after committing"
        assert len(app.ledger()) == saved and len(app.items()) == (not saved)
        if not saved:
            assert app.start()[file.name]["state"] == "imported"
        assert len(app.ledger()) == 1 and len(app.statements()) == 1
        assert not [path for path in paths.inbox.rglob("*") if path.is_file()]
        assert len([path for path in paths.raw.rglob("*") if path.is_file()]) == 1


def test_an_import_does_not_wait_for_a_refresh(app: App, tmp_path: Path, monkeypatch) -> None:
    app.add(_card(tmp_path))
    app.start()
    running, release = threading.Event(), threading.Event()
    real: Callable = pipeline.refresh
    runs = []

    def slow(conn, paths, before_file):
        runs.append(None)
        if len(runs) == 1:
            running.set()
            deadline = time.monotonic() + 20
            while not release.is_set() and time.monotonic() < deadline:
                before_file()  # raises once a job waits
                time.sleep(0.01)
        return real(conn, paths, before_file=before_file)

    monkeypatch.setattr(pipeline, "refresh", slow)
    app.client.post("/api/rules/counterparties", content='{"name": "Vanguard"}')
    assert running.wait(20)
    second = _card(tmp_path, period=FEBRUARY)
    app.add(second)
    app.start()
    assert not release.is_set() and len(app.ledger()) == 2
    assert app.wait()["error"] is None and len(runs) >= 2
