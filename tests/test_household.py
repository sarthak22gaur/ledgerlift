"""One person's numbers, the shared ones and everyone's, and how they add up."""

from __future__ import annotations

import csv
import io
import json
import random
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path

import pytest
from click.testing import CliRunner
from starlette.testclient import TestClient

from ledgerlift.accounts import find_by_slug, list_accounts
from ledgerlift.cli import cli
from ledgerlift.demo import Account, Entry, build_ledger
from ledgerlift.paths import Paths
from ledgerlift.server.app import DOWNLOADS, VIEW_READS, create_app
from ledgerlift.store import get_connection, init_db
from tests.conftest import OWN, PORT, App

CARD = "Credit Card Payment"


class Household:
    """A ledger with several people, read through the API. Nothing is matched or categorized again."""

    def __init__(self, paths: Paths, people: list[str], owners: dict[Account, str | None], entries: list[Entry]) -> None:
        paths.db.parent.mkdir(parents=True, exist_ok=True)
        paths.db.unlink(missing_ok=True)
        build_ledger(paths.db, entries)
        init_db(paths=paths)
        self.paths, self.ids = paths, {}
        with closing(get_connection(paths.db)) as conn, conn:
            conn.execute("UPDATE people SET name = ?", (people[0],))
            conn.executemany("INSERT INTO people (name) VALUES (?)", [(name,) for name in people[1:]])
            self.people = {name: person for person, name in conn.execute("SELECT id, name FROM people")}
            known = {account.slug for account in list_accounts(conn)}
            for account, owner in owners.items():
                if (slug := f"{account.institution}/{account.name}") in known:
                    self.ids[account] = find_by_slug(conn, slug).id
                    conn.execute("UPDATE accounts SET owner_id = ? WHERE id = ?",
                                 (owner and self.people[owner], self.ids[account]))
        self.client = TestClient(create_app(paths, PORT), base_url=OWN)

    def view(self, name: str) -> dict[str, str]:
        """The parameters for "Everyone", "Shared", "Pat" or "Pat + shared"."""
        if name in ("Everyone", "Shared"):
            return {} if name == "Everyone" else {"person": "shared"}
        name, _, shared = name.partition(" + ")
        return {"person": str(self.people[name])} | ({"shared": "1"} if shared else {})

    def get(self, path: str, view: str = "Everyone", **params):
        response = self.client.get(f"/api{path}", params={**self.view(view), **params})
        assert response.status_code == 200, response.text
        return response

    def metrics(self, view: str, **params) -> dict[str, float]:
        return self.get("/overview", view, **params).json()["metrics"]

    def exported(self, view: str, **params) -> list[dict]:
        return self.get("/export", view, format="json", **params).json()


PAT, PAT_CARD = Account("chase", "checking", "checking"), Account("chase", "credit", "credit")
SAM, SAM_CARD = Account("sofi", "bank", "checking"), Account("amex", "credit", "credit")
JOINT = Account("wealthfront", "cash", "cash")
OWNERS = {PAT: "Pat", PAT_CARD: "Pat", SAM: "Sam", SAM_CARD: "Sam", JOINT: None}


def _transfer(out: Account, into: Account, day: int, amount: float, category: str, name: str) -> list[Entry]:
    return [
        Entry(out, date(2026, 1, day), -amount, name, category=category, pair=name),
        Entry(into, date(2026, 1, day + 1), amount, name, category=category, pair=name),
    ]


@pytest.fixture
def january(paths) -> Household:
    def on(day: int, account: Account, amount: float, name: str, category: str) -> Entry:
        return Entry(account, date(2026, 1, day), amount, name, merchant=name.title(), category=category)

    return Household(paths, ["Pat", "Sam"], OWNERS, [
        on(2, PAT, 3000, "PAY", "Income"),
        on(2, SAM, 2000, "SALARY", "Income"),
        *_transfer(PAT, JOINT, 3, 1000, "Transfers", "RENT PAT"),
        *_transfer(SAM, JOINT, 3, 600, "Transfers", "RENT SAM"),
        on(5, JOINT, -1200, "RENT", "Housing"),
        on(6, PAT_CARD, -300, "GROCERIES", "Groceries"),
        *_transfer(PAT, PAT_CARD, 20, 300, CARD, "PAT PAYS CARD"),
        on(8, SAM_CARD, -400, "SHOPPING", "Shopping"),
        *_transfer(PAT, SAM_CARD, 21, 400, CARD, "PAT PAYS SAM"),
        *_transfer(SAM, PAT, 22, 150, "Reimbursement", "ZELLE"),  # a pair goes before a category
        on(28, JOINT, 5, "INTEREST", "Interest"),
        on(12, SAM, -80, "DINNER", "Dining"),
        on(13, SAM, 50, "ZELLE FROM FRIEND", "Reimbursement"),
    ])


