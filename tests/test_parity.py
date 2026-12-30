"""The Python data layer returns what the dashboard's former TypeScript one did.

Nine differences are intended:

- Override patterns are Python regular expressions, as they are when rules are applied. The
  recorded patterns mean the same in both languages, so nothing here depends on it.
- Months list categories with equal amounts alphabetically, ignoring case. TypeScript used
  the locale's order.
- Errors have a code and are worded differently. Only their status is compared.
- In a URL, a page number has to be plain digits, and an amount can't be hexadecimal, octal or
  binary. JavaScript read page=1e1 as 10 and minAmount=0x10 as 16. Here such a page is the
  first one, and such an amount is invalid. Nothing the dashboard links to looks like that, so
  it is tested below and not recorded.
- Money in without a category is income. TypeScript left it out, because its condition for
  unmatched card payments is NULL for such a row. Only the `unresolved` ledger has one. There
  the recorded results have to match with that condition put back, and the effect of the
  corrected one is tested below.
- A rule with an invalid regular expression is rejected. TypeScript saved it. The one recorded
  case is checked and then added by hand, so that the later calls still compare in full.
- Among rules with equal priority, your own apply and are listed before the built-in ones.
  TypeScript listed them in the order they were added. The recorded lists are rearranged.
- An account is described by its ID, name, bank and owner, and is filtered and sorted by its ID
  or short name. TypeScript had the bank and short name in each row, and the results were
  changed to match.
- An account is one entry with all its numbers. TypeScript had one entry per number. Requests
  and lists about accounts are tested elsewhere and skipped here.

Amounts may differ by 1e-9. Rows may only trade places where the SQL leaves the order open,
because they are equal in the column it sorts by.
"""

from __future__ import annotations

import itertools
import json
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing
from dataclasses import replace
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

from ledgerlift.server.app import create_app
from ledgerlift.services import reads, rules
from ledgerlift.services.filters import first_values, parse_filters, parse_monthly_filters, parse_page
from ledgerlift.services.queries import NOT_UNPAIRED_CC_PAYMENT_CREDIT
from ledgerlift.store import get_connection
from tests.parity.scenarios import ACCOUNT_IDS, SCENARIOS, TODAY

EXPECTED = Path(__file__).parent / "parity" / "expected"
ORIGIN = "http://127.0.0.1:8437"

INVALID_REGEX = '"pattern": "(unclosed"'

RULE_TABLES = (
    "merchant_rules", "category_rules", "merchant_overrides", "category_overrides",
    "internal_counterparties",
)


# --- Making the same call in Python ---------------------------------------------


