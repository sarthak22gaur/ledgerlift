"""The databases and calls that the TypeScript results were recorded for."""

from __future__ import annotations

import itertools
import json
import sqlite3
from collections.abc import Callable, Iterable
from contextlib import closing
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from ledgerlift.accounts import account_of_folder
from ledgerlift.demo import (
    AMEX_CARD,
    CASH,
    CHASE_CARD,
    CHECKING,
    Account,
    Entry,
    build_ledger,
    household,
)
from ledgerlift.migrations import create_schema

TODAY = "2025-03-15"

Call = dict[str, Any]


@dataclass(frozen=True)
class Scenario:
    build: Callable[[Path], None]
    calls: Callable[[], list[Call]]


def call(fn: str, *args: Any) -> Call:
    return {"fn": fn, "args": list(args)}


# --- Filters --------------------------------------------------------------------

FILTERS: list[dict[str, Any]] = [
    {},
    {"startDate": "2025-01-10"},
    {"endDate": "2024-12-31"},
    {"startDate": "2025-01-01", "endDate": "2025-01-31"},
    {"startDate": "2025-02-14", "endDate": "2025-02-14"},
    {"institutions": ["chase"]},
    {"institutions": ["amex", "wealthfront"]},
    {"accounts": [2, 3]},
    {"institutions": ["chase"], "accounts": [2, 3, 4]},
    {"categories": ["Groceries"]},
    {"categories": ["Reimbursement", "Transfers", "Credit Card Payment"]},
    {"merchants": ["Costco", "Blue Door Cafe"]},
    {"direction": "debit"},
    {"direction": "credit"},
    {"minAmount": 50},
    {"maxAmount": 49.99},
    {"minAmount": 0, "maxAmount": 400},
    {"search": "costco"},
    {"search": "CAFE"},
    {"search": "É"},
    {"search": "50%_off"},
    {"search": "o'"},
    {"uncategorizedOnly": True},
    {"transferCandidatesOnly": True},
    {"institutions": ["absent"]},
    {"institutions": [], "categories": []},
    {
        "startDate": "2024-12-01", "endDate": "2025-02-28", "institutions": ["chase", "amex"],
        "direction": "debit", "minAmount": 5, "maxAmount": 500, "search": "a",
    },
]
KEY_FILTERS = [FILTERS[i] for i in (0, 3, 5, 12, 26)]

TRANSACTION_SORTS = (
    "transaction_date", "posted_date", "amount", "description_normalized", "merchant_normalized",
    "category_normalized", "institution", "account", "amount; DROP TABLE transactions",
)
MERCHANT_SORTS = ("merchant", "amount", "count", "category", "nonsense")
METRICS = ("expenses", "net")


def read_calls(months: tuple[str | None, ...], page_size: int = 50) -> list[Call]:
    """Every read function over every filter, plus sorts, pages, months and dates."""
    calls = [call("getFilterOptions"), call("getDateRange"), call("getTransactionById", "absent")]
    for filters in FILTERS:
        for fn in (
            "getOverviewMetrics", "getCashflowSeries", "getCategoryBreakdown", "getTopMerchants",
            "getAccountSummary", "getTransferPairs",
        ):
            calls.append(call(fn, filters))
        for metric in METRICS:
            for fn in (
                "getCalendarYearSeries", "getDayOfWeekSeries", "getSeasonSeries", "getMonthOfYearSeries",
            ):
                calls.append(call(fn, filters, metric))
            calls.append(call("getCalendarMonthSeries", filters, metric, "2025"))
            calls.append(call("getCalendarDayHeatmap", filters, metric, "2025", "02"))
        calls.append(call("getMonthlyOverview", None, filters, TODAY))
        calls.append(call("walkTransactions", filters, page_size, "transaction_date", "desc"))
        calls.append(call("walkMerchants", filters, page_size, "amount", "desc"))
        calls.append(call("walkUnresolved", filters, page_size))
        calls.append(call("walkTransferCandidates", filters, page_size))
        calls.append(call("walkCategorizationReview", filters, page_size))
        calls.append(call("getCategoryDetails", "Groceries", filters))
        calls.append(call("getMerchantDetails", "Costco", filters))
    for filters in KEY_FILTERS:
        calls.append(call("getTopMerchants", filters, 3))
        for metric, year in itertools.product(METRICS, ("2024", "2025", "1999")):
            calls.append(call("getCalendarYearHeatmap", filters, metric, year))
            calls.append(call("getCalendarMonthSeries", filters, metric, year))
            calls.append(call("getCalendarDayHeatmap", filters, metric, year, "12"))
        for month, today in itertools.product(months, (TODAY, "2025-02-03", "2026-01-31")):
            calls.append(call("getMonthlyOverview", month, filters, today))
    for sort, direction in itertools.product(TRANSACTION_SORTS, ("asc", "desc")):
        calls.append(call("walkTransactions", {}, page_size, sort, direction))
    for sort, direction in itertools.product(MERCHANT_SORTS, ("asc", "desc")):
        calls.append(call("walkMerchants", {}, page_size, sort, direction))
    for fn in ("walkUnresolved", "walkTransferCandidates", "walkCategorizationReview"):
        calls.append(call(fn, {}, 3))
    calls.append(call("walkTransactions", FILTERS[3], 7, "amount", "asc"))
    calls.append(call("walkMerchants", {}, 2, "count", "desc"))
    return calls