EXAMPLE = {
    # Income, expenses, left over, received, sent, left over after that, spending by category
    "Pat": (3000, 300, 2700, 150, 1400, 1450, 300),
    "Sam": (2000, 430, 1570, 400, 750, 1220, 480),
    "Shared": (5, 1200, -1195, 1600, 0, 405, 1200),
    "Everyone": (5005, 1930, 3075, 0, 0, 3075, 1980),
    "Pat + shared": (3005, 1500, 1505, 750, 400, 1855, 1500),
    "Sam + shared": (2005, 1630, 375, 1400, 150, 1625, 1680),
}
TOTALS = ("totalIncome", "totalExpenses", "netCashflow", "householdReceived", "householdSent", "netAfterHousehold")


@pytest.mark.parametrize("view", EXAMPLE)
def test_what_each_view_shows(january: Household, view: str) -> None:
    *totals, spending = EXAMPLE[view]
    overview = january.get("/overview", view).json()
    month = january.get("/monthly", view, month="2026-01").json()
    for metrics in (overview["metrics"], month["metrics"]):
        assert [metrics[key] for key in TOTALS] == totals
    assert month["categorySpending"] == sum(row["amount"] for row in january.get("/categories", view).json()) == spending
    assert overview["metrics"]["netAfterHousehold"] == sum(float(row["amount"]) for row in january.exported(view))
    if view == "Everyone":
        assert overview["byPerson"] == [
            {"ownerId": january.people["Pat"], "expenses": 300}, {"ownerId": january.people["Sam"], "expenses": 430},
            {"ownerId": None, "expenses": 1200},
        ]
    else:
        assert overview["byPerson"] == []


def test_a_transfer_names_its_other_side_and_exports_say_which_way_it_went(january: Household) -> None:
    rows = january.get("/transactions", "Pat", householdTransfersOnly="true").json()
    assert {row["description_normalized"]: row["other_account"]["ownerId"] for row in rows["data"]} == {
        "RENT PAT": None, "PAT PAYS SAM": january.people["Sam"], "ZELLE": january.people["Sam"],
    }
    assert january.get("/transactions", householdTransfersOnly="true").json()["total"] == 0
    exported = {row["description_raw"]: row["household_transfer"] for row in january.exported("Pat + shared", net=1)}
    assert "PAT PAYS CARD" not in exported and "RENT PAT" not in exported
    assert {key: value for key, value in exported.items() if value} == {
        "RENT SAM": "received", "PAT PAYS SAM": "sent", "ZELLE": "received",
    }
    assert not any(row["household_transfer"] for row in january.exported("Everyone"))
    today = date.today().isoformat()
    for view, params, name in (
        ("Everyone", {}, f"transactions-{today}.csv"),
        ("Pat", {}, f"transactions-pat-{today}.csv"),
        ("Pat + shared", {"net": 1}, f"transactions-pat-and-shared-without-transfers-{today}.csv"),
        ("Shared", {"format": "json"}, f"transactions-shared-{today}.json"),
    ):
        header = january.get("/export", view, **params).headers["content-disposition"]
        assert header == f'attachment; filename="ledgerlift-{name}"'
    assert '-uncategorized-sam.csv"' in january.get("/review/unresolved/export", "Sam").headers["content-disposition"]


def test_someone_who_is_not_in_the_ledger_is_an_error_everywhere(january: Household) -> None:
    downloads = DOWNLOADS.keys() - {"/rules/export"}  # which is the same for everyone
    for path in (*VIEW_READS, *downloads, "/imports/uncategorized"):
        for person in ("999", "0", "Pat", "", "2,1"):
            response = january.client.get(f"/api{path}", params={"person": person, "shared": "1"})
            assert (response.status_code, response.json()["error"]["code"]) == (404, "unknown_person"), path
    with closing(get_connection(january.paths.db)) as conn, conn:  # with one person, there is nobody to share with
        conn.execute("UPDATE accounts SET owner_id = 1")
        conn.execute("DELETE FROM people WHERE id != 1")
    assert january.client.get("/api/overview?person=shared").status_code == 404


def test_a_bad_filter_keeps_the_person(january: Household) -> None:
    for bad in ({"minAmount": "x"}, {"accounts": "chase/checking"}, {"direction": "up"}):
        assert january.metrics("Pat", **bad) == january.metrics("Pat")