class _FormerIncomeCondition:
    """A connection whose queries leave out money in without a category, as TypeScript did."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def execute(self, sql: str, *args: Any) -> sqlite3.Cursor:
        former = NOT_UNPAIRED_CC_PAYMENT_CREDIT.replace(
            "COALESCE(category_normalized, '')", "category_normalized"
        )
        return self._conn.execute(sql.replace(NOT_UNPAIRED_CC_PAYMENT_CREDIT, former), *args)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


def _save_as_typescript_did(db: Path, body: str) -> None:
    rule = json.loads(body)
    with closing(get_connection(db)) as conn, conn:
        conn.execute(
            "INSERT INTO merchant_rules (id, priority, match_type, match_pattern, canonical_merchant, source) "
            "VALUES (?, ?, ?, ?, ?, 'user')",
            (rule["id"], rule["priority"], *rule["match"].values(), rule["canonical_merchant"]),
        )


def _query_string(text: str) -> dict[str, str]:
    from starlette.datastructures import QueryParams

    return first_values(QueryParams(text).multi_items())


# What answers have gained since the results were recorded.
_ADDED = {"householdReceived", "householdSent", "netAfterHousehold", "other_account", "other_transaction_id", "transaction1", "transaction2", "isEmpty"}


def _without_additions(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _without_additions(item) for key, item in value.items() if key not in _ADDED}
    return [_without_additions(item) for item in value] if isinstance(value, list) else value


def _everyone(read: Callable) -> Callable:
    return lambda conn, *args: _without_additions(read(conn, None, *args))


def _walk(read: Callable) -> Callable:
    def run(conn: sqlite3.Connection, filters: dict, size: int, *sort: str) -> list[dict]:
        pages = [read(conn, filters, 1, size, *sort)]
        last = -(-pages[0]["total"] // size)
        pages += [read(conn, filters, page, size, *sort) for page in range(2, last + 2)]
        return pages

    return run


def _rule_tables(conn: sqlite3.Connection) -> dict[str, Any]:
    tables = {name: [dict(row) for row in conn.execute(f"SELECT * FROM {name}")] for name in RULE_TABLES}
    dirty = conn.execute("SELECT value FROM pipeline_meta WHERE key = 'enrichment_dirty'")
    return {**tables, "dirty": [dict(row) for row in dirty]}


FUNCTIONS: dict[str, Callable] = {
    "parseFilters": lambda conn, text: parse_filters(_query_string(text)),
    "parseMonthlyFilters": lambda conn, text: parse_monthly_filters(_query_string(text)),
    "getOverviewMetrics": _everyone(reads.overview_metrics),
    "getCashflowSeries": _everyone(reads.cashflow_series),
    "getCategoryBreakdown": _everyone(reads.category_breakdown),
    "getTopMerchants": _everyone(reads.top_merchants),
    "getAccountSummary": _everyone(reads.account_summary),
    "getTransferPairs": _everyone(reads.transfer_pairs),
    "getTransactionById": reads.transaction_by_id,
    "getCategoryDetails": _everyone(reads.category_details),
    "getMerchantDetails": _everyone(reads.merchant_details),
    "getCalendarYearSeries": _everyone(reads.calendar_year_series),
    "getCalendarMonthSeries": _everyone(reads.calendar_month_series),
    "getCalendarYearHeatmap": _everyone(reads.calendar_year_heatmap),
    "getCalendarDayHeatmap": _everyone(reads.calendar_day_heatmap),
    "getDayOfWeekSeries": _everyone(reads.day_of_week_series),
    "getSeasonSeries": _everyone(reads.season_series),
    "getMonthOfYearSeries": _everyone(reads.month_of_year_series),
    "getMonthlyOverview": lambda conn, month, filters, today: _everyone(reads.monthly_overview)(
        conn, month, filters, date.fromisoformat(today)
    ),
    "getDateRange": lambda conn: reads.date_range(conn, None, date.fromisoformat(TODAY)),
    "getFilterOptions": _everyone(reads.filter_options),
    "walkTransactions": _walk(_everyone(reads.transactions)),
    "walkMerchants": _walk(_everyone(reads.all_merchants)),
    "walkUnresolved": _walk(_everyone(reads.unresolved_transactions)),
    "walkTransferCandidates": _walk(_everyone(reads.transfer_candidates)),
    "walkCategorizationReview": _walk(_everyone(reads.categorization_review)),
    "listMerchantRules": rules.list_merchant_rules,
    "listCategoryRules": rules.list_category_rules,
    "listMerchantOverrides": rules.list_merchant_overrides,
    "listCategoryOverrides": rules.list_category_overrides,
    "listCounterparties": rules.list_counterparties,
    "ruleTables": _rule_tables,
}


# --- Comparing ------------------------------------------------------------------


def _same(actual: Any, expected: Any) -> bool:
    if isinstance(expected, dict):
        return (
            isinstance(actual, dict)
            and actual.keys() == expected.keys()
            and all(_same(actual[key], expected[key]) for key in expected)
        )
    if isinstance(expected, list):
        return (
            isinstance(actual, list)
            and len(actual) == len(expected)
            and all(map(_same, actual, expected))
        )
    if isinstance(actual, float) and type(expected) in (int, float):
        return abs(actual - expected) <= 1e-9
    return type(actual) is type(expected) and actual == expected


_SHORT_NAMES = {account_id: account.name for account, account_id in ACCOUNT_IDS.items()}


def _sort_value(row: dict, sort_key: str) -> Any:
    if sort_key == "institution":
        return row["account"]["institution"]
    return _SHORT_NAMES[row["account"]["id"]] if sort_key == "account" else row[sort_key]


def _same_rows(actual: list[dict], expected: list[dict], sort_key: str, cut_off: bool = False) -> bool:
    """Compare rows in order, letting rows with an equal sort key trade places.

    With `cut_off`, a LIMIT ended the list, so which of the last equal rows made it is open.
    """
    if not _same([_sort_value(row, sort_key) for row in actual], [_sort_value(row, sort_key) for row in expected]):
        return False
    start = 0
    for _, group in itertools.groupby(expected, key=lambda row: _sort_value(row, sort_key)):
        size = len(list(group))
        remaining = actual[start : start + size]
        start += size
        if cut_off and start == len(expected):
            return True
        for row in expected[start - size : start]:
            match = next((i for i, other in enumerate(remaining) if _same(other, row)), None)
            if match is None:
                return False
            del remaining[match]
    return True


def _matches(fn: str, args: list, actual: Any, expected: Any) -> bool:
    if fn in ("walkTransactions", "walkMerchants"):
        default = "transaction_date" if fn == "walkTransactions" else "amount"
        rows = [row for page in expected for row in page["data"]]
        sort_key = args[2] if rows and args[2] in (*rows[0], "institution") else default
        # Ties can cross from one page to the next, so compare the pages' rows together.
        return _same([_shape(page) for page in actual], [_shape(page) for page in expected]) and _same_rows(
            [row for page in actual for row in page["data"]], rows, sort_key
        )
    if fn in ("walkUnresolved", "walkTransferCandidates"):
        return _same([_shape(page) for page in actual], [_shape(page) for page in expected]) and _same_rows(
            [row for page in actual for row in page["data"]],
            [row for page in expected for row in page["data"]],
            "transaction_date",
        )
    if fn in ("getCategoryDetails", "getMerchantDetails"):
        return _same_rows(actual, expected, "transaction_date")
    if fn == "getTransferPairs":
        return _same_rows(actual, expected, "date1")
    if fn == "getCategoryBreakdown":
        return _same_rows(actual, expected, "amount")
    if fn == "getTopMerchants":
        return _same_rows(actual, expected, "amount", len(expected) == (args[1] if len(args) > 1 else 10))
    if fn == "getMonthlyOverview":
        order = [(-row["amount"], row["category"].casefold()) for row in actual["categories"]]
        lists = ("categories", "merchants")
        return (
            _same(*({k: v for k, v in side.items() if k not in lists} for side in (actual, expected)))
            and order == sorted(order)
            and _same_rows(actual["categories"], expected["categories"], "amount")
            and _same_rows(actual["merchants"], expected["merchants"], "amount", len(expected["merchants"]) == 10)
        )
    return _same(actual, expected)


def _shape(page: dict) -> dict:
    return {**page, "data": len(page["data"])}


def _expand(value: Any, transactions: list[dict]) -> Any:
    if isinstance(value, list):
        return [_expand(item, transactions) for item in value]
    if isinstance(value, dict):
        if "$" in value:
            return transactions[value["$"]] | {k: v for k, v in value.items() if k != "$"}
        return {k: _expand(v, transactions) for k, v in value.items()}
    return value


def _user_rules_first(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _user_rules_first(v) for k, v in value.items()}
    if isinstance(value, list) and value and isinstance(value[0], dict) and "rule_id" in value[0]:
        return sorted(value, key=lambda rule: (-rule["priority"], rule["source"] != "user"))
    return value


# --- Tests ----------------------------------------------------------------------


def _differences(name: str, paths: Any, db: Path) -> Iterator[str]:
    recorded = json.loads((EXPECTED / f"{name}.json").read_text(encoding="utf-8"))
    transactions = [dict(zip(recorded["columns"], row, strict=True)) for row in recorded["rows"]]
    calls = [{"fn": item["fn"], "args": item["args"]} for item in recorded["results"]]
    assert calls == SCENARIOS[name].calls(), "the calls changed after the results were recorded"

    client = TestClient(create_app(replace(paths, db=db), 8437), base_url=ORIGIN, headers={"Origin": ORIGIN})
    with closing(get_connection(db)) as conn:
        if name == "unresolved":
            conn = _FormerIncomeCondition(conn)
        for item in recorded["results"]:
            fn, args = item["fn"], item["args"]
            expected = _expand(item["result"], transactions)
            if fn == "listAccounts" or (fn == "request" and args[1].startswith("/api/rules/accounts")):
                continue
            if fn == "ruleTables":  # the stored rows, not a list in the order rules apply
                del expected["accounts"]
            else:
                expected = _user_rules_first(expected)
            if fn == "request":
                method, url, body = args
                response = client.request(method, url, content=body)
                if body and INVALID_REGEX in body:
                    assert response.status_code == 400
                    assert "not a valid regular expression" in response.json()["error"]["message"]
                    _save_as_typescript_did(db, body)
                    continue
                actual = {"status": response.status_code, "body": response.json()}
                if response.status_code != 200:
                    assert set(actual["body"]["error"]) == {"code", "message"}
                    actual["body"] = None
            else:
                actual = FUNCTIONS[fn](conn, *args)
            if not _matches(fn, args, actual, expected):
                yield f"{fn}{args}\n  TypeScript: {expected!r:.600}\n  Python:     {actual!r:.600}"


@pytest.mark.parametrize("name", SCENARIOS)
def test_python_matches_the_recorded_results(name: str, paths, tmp_path: Path) -> None:
    db = tmp_path / "ledger.sqlite"
    SCENARIOS[name].build(db)
    differences = list(_differences(name, paths, db))
    assert not differences, f"{len(differences)} differ:\n" + "\n".join(differences[:5])


def test_money_in_without_a_category_is_income(tmp_path: Path) -> None:
    db = tmp_path / "ledger.sqlite"
    SCENARIOS["unresolved"].build(db)
    with closing(get_connection(db)) as conn:
        [(amount,)] = conn.execute(
            "SELECT amount FROM transactions WHERE amount > 0 AND category_normalized IS NULL"
        )
        former = reads.overview_metrics(_FormerIncomeCondition(conn), None, {})
        assert reads.overview_metrics(conn, None, {}) == former | {
            "totalIncome": former["totalIncome"] + amount,
            "netCashflow": former["netCashflow"] + amount,
            "netAfterHousehold": former["netCashflow"] + amount,
        }


def test_the_comparison_notices_wrong_results() -> None:
    row, other = {"id": "a", "day": "2025-01-01"}, {"id": "b", "day": "2025-01-01"}
    assert _same_rows([row, other], [other, row], "day")
    assert not _same_rows([row, row], [row, other], "day")
    assert not _same_rows([row, {**other, "day": "2025-01-02"}], [{**other, "day": "2025-01-02"}, row], "day")
    assert _same(1.0 + 1e-10, 1) and not _same(1.0 + 1e-8, 1)
    assert not _same(1, 1.5) and not _same("1", 1) and not _same(None, 0) and not _same({}, {"a": None})


@pytest.mark.parametrize("text", ["1e1", "0x2", "0b10", "2.0", "+2"])
def test_only_plain_digits_are_a_page_number(text: str) -> None:
    assert parse_page(text) == 1
    assert parse_page("2") == 2


@pytest.mark.parametrize("text", ["0x10", "0o20", "0b10"])
def test_an_amount_in_another_base_is_invalid(text: str) -> None:
    query = {"minAmount": text, "institutions": "chase"}
    assert parse_filters(query) == {}  # as for any invalid value
    assert parse_monthly_filters(query) == {"institutions": ["chase"]}