MONTHS = (None, "2025-02", "2025-01", "2024-12", "2025-13", "2030-06")


# --- Databases ------------------------------------------------------------------


def _day(month: int, day: int, year: int = 2025) -> date:
    return date(year, month, day)


# The filters above name accounts by ID, so these get the same ones in every ledger.
ACCOUNT_IDS = {CHECKING: 1, CHASE_CARD: 2, AMEX_CARD: 3, CASH: 4}


def _build(db: Path, entries: Iterable[Entry]) -> None:
    with closing(sqlite3.connect(db)) as conn, conn:
        create_schema(conn)
        for account, account_id in ACCOUNT_IDS.items():
            assert account_of_folder(conn, account.institution, account.name).id == account_id
    build_ledger(db, entries)


def _ledger(*entries: Entry) -> Callable[[Path], None]:
    return lambda db: _build(db, entries)


def _groceries(account: Account, day: date, amount: float, **extra: Any) -> Entry:
    values = {
        "merchant": "Costco", "category": "Groceries", "merchant_rule": "costco", "category_rule": "costco",
    }
    return Entry(account, day, amount, "COSTCO WHSE", **{**values, **extra})


def _month_so_far(db: Path) -> None:
    """Only the first days of one month are imported."""
    _build(db, [e for e in household(date(2025, 2, 1), 1) if e.day.day <= 17])


REIMBURSEMENTS = _ledger(
    Entry(CHECKING, _day(1, 5), -120.0, "DINNER FOR FOUR", "Noodle House", "Dining"),
    Entry(CHECKING, _day(1, 7), 90.0, "ZELLE FROM FRIEND", "Friend", "Reimbursement"),
    Entry(CHECKING, _day(1, 9), -35.5, "ZELLE TO ROOMMATE", "Roommate", "Reimbursement"),
    Entry(CHECKING, _day(2, 2), 400.0, "ZELLE FROM ROOMMATE", "Roommate", "Reimbursement"),
    Entry(CHECKING, _day(2, 3), -60.25, "COSTCO WHSE", "Costco", "Groceries"),
    Entry(CHASE_CARD, _day(2, 3), 12.0, "CARD REFUND SPLIT", "Friend", "Reimbursement", pair="lone"),
    Entry(CHASE_CARD, _day(2, 14), 20.0, "STORE REFUND", "Target", "Shopping"),
)