def test_someone_without_accounts_has_nothing(paths) -> None:
    home = Household(paths, ["Pat", "Kim"], {PAT: "Pat"}, [Entry(PAT, date(2026, 1, 1), -5, "X")])
    for path in VIEW_READS:
        home.get(path, "Kim")
    assert not any(home.metrics("Kim").values())
    options = home.get("/filter-options", "Kim").json()
    assert options["accounts"] == [] and options["isEmpty"] is False


# --- Households made at random --------------------------------------------------


NAMES = ["Pat", "Sam", "Kim", "Lee", "Max"]
CATEGORIES = [
    "Groceries", "Dining", "Income", "Reimbursement", "Transfers", CARD, "Uncategorized", None, "Shopping",
]


def _random_household(paths: Paths, seed: int) -> Household:
    rng = random.Random(seed)
    people = NAMES[: seed % 5 + 1]
    owners: dict[Account, str | None] = {}
    for owner in people + ([None] if len(people) > 1 else []):
        for _ in range(rng.choice((0, 1, 2, 3)) if owner else rng.choice((0, 1, 2))):
            bank, name, kind = rng.choice((("chase", "checking", "checking"), ("amex", "credit", "credit")))
            owners[Account(bank, f"{name}-{len(owners)}", kind)] = owner
    if not owners:
        owners[PAT] = people[0]
    accounts, entries = list(owners), []
    for number in range(80):
        shop = rng.randrange(6)
        entries.append(Entry(
            rng.choice(accounts), date(2025, 1, 1) + timedelta(days=rng.randrange(420)),
            rng.choice((-1, -1, 1)) * rng.randint(1, 9999) / 100, f"SHOP {shop}",
            rng.choice((None, f"Shop {shop}")), rng.choice(CATEGORIES),
            rng.choice((None, None, "Internal Sweep")), category_rule=rng.choice((None, "rule")),
            transfer=rng.random() < 0.2,
        ))
    for number in range(25 if len(accounts) > 1 else 0):
        out, into = rng.sample(accounts, 2)
        day, cents = date(2025, 1, 1) + timedelta(days=rng.randrange(420)), rng.randint(1, 9999)
        entries += [
            Entry(out, day, -cents / 100, "PAYMENT", category=rng.choice(CATEGORIES), pair=str(number), transfer=True),
            Entry(into, day + timedelta(days=rng.randrange(6)), (cents + rng.choice((0, 0, 1))) / 100, "PAYMENT",
                  category=rng.choice(CATEGORIES), pair=str(number), transfer=True),
        ]
    return Household(paths, people, owners, entries)


def _amounts(home: Household, view: str) -> Counter:
    """Every total and count that the pages show, except those of transfers between the views."""
    found: Counter = Counter()

    def note(place: str, rows: list[dict], key: str | None, *values: str) -> None:
        for row in rows:
            for value in values:
                found[place, row[key] if key else None, value] += row[value] or 0

    overview = home.get("/overview", view).json()
    net = ("totalIncome", "totalExpenses", "netCashflow", "uncategorizedSpend", "transactionCount")
    note("overview", [overview["metrics"]], None, *net)
    note("cashflow", overview["cashflow"], "month", "income", "expenses", "net")
    note("categories", home.get("/categories", view).json(), "category", "amount", "count")
    merchants = home.get("/merchants", view).json()
    assert merchants["total"] == len(merchants["data"])
    note("merchants", merchants["data"], "merchant", "amount", "count")
    note("transactions", [home.get("/transactions", view).json()], None, "total")
    for month in ("2025-03", "2026-01"):
        details = home.get("/monthly", view, month=month).json()
        note(month, [details], None, "categorySpending", "transactionCount")
        note(month, [details["metrics"]], None, *net)
        note(month, details["categories"], "category", "amount", "count", "comparisonAmount")
        note(month, details["merchants"], "merchant", "amount", "count")
    for metric in ("net", "expenses"):
        calendar = home.get("/calendar", view, metric=metric, year="2025").json()
        months = home.get("/calendar", view, metric=metric, year="2025", month="03", day="2025-03-05").json()
        note(f"year {metric}", calendar["yearSeries"], "year", "value")
        note(f"month {metric}", calendar["monthSeries"], "month", "value")
        note(f"heatmap {metric}", calendar["yearHeatmap"], "date", "value", "txn_count")
        note(f"days {metric}", months["dayHeatmap"], "date", "value", "txn_count")
        note(f"day {metric}", [months["dayTransactions"]], None, "total")
        for series, key in (("dowSeries", "dow"), ("seasonSeries", "season"), ("moySeries", "month")):
            note(f"{series} {metric}", calendar[series], key, "value", "txn_count")
    for account in home.get("/accounts", view).json():
        found["accounts", account["account"]["id"], "income"] += account["total_income"]
        found["accounts", account["account"]["id"], "expenses"] += account["total_expenses"]
        found["accounts", account["account"]["id"], "count"] += account["transaction_count"]
    counts = home.get("/review/counts", view).json()
    note("review", [counts], None, "categorization", "unresolved", "transfers")
    assert counts["categorization"] == home.get("/review/categorization", view).json()["total"]
    assert counts["transfers"] == home.get("/review/transfers", view).json()["unmatched"]["total"]
    groups = home.get("/review/unresolved/groups", view).json()
    assert counts["unresolved"] == groups["transactions"]
    note("groups", groups["data"], "description", "count", "spend")
    note("unresolved", [home.get("/review/unresolved", view).json()], None, "total")
    lines = csv.DictReader(io.StringIO(home.get("/review/unresolved/export", view).text))
    note("groups file", [{**line, "count": int(line["count"])} for line in lines], "description", "count")
    for row in home.get("/coverage", view).json():
        found["coverage", row["account"]["id"], "missing"] += len(row["missing_months"])
        found["coverage", row["account"]["id"], "statements"] += row["statement_count"]
    found["statements", None, "count"] = len(home.get("/statements", view).json())
    for row in home.exported(view):
        found["export", row["transaction_id"], "amount"] += float(row["amount"])
    for row in home.exported(view, net=1):
        if not row["household_transfer"]:
            found["net export", row["transaction_id"], "amount"] += float(row["amount"])
    return found


