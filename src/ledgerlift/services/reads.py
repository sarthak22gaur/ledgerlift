"""Read-only views of the ledger."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timezone
from typing import Any

from ledgerlift.accounts import accounts_by_id
from ledgerlift.services import monthly, queries, rules
from ledgerlift.services.categorization import detect_categorization_review
from ledgerlift.services.filters import FilterParams, without_dates
from ledgerlift.services.queries import Scope

Row = dict[str, Any]

PAGE_SIZE = 50


def _rows(conn: sqlite3.Connection, query: queries.Query) -> list[Row]:
    return [dict(row) for row in conn.execute(*query)]


def _named(conn: sqlite3.Connection, rows: list[Row]) -> list[Row]:
    """Describe the account of each row, in place of its ID."""
    known = {account_id: account.describe() for account_id, account in accounts_by_id(conn).items()}
    return [{"account": known[row.pop("account_id")], **row} for row in rows]


def _transactions(conn: sqlite3.Connection, query: queries.Query) -> list[Row]:
    return _named(conn, _rows(conn, query))


def _page(data: list[Row], total: int, page: int, page_size: int) -> Row:
    return {"data": data, "total": total, "page": page, "pageSize": page_size}


def overview_metrics(conn: sqlite3.Connection, scope: Scope, filters: FilterParams) -> Row:
    return _rows(conn, queries.overview_metrics(scope, filters))[0]


def cashflow_series(conn: sqlite3.Connection, scope: Scope, filters: FilterParams) -> list[Row]:
    return _rows(conn, queries.cashflow_series(scope, filters))


def category_breakdown(conn: sqlite3.Connection, scope: Scope, filters: FilterParams) -> list[Row]:
    return _rows(conn, queries.category_breakdown(scope, filters))


def top_merchants(conn: sqlite3.Connection, scope: Scope, filters: FilterParams, limit: int = 10) -> list[Row]:
    return _rows(conn, queries.top_merchants(scope, filters, limit))


def all_merchants(
    conn: sqlite3.Connection,
    scope: Scope,
    filters: FilterParams,
    page: int = 1,
    page_size: int = PAGE_SIZE,
    sort_by: str = "amount",
    sort_dir: str = "desc",
) -> Row:
    data = _rows(conn, queries.all_merchants(scope, filters, page, page_size, sort_by, sort_dir))
    total = _rows(conn, queries.all_merchants_count(scope, filters))[0]["total"]
    return _page(data, total, page, page_size)


def transactions(
    conn: sqlite3.Connection,
    scope: Scope,
    filters: FilterParams,
    page: int = 1,
    page_size: int = PAGE_SIZE,
    sort_by: str = "transaction_date",
    sort_dir: str = "desc",
) -> Row:
    data = _transactions(conn, queries.transactions(scope, filters, page, page_size, sort_by, sort_dir))
    total = _rows(conn, queries.transactions_count(scope, filters))[0]["total"]
    return _page(_with_other_sides(conn, data), total, page, page_size)


def _with_other_sides(conn: sqlite3.Connection, rows: list[Row]) -> list[Row]:
    """Add the other side of each transfer and its account, or None."""
    pairs = {row["transfer_pair_id"] for row in rows if row["transfer_pair_id"]}
    sides = _transactions(conn, queries.other_sides(json.dumps(sorted(pairs)))) if pairs else []

    def other(row: Row) -> Row:
        return next((
            side for side in sides
            if side["transfer_pair_id"] == row["transfer_pair_id"] and side["transaction_id"] != row["transaction_id"]
        ), {})

    return [
        {**row, "other_account": other(row).get("account"), "other_transaction_id": other(row).get("transaction_id")}
        for row in rows
    ]


def transaction_by_id(conn: sqlite3.Connection, transaction_id: str) -> Row | None:
    rows = _transactions(conn, queries.transaction_by_id(transaction_id))
    return rows[0] if rows else None


def category_details(conn: sqlite3.Connection, scope: Scope, category: str, filters: FilterParams) -> list[Row]:
    return _transactions(conn, queries.category_detail(scope, category, filters))


def merchant_details(conn: sqlite3.Connection, scope: Scope, merchant: str, filters: FilterParams) -> list[Row]:
    return _transactions(conn, queries.merchant_detail(scope, merchant, filters))


def _paged(conn: sqlite3.Connection, query: queries.Query, page: int, page_size: int) -> Row:
    rows = _transactions(conn, query)
    start = (page - 1) * page_size
    return _page(rows[start : start + page_size], len(rows), page, page_size)


def unresolved_transactions(
    conn: sqlite3.Connection, scope: Scope, filters: FilterParams, page: int = 1, page_size: int = PAGE_SIZE
) -> Row:
    return _paged(conn, queries.unresolved_transactions(scope, filters), page, page_size)


def transfer_candidates(
    conn: sqlite3.Connection, scope: Scope, filters: FilterParams, page: int = 1, page_size: int = PAGE_SIZE
) -> Row:
    return _paged(conn, queries.transfer_candidates(scope, filters), page, page_size)


def transfer_pairs(conn: sqlite3.Connection, scope: Scope, filters: FilterParams) -> list[Row]:
    known = {account_id: account.describe() for account_id, account in accounts_by_id(conn).items()}
    return [
        {**row, "account1": known[row["account1"]], "account2": known[row["account2"]]}
        for row in _rows(conn, queries.transfer_pairs(scope, filters))
    ]


def categorization_review(
    conn: sqlite3.Connection, scope: Scope, filters: FilterParams, page: int = 1, page_size: int = PAGE_SIZE
) -> Row:
    return detect_categorization_review(
        _transactions(conn, queries.categorization_review_candidates(scope, filters)),
        _rows(conn, queries.categorization_review_baseline(filters)),
        [*rules.list_category_overrides(conn), *rules.list_merchant_overrides(conn)],
        page,
        page_size,
    )


def account_summary(conn: sqlite3.Connection, scope: Scope, filters: FilterParams) -> list[Row]:
    return _named(conn, _rows(conn, queries.account_summary(scope, filters)))


def calendar_year_series(conn: sqlite3.Connection, scope: Scope, filters: FilterParams, metric: str) -> list[Row]:
    return _rows(conn, queries.calendar_year_series(scope, filters, metric))


def calendar_month_series(
    conn: sqlite3.Connection, scope: Scope, filters: FilterParams, metric: str, year: str
) -> list[Row]:
    return _rows(conn, queries.calendar_month_series(scope, filters, metric, year))


def calendar_year_heatmap(
    conn: sqlite3.Connection, scope: Scope, filters: FilterParams, metric: str, year: str
) -> list[Row]:
    return _rows(conn, queries.calendar_year_heatmap(scope, filters, metric, year))


def calendar_day_heatmap(
    conn: sqlite3.Connection, scope: Scope, filters: FilterParams, metric: str, year: str, month: str
) -> list[Row]:
    return _rows(conn, queries.calendar_day_heatmap(scope, filters, metric, year, month))


def day_of_week_series(conn: sqlite3.Connection, scope: Scope, filters: FilterParams, metric: str) -> list[Row]:
    return _rows(conn, queries.day_of_week_series(scope, filters, metric))


def season_series(conn: sqlite3.Connection, scope: Scope, filters: FilterParams, metric: str) -> list[Row]:
    return _rows(conn, queries.season_series(scope, filters, metric))


def month_of_year_series(conn: sqlite3.Connection, scope: Scope, filters: FilterParams, metric: str) -> list[Row]:
    return _rows(conn, queries.month_of_year_series(scope, filters, metric))


def monthly_overview(
    conn: sqlite3.Connection,
    scope: Scope,
    requested_month: str | None,
    filters: FilterParams,
    today: date | None = None,
) -> Row:
    """Describe one month. Without a valid month, use the newest one that has data."""
    today = today or date.today()
    undated = without_dates(filters)
    latest = _rows(conn, queries.latest_transaction_date(scope, undated))[0]["latestDate"]
    month = (
        monthly.parse_month(requested_month)
        or (latest[:7] if latest else None)
        or monthly.current_month(today)
    )

    def spending(window: dict[str, str]) -> list[Row]:
        return _rows(conn, queries.monthly_spending(scope, {**undated, **window}))

    whole = monthly.month_range(month)
    selected: FilterParams = {**undated, **whole}
    actual = spending(whole)
    latest_in_month = actual[0]["latestDate"]
    day = monthly.comparison_day(month, latest, latest_in_month, today)
    window = monthly.month_range(month, day)
    return {
        "month": month,
        **whole,
        "filters": selected,
        "latestImportedDate": latest,
        "selectedLatestDate": latest_in_month,
        "transactionCount": actual[0]["importedCount"],
        "comparisonDay": day,
        "comparisonEndDate": window["endDate"],
        "categorySpending": sum(row["amount"] for row in actual),
        "categories": monthly.compare_categories(
            actual,
            actual if window == whole else spending(window),
            [spending(monthly.month_range(monthly.shift_month(month, -n), day)) for n in (1, 2, 3)],
        ),
        "merchants": top_merchants(conn, scope, selected),
        "metrics": overview_metrics(conn, scope, selected),
    }


def date_range(conn: sqlite3.Connection, scope: Scope, today: date | None = None) -> Row:
    """Return the first and last transaction dates, or today for an empty ledger."""
    where, params = queries.build_where(scope, {})
    first, last = conn.execute(
        "SELECT CAST(MIN(transaction_date) AS TEXT) AS min_date, "
        f"CAST(MAX(transaction_date) AS TEXT) AS max_date FROM transactions {where}",
        params,
    ).fetchone()
    fallback = (today or datetime.now(timezone.utc).date()).isoformat()
    return {"minDate": first or fallback, "maxDate": last or fallback}


def filter_options(conn: sqlite3.Connection, scope: Scope) -> dict[str, Any]:
    """List what can be filtered by. `isEmpty` is about the whole ledger, whatever the scope."""
    where, params = queries.build_where(scope, {})
    clause = f"{where} AND" if where else "WHERE"

    def distinct(column: str, extra: str = "") -> list[str]:
        return [
            row[0]
            for row in conn.execute(
                f"SELECT DISTINCT {column} FROM transactions "
                f"{clause} {column} IS NOT NULL{extra} ORDER BY {column}",
                params,
            )
        ]

    used = {row[0] for row in conn.execute(f"SELECT DISTINCT account_id FROM transactions {where}", params)}
    accounts = [account for account in accounts_by_id(conn).values() if account.id in used]
    return {
        "institutions": sorted({account.institution for account in accounts}),
        "accounts": [account.describe() for account in accounts],
        "categories": distinct("category_normalized", " AND category_normalized != 'Uncategorized'"),
        "merchants": distinct("merchant_normalized"),
        "isEmpty": conn.execute("SELECT 1 FROM transactions LIMIT 1").fetchone() is None,
    }


def rule_impact(conn: sqlite3.Connection, column: str, label: str) -> Row:
    """Say how many transactions a rule labels, with a few recent ones."""
    count, sample = conn.execute(*queries.rule_impact(column, label)).fetchone()
    return {"count": count, "sample": json.loads(sample)}