TRANSFERS = _ledger(
    Entry(CHECKING, _day(1, 10), -500.0, "AMEX AUTOPAY", "Card Payment", "Credit Card Payment",
          pair="card", payment=True),
    Entry(AMEX_CARD, _day(1, 12), 500.0, "AUTOPAY PAYMENT", "Card Payment", "Credit Card Payment",
          pair="card", payment=True),
    Entry(CHECKING, _day(1, 15), -250.0, "TO SAVINGS", "Wealthfront", "Transfers", "Bank Transfer",
          pair="savings", transfer=True),
    Entry(CASH, _day(1, 15), 250.0, "FROM CHECKING", "Wealthfront", "Transfers", "Bank Transfer",
          pair="savings", transfer=True),
    # A card without statements, and a card payment without a bank account.
    Entry(CHECKING, _day(1, 20), -310.0, "OTHER CARD PAYMENT", "Card Payment", "Credit Card Payment",
          payment=True),
    Entry(CHASE_CARD, _day(1, 21), 75.0, "PAYMENT THANK YOU", "Card Payment", "Credit Card Payment",
          payment=True),
    Entry(CASH, _day(1, 22), -1000.0, "SWEEP OUT", "Wealthfront", "Transfers", "Internal Sweep"),
    Entry(CASH, _day(2, 2), 640.0, "SWEEP IN", "Wealthfront", None, "Internal Sweep"),
    Entry(CHECKING, _day(2, 14), -80.0, "ZELLE TO FRIEND", "Friend", "Transfers", transfer=True),
    # Groups that are not two sides of one transfer.
    Entry(CHECKING, _day(2, 5), -45.0, "HALF A PAIR", "Friend", "Transfers", pair="half", transfer=True),
    Entry(CHECKING, _day(2, 6), -10.0, "TRIPLE A", "Friend", "Transfers", pair="triple", transfer=True),
    Entry(CASH, _day(2, 7), 10.0, "TRIPLE B", "Friend", "Transfers", pair="triple", transfer=True),
    Entry(AMEX_CARD, _day(2, 8), 10.0, "TRIPLE C", "Friend", "Transfers", pair="triple", transfer=True),
    _groceries(AMEX_CARD, _day(2, 9), -88.8),
)

UNRESOLVED = _ledger(
    Entry(CHECKING, _day(1, 3), -15.0, "KIOSK 0417", None, None, confidence=None),
    Entry(CHECKING, _day(1, 4), 22.0, "UNKNOWN CREDIT", None, None, confidence=None),
    Entry(CHECKING, _day(1, 5), -9.0, "KIOSK 0418", "Kiosk", "Uncategorized", confidence=0.0),
    Entry(CHASE_CARD, _day(2, 5), -19.0, "KIOSK 0418", "Kiosk", None, confidence=None),
    Entry(CHASE_CARD, _day(2, 5), -4.0, "KIOSK 0419", "Kiosk", None, confidence=None),
    Entry(CHASE_CARD, _day(2, 14), -6.0, "50%_OFF SALE", "Discount % Store", "Shopping"),
    Entry(CHASE_CARD, _day(2, 15), -6.5, "505 OFFICE", "Office", "Shopping"),
    Entry(CHASE_CARD, _day(2, 16), -5.25, "CAFÉ ÉTOILE", "Café Étoile", "Dining"),
    Entry(CHASE_CARD, _day(2, 17), -7.0, "O'BRIEN\"S <PUB> \\ 日本", "O'Brien\"s", "Dining & Drinks"),
    Entry(CHASE_CARD, _day(2, 18), 0.0, "ZERO ADJUSTMENT", "Kiosk", "Fees"),
    Entry(CHASE_CARD, _day(2, 19), -3.0, "NO MERCHANT NAME", None, "Dining"),
)

CURRENCIES = _ledger(
    # Enough comparable purchases in each currency to have a usual amount.
    *[_groceries(CHASE_CARD, _day(1, d), -20.0 - d, currency=c) for c in ("USD", "EUR") for d in range(1, 8)],
    _groceries(CHASE_CARD, _day(2, 3), -400.0),
    _groceries(CHASE_CARD, _day(2, 3), -400.0, currency="EUR"),
    _groceries(CHASE_CARD, _day(2, 4), -90.0, currency="JPY"),
    *[Entry(AMEX_CARD, _day(1, d), -10.0, "LUNCH", f"Place {d}", "Dining", merchant_rule="m",
            category_rule="dining", currency="EUR") for d in range(1, 12)],
    Entry(AMEX_CARD, _day(2, 11), -50.0, "BANQUET", "Hall", "Dining", merchant_rule="m",
          category_rule="dining", currency="EUR"),
    Entry(AMEX_CARD, _day(2, 12), -49.99, "BANQUET", "Hall", "Dining", merchant_rule="m",
          category_rule="dining", currency="EUR"),
    # One comparable purchase too few to call the large one unusual, by category and by merchant.
    *[Entry(AMEX_CARD, _day(1, d), -2.0, "FEE", f"Fee {d}", "Fees", currency="EUR") for d in range(1, 10)],
    Entry(AMEX_CARD, _day(1, 11), -200.0, "LARGE FEE", "Fee 11", "Fees", currency="EUR"),
    *[Entry(AMEX_CARD, _day(1, d), -2.0, "BUS", "Bus", "Transportation", currency="EUR") for d in range(1, 5)],
    Entry(AMEX_CARD, _day(1, 6), -200.0, "BUS PASS", "Bus", "Transportation", currency="EUR"),
    Entry(AMEX_CARD, _day(2, 13), -8.0, "GUESS", "Guess", "Dining", category_rule="fuzzy:x", currency="EUR"),
    Entry(CHECKING, _day(2, 13), 30.0, "INTEREST", "Bank", "Interest", category_rule="type:interest",
          confidence=0.7, currency="EUR"),
)