def _same(first: Counter, second: Counter) -> None:
    different = {key: (first[key], second[key]) for key in first.keys() | second.keys()
                 if first[key] != pytest.approx(second[key], abs=1e-6)}
    assert not different


@pytest.mark.parametrize("seed", range(10))
def test_the_parts_of_a_household_add_up(paths, seed: int) -> None:
    home = _random_household(paths, seed)
    owners = [*home.people, *(["Shared"] if len(home.people) > 1 else [])]
    amounts = {view: _amounts(home, view) for view in owners}
    everyone = _amounts(home, "Everyone")
    total: Counter = Counter()
    for part in amounts.values():
        total.update(part)  # adding counters with + would drop what is negative
    _same(total, everyone)

    metrics = {view: home.metrics(view) for view in owners}
    received, sent = (sum(m[key] for m in metrics.values()) for key in ("householdReceived", "householdSent"))
    pairs = home.metrics("Everyone")["transferPairCount"]
    assert abs(received - sent) <= 0.01 * pairs + 1e-6
    assert home.metrics("Everyone")["householdReceived"] == home.metrics("Everyone")["householdSent"] == 0

    if len(home.people) == 1:
        [name] = home.people
        assert home.metrics(name) == home.metrics("Everyone")
        return
    for name in home.people:
        both = home.metrics(f"{name} + shared")
        for key in ("totalIncome", "totalExpenses", "netCashflow", "netAfterHousehold", "transactionCount"):
            # A pair that cancels in the larger view can have sides that differ by a cent.
            slack = 0.01 * pairs if key == "netAfterHousehold" else 0
            assert abs(both[key] - metrics[name][key] - metrics["Shared"][key]) <= slack + 1e-6, key


@pytest.mark.parametrize("seed", range(1, 5))
def test_filters_never_turn_an_own_transfer_into_household_money(paths, seed: int) -> None:
    home = _random_household(paths, seed)
    for view in ("Pat", "Pat + shared", "Shared"):
        whole = home.metrics(view)
        accounts = [account["id"] for account in home.get("/filter-options", view).json()["accounts"]]
        by_account = [home.metrics(view, accounts=account) for account in accounts]
        days = [(date(2025, 1, 1) + timedelta(days=n * 7)).isoformat() for n in range(62)]
        by_week = [
            home.metrics(view, startDate=start, endDate=(date.fromisoformat(start) + timedelta(days=6)).isoformat())
            for start in days
        ]
        for key in ("householdReceived", "householdSent"):
            for parts in (by_account, by_week):
                assert sum(part[key] for part in parts) == pytest.approx(whole[key], abs=1e-6)


# --- Commands -------------------------------------------------------------------


def _run(*command: str, fails: bool = False) -> str:
    result = CliRunner().invoke(cli, list(command))
    assert (result.exit_code != 0) == fails, result.output
    return result.output


def test_commands_can_show_one_person(january: Household) -> None:
    exports = january.paths.exports
    _run("export")
    everyone = (exports / "canonical_transactions.csv").read_bytes()
    _run("export", "--net", "--person", "pat", "--shared")
    assert (exports / "canonical_transactions.csv").read_bytes() == everyone  # which others may rely on
    assert (exports / "canonical_transactions-pat-and-shared_net.csv").read_bytes() == (
        january.get("/export", "Pat + shared", net=1).content
    )
    assert "sofi/bank" not in _run("coverage", "--person", "Pat")
    assert "chase/checking" in _run("coverage", "--person", "Pat")
    assert "wealthfront/cash" in _run("coverage", "--shared") and "nobody called" in _run("coverage", "--person", "X", fails=True)
    for name in ("Pat", "Sam"):
        _run("unresolved", "categories", "--person", name)
        assert (exports / f"unresolved_categories-{name.lower()}.csv").is_file()
    assert "No transfer pairs" in _run("transfers", "--shared")


# --- Transfers between people, in the running app --------------------------------


def _csv(folder: Path, name: str, rows: list[tuple[date, str, float]]) -> Path:
    from tests.statement_files import amex

    return amex(folder, name, [(day, text, amount) for day, text, amount in rows])


def _add(app: App, person: int, file: Path) -> None:
    response = app.client.post(
        "/api/imports/files", params={"name": file.name, "person": person}, content=file.read_bytes()
    )
    assert response.status_code == 201, response.text
    app.wait()
    app.start()


def _answer(app: App, questions: list[dict], is_transfer: bool, status: int = 200) -> None:
    body = {"is_transfer": is_transfer, "transfers": [
        {"first": q["from"]["transaction_id"], "second": q["to"]["transaction_id"]} for q in questions
    ]}
    response = app.client.post("/api/review/transfers/answers", content=json.dumps(body))
    assert response.status_code == status, response.text
    app.wait()


def _questions(app: App, **view) -> list[dict]:
    questions = app.client.get("/api/review/transfers", params=view).json()["possible"]
    assert app.client.get("/api/review/counts", params=view).json()["possibleTransfers"] == len(questions)
    return questions


def _pairs(app: App) -> set[tuple[str, ...]]:
    with closing(get_connection(app.paths.db)) as conn:
        sides = defaultdict(list)
        for pair, text in conn.execute(
            "SELECT transfer_pair_id, description_raw FROM transactions WHERE transfer_pair_id IS NOT NULL ORDER BY 2"
        ):
            sides[pair].append(text)
    return {tuple(texts) for texts in sides.values()}


@pytest.fixture
def couple(app: App) -> tuple[App, int, int]:
    app.client.patch("/api/people/1", content=json.dumps({"name": "Pat"}))
    app.client.post("/api/people", content=json.dumps({"name": "Sam"}))
    app.wait()
    pat, sam = (person["id"] for person in app.client.get("/api/people").json())
    return app, pat, sam


def test_answers_about_possible_transfers_last(couple, tmp_path: Path) -> None:
    app, pat, sam = couple
    # In these exports a positive amount is money out.
    first = _csv(tmp_path, "pat.csv", [
        (date(2025, 1, 5), "ZELLE TO S", 40), (date(2025, 1, 9), "ZELLE TO BOB", 70), (date(2025, 1, 20), "BOOKS", 15),
    ])
    second = _csv(tmp_path, "sam.csv", [
        (date(2025, 1, 6), "ZELLE FROM P", -40), (date(2025, 1, 9), "REFUND", -70), (date(2025, 1, 20), "BOOKSHOP", -15),
    ])
    _add(app, pat, first)
    _add(app, sam, second)
    questions = _questions(app)
    # Nothing is assumed about a payment to an outsider, and nothing asked about two that don't look like one.
    assert {q["amount"] for q in questions} == {40, 70} and _pairs(app) == set()
    assert len(_questions(app, person=pat)) == len(_questions(app, person=sam)) == 2
    assert _questions(app, person="shared") == []
    before = app.client.get("/api/overview").json()["metrics"]
    _answer(app, [q for q in questions if q["amount"] == 40], True)
    _answer(app, [q for q in questions if q["amount"] == 70], False)
    after = app.client.get("/api/overview").json()["metrics"]
    assert before["totalExpenses"] - after["totalExpenses"] == 40
    expected = {("ZELLE FROM P", "ZELLE TO S")}
    assert _questions(app) == [] and _pairs(app) == expected
    _answer(app, questions, True, status=409)  # a page that was open for long

    app.client.post("/api/reprocess")
    app.wait()
    app.client.post("/api/rules/counterparties", content='{"name": "Vanguard"}')  # updates every category
    app.wait()
    assert _questions(app) == [] and _pairs(app) == expected