TIES = _ledger(
    *[
        Entry(account, _day(2, 14), -25.0, f"SAME DAY {n}", merchant, category, category_rule="fuzzy:y",
              confidence=0.5)
        for n, (account, (merchant, category)) in enumerate(itertools.product(
            (CHECKING, CHASE_CARD, AMEX_CARD),
            (("Alpha", "Dining"), ("beta", "groceries"), ("Gamma", "Shopping"), ("delta", "Fees")),
        ))
    ],
    # Equal pairs, and equal totals in the months before.
    *[
        Entry(account, _day(2, 20), amount, "SWAP", "Swap", "Transfers", pair=f"swap-{n}", transfer=True)
        for n in range(3)
        for account, amount in ((CHECKING, -5.0), (CASH, 5.0))
    ],
    *[Entry(CHECKING, _day(1, 14), -25.0, f"EARLIER {c}", c.title(), c) for c in ("Dining", "groceries", "Fees")],
    *[Entry(CHECKING, _day(2, 21), -1.0, "MAYBE TRANSFER", "Swap", "Transfers", transfer=True) for _ in range(4)],
)


# --- Rules ----------------------------------------------------------------------


def _build_rules(db: Path) -> None:
    _build(db, household(date(2025, 1, 1), 2))
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.executemany(
            "INSERT INTO merchant_rules (id, priority, match_type, match_pattern, canonical_merchant, "
            "category, subcategory, source) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("costco", 100, "contains", "costco", "Costco", "Groceries", None, "base"),
                ("netflix", 100, "regex", "^netflix", "Netflix", "Subscriptions", "Streaming", "base"),
                ("kiosk", 100, "prefix", "kiosk", "Kiosk", None, None, "user"),
                ("costco", 200, "exact", "costco", "Costco Gas", "", "", "user"),
            ],
        )
        conn.executemany(
            "INSERT INTO category_rules (id, priority, when_merchant_normalized, when_description_regex, "
            "when_transaction_type, when_direction, when_institution, when_account_id, assign_category, "
            "assign_subcategory, assign_confidence, source) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("list", 50, '["Costco", "Target"]', None, '["purchase"]', "debit", "amex", ACCOUNT_IDS[AMEX_CARD],
                 "Groceries", "Bulk", 0.85, "base"),
                ("not-a-list", 50, "Costco", "gas", '"purchase"', None, None, None, "Gas", None, None, "base"),
                ("plain", 60, None, "(?i)rent", None, None, None, None, "Housing", None, 1, "user"),
            ],
        )
        for table in ("merchant_overrides", "category_overrides"):
            conn.executemany(
                f"INSERT INTO {table} (id, pattern, transaction_id, merchant, category, subcategory) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                [
                    ("zz-pattern", "NETFLIX", None, None, "Entertainment", None),
                    ("exact", None, "absent-transaction", "Renamed", None, "Sub"),
                    (None, "NO ID", None, "Nameless", "Other", None),
                ],
            )
        conn.executemany("INSERT INTO internal_counterparties (name) VALUES (?)", [("Wealthfront",), ("Ally",)])
        conn.execute("INSERT INTO pipeline_meta (key, value) VALUES ('enrichment_dirty', '0')")


LISTS = (
    "listMerchantRules", "listCategoryRules", "listMerchantOverrides", "listCategoryOverrides",
    "listAccounts", "listCounterparties",
)

_MERCHANT = {
    "id": "new", "priority": 150, "match": {"type": "regex", "pattern": "(?<=foo)bar"},
    "canonical_merchant": "New Place",
}
_CATEGORY = {
    "id": "new", "priority": 70,
    "when": {"merchant_normalized": ["Café \"X\"", "日本"], "transaction_type": [], "direction": "debit"},
    "assign": {"category": "Dining", "confidence": 1},
}
_OVERRIDE = {"id": "new", "pattern": "(?i)costco", "category": "Shopping"}
_ACCOUNT = {"institution": "sofi", "account": "bank", "last4": "0003", "opened_date": "2024-05-01"}