def test_an_answer_moves_along_when_a_repeated_purchase_is_merged(couple, tmp_path: Path) -> None:
    from ledgerlift.linking import _merge

    app, pat, sam = couple
    _add(app, pat, _csv(tmp_path, "pat.csv", [
        (date(2025, 1, 5), "ZELLE TO S", 40), (date(2025, 1, 5), "ZELLE TO S AGAIN", 40), (date(2025, 1, 9), "VENMO", 7),
    ]))
    _add(app, sam, _csv(tmp_path, "sam.csv", [(date(2025, 1, 5), "ZELLE FROM P", -40), (date(2025, 1, 9), "CASH APP", -7)]))
    with closing(get_connection(app.paths.db)) as conn:
        ids = {text: key for key, text in conn.execute("SELECT transaction_id, description_raw FROM transactions")}
        with conn:
            for first, second, answer in (("ZELLE TO S", "ZELLE FROM P", 1), ("VENMO", "CASH APP", 0)):
                conn.execute("INSERT INTO transfer_answers VALUES (?, ?, ?)", (*sorted((ids[first], ids[second])), answer))
            _merge(conn, ids["ZELLE TO S AGAIN"], ids["ZELLE TO S"])
            _merge(conn, ids["ZELLE TO S AGAIN"], ids["VENMO"])
        from ledgerlift.pipeline import run_transfer_matching

        run_transfer_matching(conn)
        answers = {(first, second, yes) for first, second, yes in conn.execute("SELECT * FROM transfer_answers")}
    kept = ids["ZELLE TO S AGAIN"]
    assert answers == {
        (*sorted((kept, ids["ZELLE FROM P"])), 1), (*sorted((kept, ids["CASH APP"])), 0),
    }
    assert _pairs(app) == {("ZELLE FROM P", "ZELLE TO S AGAIN")}


def test_yes_to_all_never_uses_a_payment_twice(couple, tmp_path: Path) -> None:
    app, pat, sam = couple
    _add(app, pat, _csv(tmp_path, "pat.csv", [(date(2025, 1, day), f"ZELLE {day}", 25) for day in (3, 5, 7)]))
    _add(app, sam, _csv(tmp_path, "sam.csv", [(date(2025, 1, day), f"RECEIVED {day}", -25) for day in (4, 5)]))
    questions = _questions(app)
    assert len(questions) == 2
    _answer(app, questions, True)
    assert len(_pairs(app)) == 2 and _questions(app) == []


# --- Transfers put together and taken apart by hand -----------------------------


class Texts:
    """An open ledger whose transactions are named by their descriptions."""

    def __init__(self, app: App) -> None:
        self.app = app

    def id(self, text: str) -> str:
        with closing(get_connection(self.app.paths.db)) as conn:
            [(key,)] = conn.execute("SELECT transaction_id FROM transactions WHERE description_raw = ?", (text,))
            return key

    def choices(self, text: str) -> dict[str, tuple[list[str], str | None]]:
        rows = self.app.client.get("/api/review/transfers/choices", params={"transaction": self.id(text)}).json()
        return {row["account"]["name"]: ([side["description"] for side in row["payments"]], row["reason"]) for row in rows}

    def say(self, first: str, second: str, is_transfer: bool, status: int = 200) -> None:
        sides = [{"from": {"transaction_id": self.id(first)}, "to": {"transaction_id": self.id(second)}}]
        _answer(self.app, sides, is_transfer, status)

    def money(self, **view) -> tuple[float, ...]:
        metrics = self.app.client.get("/api/overview", params=view).json()["metrics"]
        return tuple(round(metrics[key], 2) for key in ("totalIncome", "totalExpenses", "householdReceived", "householdSent"))

    def refresh_all(self) -> None:
        self.app.client.post("/api/rules/counterparties", content=json.dumps({"name": "Vanguard"}))
        self.app.wait()


def _entries(*rows: tuple[Account, int, float, str]) -> list[Entry]:
    return [Entry(account, date(2026, 1, 1) + timedelta(days=day - 1), amount, text) for account, day, amount, text in rows]


@pytest.fixture
def open_ledger(paths, start_app):
    clients = []

    def start(people: list[str], entries: list[Entry]) -> tuple[Texts, dict[str, int]]:
        owners = {account: owner if owner in (*people, None) else people[0] for account, owner in OWNERS.items()}
        home = Household(paths, people, owners, entries)
        client = start_app().__enter__()
        clients.append(client)
        texts = Texts(App(paths, client))
        texts.refresh_all()
        return texts, home.people

    yield start
    for client in clients:
        client.__exit__(None, None, None)


BY_HAND = [
    (PAT, 1, -300, "RENT SHARE"), (PAT, 2, -80, "OWN MOVE"), (PAT, 3, -55, "GIFT"), (PAT, 4, -20, "LUNCH"),
    (PAT_CARD, 12, 80, "OWN ARRIVAL"), (SAM, 30, 300.01, "FROM P"), (SAM, 45, 300, "FROM P LATER"),
    (SAM, 75, 300, "FROM P TOO LATE"), (SAM, 5, -300, "SAME WAY"), (JOINT, 5, 55, "TOP UP"), (PAT, 6, 300, "SAME ACCOUNT"),
]


def test_a_transfer_can_be_put_together_by_hand(open_ledger) -> None:
    texts, people = open_ledger(["Pat", "Sam"], _entries(*BY_HAND))
    pat, sam = {"person": people["Pat"]}, {"person": people["Sam"]}
    # A cent apart is close enough. The nearest comes first, and more than 60 days is too far.
    assert texts.choices("RENT SHARE") == {
        "SoFi Bank Account": (["FROM P", "FROM P LATER"], None), "Chase Credit Card": ([], None),
        "Wealthfront Cash Account": ([], None),
    }
    assert texts.choices("LUNCH")["SoFi Bank Account"] == ([], None)
    assert texts.choices("FROM P TOO LATE")["Chase Credit Card"] == ([], "statement")  # it has none for March

    everyone, of_pat, of_sam = texts.money(), texts.money(**pat), texts.money(**sam)
    texts.say("RENT SHARE", "FROM P LATER", True)
    assert _pairs(texts.app) == {("FROM P LATER", "RENT SHARE")}
    assert texts.money() == (everyone[0] - 300, everyone[1] - 300, 0, 0)
    assert texts.money(**pat) == (of_pat[0], of_pat[1] - 300, 0, 300)
    assert texts.money(**sam) == (of_sam[0] - 300, of_sam[1], 300, 0)

    texts.say("GIFT", "TOP UP", True)  # with Shared
    assert texts.money(person="shared")[2:] == (55, 0) and texts.money(**pat)[2:] == (0, 355)
    before = texts.money(**pat)
    texts.say("OWN MOVE", "OWN ARRIVAL", True)  # between one's own accounts, ten days apart
    assert texts.money(**pat) == (before[0] - 80, before[1] - 80, 0, 355)

    for first, second in (
        ("LUNCH", "FROM P"), ("RENT SHARE", "FROM P"), ("SAME WAY", "OWN MOVE"), ("SAME ACCOUNT", "LUNCH"),
        ("SAME WAY", "FROM P"), ("GIFT", "TOP UP"), ("SAME ACCOUNT", "FROM P"),
    ):
        texts.say(first, second, True, status=409)
    assert texts.choices("SAME WAY")["Chase Checking"] == (["SAME ACCOUNT"], None)
    texts.refresh_all()
    assert len(_pairs(texts.app)) == 3
    assert texts.app.client.get(
        "/api/review/transfers/choices", params={"transaction": texts.id("GIFT")}
    ).status_code == 409


def test_a_transfer_too_far_apart_is_refused(open_ledger) -> None:
    texts, _ = open_ledger(["Pat", "Sam"], _entries(*BY_HAND))
    texts.say("RENT SHARE", "FROM P TOO LATE", True, status=409)
    assert _pairs(texts.app) == set()


def test_one_person_can_put_transfers_together_and_take_them_apart(open_ledger) -> None:
    texts, _ = open_ledger(["Pat"], _entries(*BY_HAND))
    before = texts.money()
    texts.say("OWN MOVE", "OWN ARRIVAL", True)
    assert texts.money() == (before[0] - 80, before[1] - 80, 0, 0)
    assert texts.choices("RENT SHARE")["SoFi Bank Account"][0] == ["FROM P", "FROM P LATER"]
    texts.say("OWN MOVE", "OWN ARRIVAL", False)
    assert texts.money() == before and _questions(texts.app) == []


def test_an_undone_transfer_stays_apart_until_it_is_put_together_again(open_ledger) -> None:
    texts, people = open_ledger(["Pat", "Sam"], _entries(
        (PAT, 3, -400, "ONLINE TRANSFER TO SAVINGS"), (SAM, 3, 400, "ONLINE TRANSFER FROM CHECKING"),
        (JOINT, 5, 400, "ONLINE TRANSFER FROM BANK"),
    ))
    first, second = "ONLINE TRANSFER TO SAVINGS", "ONLINE TRANSFER FROM CHECKING"
    assert _pairs(texts.app) == {(second, first)}
    [row] = texts.app.client.get("/api/review/transfers").json()["pairs"]
    assert {row["transaction1"], row["transaction2"]} == {texts.id(first), texts.id(second)}
    listed = texts.app.client.get("/api/transactions", params={"person": people["Pat"]}).json()["data"]
    assert [row["other_transaction_id"] for row in listed] == [texts.id(second)]
    assert texts.choices("ONLINE TRANSFER FROM BANK")["Chase Checking"] == ([], "taken")

    texts.say(first, second, False)
    freed = {("ONLINE TRANSFER FROM BANK", first)}  # the next best by the usual rules
    assert _pairs(texts.app) == freed
    texts.refresh_all()
    assert _pairs(texts.app) == freed
    texts.say(first, second, True, status=409)  # it belongs to the other one now
    texts.say(first, "ONLINE TRANSFER FROM BANK", False)
    assert _pairs(texts.app) == set() and _questions(texts.app) == []
    apart = texts.money()
    texts.say(first, second, True)
    assert _pairs(texts.app) == {(second, first)} and texts.money() == (apart[0] - 400, apart[1] - 400, 0, 0)