def _without(body: dict[str, Any], key: str) -> dict[str, Any]:
    return {k: v for k, v in body.items() if k != key}


# Each path with bodies to post, valid and invalid, and queries to delete with.
_CHANGES: list[tuple[str, list[Any], list[str]]] = [
    (
        "merchants",
        [
            _MERCHANT,
            {**_MERCHANT, "category": "Dining", "subcategory": "", "unknown": 1},
            {**_MERCHANT, "rule_id": 3, "id": "kiosk-2", "priority": 5.0},
            {**_MERCHANT, "rule_id": 1, "id": "built-in rules can't be changed"},
            {**_MERCHANT, "rule_id": 9999},
            {**_MERCHANT, "match": {"type": "regex", "pattern": "(unclosed"}},
            *[_without(_MERCHANT, key) for key in _MERCHANT],
            {**_MERCHANT, "id": ""}, {**_MERCHANT, "id": 5}, {**_MERCHANT, "category": None},
            {**_MERCHANT, "priority": 1.5}, {**_MERCHANT, "priority": "10"}, {**_MERCHANT, "priority": True},
            {**_MERCHANT, "priority": 2**53}, {**_MERCHANT, "rule_id": None},
            {**_MERCHANT, "match": {"type": "glob", "pattern": "x"}},
            {**_MERCHANT, "match": {"type": "exact", "pattern": ""}}, {**_MERCHANT, "canonical_merchant": ""},
            [], "text", None,
        ],
        ["rule_id=3", "rule_id=1", "rule_id=9999", "rule_id=4abc", "rule_id=", "rule_id=abc", ""],
    ),
    (
        "categories",
        [
            _CATEGORY,
            {**_CATEGORY, "when": {}},
            {**_CATEGORY, "rule_id": 3, "when": {
                "description_regex": "rent", "institution": "chase", "account_id": 1}},
            {**_CATEGORY, "assign": {"category": "Dining", "subcategory": "Bar", "confidence": 0.25}},
            *[_without(_CATEGORY, key) for key in _CATEGORY],
            {**_CATEGORY, "assign": {"category": ""}}, {**_CATEGORY, "assign": {}},
            {**_CATEGORY, "assign": {"category": "X", "confidence": 1.01}},
            {**_CATEGORY, "assign": {"category": "X", "confidence": "0.5"}},
            {**_CATEGORY, "when": {"direction": "sideways"}}, {**_CATEGORY, "when": {"direction": None}},
            {**_CATEGORY, "when": {"merchant_normalized": "Costco"}},
            {**_CATEGORY, "when": {"merchant_normalized": [1]}},
        ],
        ["rule_id=3", "rule_id=2", "rule_id=-1", "rule_id=x", ""],
    ),
    *[
        (
            path,
            [
                _OVERRIDE,
                {**_OVERRIDE, "category": "Changed", "subcategory": "Sub"},
                {"id": "zz-pattern", "transaction_id": "t1", "merchant": "Exact"},
                {"id": "blank", "pattern": "", "merchant": ""},
                {"id": "x", "category": "No target"}, {"id": "x", "pattern": "no change"},
                {"pattern": "a", "category": "b"}, {**_OVERRIDE, "id": ""}, {**_OVERRIDE, "pattern": None},
            ],
            ["id=exact", "id=absent", "id=new&id=blank", "id=", ""],
        )
        for path in ("merchant-overrides", "category-overrides")
    ],
    (
        "accounts",
        [
            _ACCOUNT, {**_ACCOUNT, "opened_date": "2024-06-01", "closed_date": "2025-01-01"},
            _without(_ACCOUNT, "opened_date"), _without(_ACCOUNT, "last4"), _without(_ACCOUNT, "last4"),
            _without(_ACCOUNT, "institution"), _without(_ACCOUNT, "account"), {**_ACCOUNT, "account": ""},
            {**_ACCOUNT, "last4": 3}, {**_ACCOUNT, "last4": None},
        ],
        ["institution=chase&account=credit&last4=0002", "institution=sofi&account=bank",
         "institution=chase&account=checking", "institution=chase", "account=credit", ""],
    ),
    (
        "counterparties",
        [{"name": "Vanguard"}, {"name": "Ally"}, {"name": "Émile & Co"}, {"name": ""}, {"name": 1}, {}],
        ["name=Ally", "name=%C3%89mile+%26+Co", "name=absent", "name=", ""],
    ),
]