@pytest.fixture
def named(couple, tmp_path: Path) -> tuple[Texts, int, int]:
    """One payment that is matched by a name, and one that the user confirmed."""
    app, pat, sam = couple
    for person, name in ((pat, "PAT LEE"), (sam, "SAM RIVERA")):
        app.client.patch(f"/api/people/{person}", content=json.dumps({"statement_names": [name]}))
    _add(app, pat, _csv(tmp_path, "pat.csv", [
        (date(2025, 1, 5), "SENT TO SAM RIVERA", 40), (date(2025, 1, 9), "VENMO OUT", 70), (date(2025, 1, 12), "BOOKS", 15),
    ]))
    _add(app, sam, _csv(tmp_path, "sam.csv", [
        (date(2025, 1, 6), "RECEIVED FROM PAT LEE", -40), (date(2025, 1, 9), "VENMO IN", -70), (date(2025, 1, 12), "PENS", 3),
    ]))
    texts = Texts(app)
    texts.say("VENMO OUT", "VENMO IN", True)
    assert _pairs(app) == {NAMED, CONFIRMED}
    return texts, pat, sam


NAMED, CONFIRMED = ("RECEIVED FROM PAT LEE", "SENT TO SAM RIVERA"), ("VENMO IN", "VENMO OUT")


def _answers(app: App) -> list[int]:
    with closing(get_connection(app.paths.db)) as conn:
        return [yes for (yes,) in conn.execute("SELECT is_transfer FROM transfer_answers ORDER BY 1")]


def test_undoing_lasts_when_everything_is_read_again(named) -> None:
    texts, _, _ = named
    together = texts.money()
    texts.say(*NAMED, False)
    texts.say(*CONFIRMED, False)
    assert texts.money() == (together[0] + 110, together[1] + 110, 0, 0)
    texts.app.client.post("/api/reprocess")
    texts.app.wait()
    texts.refresh_all()
    assert _pairs(texts.app) == set() and _questions(texts.app) == []
    texts.say(*NAMED, True)
    texts.say(*CONFIRMED, True)
    assert _pairs(texts.app) == {NAMED, CONFIRMED} and texts.money() == together


def _give(app: App, slug_owner: int, owner: int | None) -> None:
    accounts = [row for row in app.client.get("/api/rules/accounts").json()["accounts"] if row["ownerId"] == slug_owner]
    body = {"accounts": [{"id": row["id"], "owner_id": owner} for row in accounts]}
    assert app.client.put("/api/people/owners", content=json.dumps(body)).status_code == 200
    app.wait()


def test_a_new_owner_keeps_pairs_that_were_matched_by_a_name(named) -> None:
    texts, pat, sam = named
    _give(texts.app, sam, None)  # a name also counts towards shared accounts, so nothing has to be saved
    assert _pairs(texts.app) == {NAMED, CONFIRMED} and _answers(texts.app) == [1]
    _give(texts.app, pat, sam)  # now PAT LEE owns neither side
    assert _pairs(texts.app) == {NAMED, CONFIRMED}
    texts.refresh_all()
    assert _pairs(texts.app) == {NAMED, CONFIRMED}


def test_removing_a_person_keeps_pairs_that_were_matched_by_a_name(named) -> None:
    texts, _, sam = named
    assert texts.app.client.delete(f"/api/people/{sam}").status_code == 200
    texts.app.wait()
    assert _pairs(texts.app) == {NAMED, CONFIRMED} and _answers(texts.app) == [1, 1]


def test_a_new_owner_never_brings_back_what_was_undone(named) -> None:
    texts, pat, sam = named
    texts.say(*NAMED, False)
    _give(texts.app, sam, None)
    assert texts.app.client.delete(f"/api/people/{sam}").status_code == 200
    texts.app.wait()
    assert _pairs(texts.app) == {CONFIRMED} and _answers(texts.app) == [0, 1]