def rule_calls() -> list[Call]:
    calls = [call(fn) for fn in LISTS]
    for path, param, values in (
        ("merchants", "rule_label", ("costco", "absent")),
        ("categories", "rule_label", ("netflix", "absent")),
        ("merchant-overrides", "id", ("exact",)),
        ("category-overrides", "id", ("exact",)),
    ):
        calls.extend(call("request", "GET", f"/api/rules/{path}/impact?{param}={v}", None) for v in values)
        calls.append(call("request", "GET", f"/api/rules/{path}/impact", None))
    for path, bodies, queries in _CHANGES:
        url = f"/api/rules/{path}"
        requests = [("POST", url, json.dumps(body)) for body in bodies]
        requests.append(("POST", url, "{not json"))
        requests.extend(("DELETE", f"{url}?{query}", None) for query in queries)
        for request in requests:
            calls.append(call("request", *request))
            calls.append(call("ruleTables"))
    calls.extend(call(fn) for fn in LISTS)
    return calls


# Overrides that were saved but not applied yet hide a transaction from review.
def _build_review(db: Path) -> None:
    _build(db, household(date(2025, 1, 1), 2))
    with closing(sqlite3.connect(db)) as conn, conn:
        exact = conn.execute(
            "SELECT transaction_id FROM transactions WHERE merchant_normalized = 'Costco' "
            "ORDER BY transaction_id LIMIT 1"
        ).fetchone()[0]
        for table, rows in {
            "category_overrides": [
                ("exact", None, exact, None, "Groceries"),
                ("pattern", "(?i)^amazon mktpl [1-4]", None, None, "Shopping"),
                ("broken", "(unclosed", None, None, "Shopping"),
                ("id-wins", "TARGET", "absent", None, "Shopping"),
            ],
            "merchant_overrides": [
                ("no-category", "INTEREST", None, "Bank", None),
                ("with-category", "interest payment$", None, "Bank", "Interest"),
            ],
        }.items():
            conn.executemany(
                f"INSERT INTO {table} (id, pattern, transaction_id, merchant, category) VALUES (?, ?, ?, ?, ?)",
                rows,
            )


def review_calls() -> list[Call]:
    return [call("walkCategorizationReview", filters, size) for filters in FILTERS for size in (4, 50)]


def _purchase(day: date, amount: float, merchant: str, category: str, **extra: Any) -> Entry:
    return Entry(CHASE_CARD, day, amount, merchant.upper(), merchant, category, **extra)


EDGE_CASES = (
    # The bank's own text and the cleaned-up description have no words in common.
    Entry(CHASE_CARD, _day(1, 3), -12.0, "CORNER BAKERY", "Crumb", "Dining", confidence=0.5,
          raw_description="SQ *CRNR 0042"),
    Entry(CHASE_CARD, _day(1, 4), -13.0, "NOODLE BAR", "Noodle", "Dining", confidence=0.5,
          raw_description="TST* 0088"),
    # An applied override settles the category, however weak it looks.
    _purchase(_day(1, 5), -14.0, "Settled", "Fees", confidence=0.5,
              merchant_rule="override:renamed", category_rule="override:manual"),
    # On a card these are neither income nor spending. On a bank account they are.
    Entry(AMEX_CARD, _day(1, 6), 75.0, "CREDIT MOVED IN", "Friend", "Transfers"),
    Entry(AMEX_CARD, _day(1, 7), -60.0, "BALANCE MOVED OUT", "Friend", "Transfers"),
    Entry(CHECKING, _day(1, 7), 35.0, "FROM FRIEND", "Friend", "Transfers"),
    # Sides that differ by a fee, with only one of them known to be a card payment.
    Entry(CHECKING, _day(1, 8), -100.0, "PAID", "Card", "Credit Card Payment", pair="from", payment=True),
    Entry(AMEX_CARD, _day(1, 9), 97.0, "RECEIVED", "Card", "Credit Card Payment", pair="from"),
    Entry(CHECKING, _day(1, 10), -200.0, "PAID", "Card", "Credit Card Payment", pair="to"),
    Entry(AMEX_CARD, _day(1, 11), 196.0, "RECEIVED", "Card", "Credit Card Payment", pair="to", payment=True),
    # One rule on many purchases. The refund is large, but only next to the purchases.
    *[_purchase(_day(1, 11 + n), amount, "Depot", "Hardware", merchant_rule="depot", category_rule="tools",
                raw_description=f"DPT {n}")
      for n, amount in enumerate((-10.0, -10.0, -10.0, -10.0, -10.0, -10.0, 100.0))],
    # Exactly at, and just under, the limits for a weak mapping and an unusual amount.
    _purchase(_day(1, 20), -5.0, "Sure", "Health", confidence=0.8),
    _purchase(_day(1, 20), -5.5, "Unsure", "Health", confidence=0.79),
    *[_purchase(_day(1, 20 + n), amount, "Books", "Education")
      for n, amount in enumerate((-10.0, -10.0, -10.0, -10.0, -10.0, -30.0, -29.99))],
)


def _build_edge_cases(db: Path) -> None:
    _build(db, EDGE_CASES)
    with closing(sqlite3.connect(db)) as conn, conn:
        conn.executemany(
            "INSERT INTO category_overrides (id, pattern, category) VALUES (?, ?, 'Groceries')",
            [("matches-the-raw-text", "^tst"), ("matches-the-cleaned-text", "^corner")],
        )


def edge_case_calls() -> list[Call]:
    calls = [
        call("request", "GET", f"/api/rules/{url}", None)
        for url in (
            "merchants/impact?rule_label=depot",
            "categories/impact?rule_label=tools",
            "merchant-overrides/impact?id=renamed",
            "category-overrides/impact?id=manual",
        )
    ]
    for filters in ({}, {"search": "crnr"}, {"search": "corner"}, {"search": "crumb"}):
        calls.append(call("walkTransactions", filters, 50, "transaction_date", "desc"))
        for fn in ("getOverviewMetrics", "getAccountSummary", "getTransferPairs"):
            calls.append(call(fn, filters))
        calls.append(call("walkCategorizationReview", filters, 50))
    return calls


QUERY_STRINGS = [
    "", "startDate=2025-01-01&endDate=2025-02-01", "institutions=chase,amex", "institutions=,chase,,",
    "institutions=,", "institutions=", "accounts=2,3&categories=Food%20%26%20Drink,Fees",
    "merchants=Joe%27s+Diner,Caf%C3%A9", "direction=debit", "direction=DEBIT", "direction=up&search=x",
    "minAmount=10&maxAmount=20.5", "minAmount=0", "minAmount=-1", "minAmount=abc&institutions=chase",
    "minAmount=1e2", "minAmount=.5", "minAmount=5.", "minAmount=%205%20", "minAmount=%20", "minAmount=Infinity",
    "minAmount=NaN", "minAmount=1_000", "minAmount=1,000", "maxAmount=", "search=%20padded%20", "search=a%2Cb",
    "uncategorizedOnly=true", "uncategorizedOnly=1", "uncategorizedOnly=false", "uncategorizedOnly=yes",
    "transferCandidatesOnly=1&uncategorizedOnly=true", "unknown=1&page=2", "search=first&search=second",
    "month=2025-01&startDate=2025-01-01&institutions=chase&direction=bad&minAmount=5&maxAmount=x",
]


def _empty_calls() -> list[Call]:
    parsing = [call(fn, text) for fn in ("parseFilters", "parseMonthlyFilters") for text in QUERY_STRINGS]
    return [*read_calls(MONTHS), *(call(fn) for fn in LISTS), *parsing]


SCENARIOS: dict[str, Scenario] = {
    "empty": Scenario(_ledger(), _empty_calls),
    "one_month": Scenario(_month_so_far, lambda: read_calls(MONTHS)),
    "multi_year": Scenario(
        lambda db: _build(db, household(date(2023, 12, 1), 15)), lambda: read_calls(MONTHS)
    ),
    "reimbursements": Scenario(REIMBURSEMENTS, lambda: read_calls(MONTHS)),
    "transfers": Scenario(TRANSFERS, lambda: read_calls(MONTHS)),
    "unresolved": Scenario(UNRESOLVED, lambda: read_calls(MONTHS)),
    "currencies": Scenario(CURRENCIES, lambda: read_calls(MONTHS)),
    "ties": Scenario(TIES, lambda: read_calls(MONTHS, page_size=5)),
    "edge_cases": Scenario(_build_edge_cases, edge_case_calls),
    "review_overrides": Scenario(_build_review, review_calls),
    "rules": Scenario(_build_rules, rule_calls),
}
