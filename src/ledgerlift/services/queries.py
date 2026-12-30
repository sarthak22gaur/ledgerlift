"""SQL for every ledger view.

Values are always bound, never put into the text. The only exception are the account IDs of a
scope, which are numbers from the database.
"""

from __future__ import annotations

from typing import Any

from ledgerlift.services.filters import FilterParams

Query = tuple[str, list[Any]]

# The accounts that a query is about, or None for all. Everything else in the ledger doesn't exist
# for it, except as the other side of a transfer. `views.accounts_in` makes it from a view.
Scope = tuple[int, ...] | None

# Two rules decide which rows count, and each metric needs the right one:
#
# NOT_INTERNAL_FLOW drops only money that provably stayed inside the user's own accounts:
# matched transfer pairs and one-sided sweeps. Use it for income, expenses and cashflow.
# Dropping whole categories there would lose real flows such as Zelle to other people,
# cash withdrawals, and card payments whose card has no statements.
#
# NOT_DOUBLE_COUNTED also drops the transfer and card payment categories. Use it for
# category and merchant breakdowns, where they are not a kind of spending.

NOT_TRANSFER_PAIR = "(transfer_pair_id IS NULL)"
# Only one leg of a sweep is on a statement, so it can never pair.
NOT_INTERNAL_SWEEP = "(subcategory_normalized IS NULL OR subcategory_normalized != 'Internal Sweep')"
NOT_EXCLUDED_CATEGORY = (
    "(category_normalized IS NULL OR category_normalized NOT IN ('Transfers', 'Credit Card Payment'))"
)
# The card side of an unmatched card payment is not income. The bank side still counts as an
# expense, because without card statements it is the only record of that spending.
# COALESCE because NOT (NULL = 'Credit Card Payment') is NULL, not true.
NOT_UNPAIRED_CC_PAYMENT_CREDIT = (
    "NOT (COALESCE(category_normalized, '') = 'Credit Card Payment' "
    "AND amount > 0 AND transfer_pair_id IS NULL)"
)
# Money paid back to the user reduces expenses instead of adding to income.
REIMBURSEMENT_IN_AMOUNT = (
    "CASE WHEN amount > 0 AND category_normalized = 'Reimbursement' THEN amount ELSE 0 END"
)
NOT_REIMBURSEMENT_IN = "NOT (COALESCE(category_normalized, '') = 'Reimbursement' AND amount > 0)"

NOT_INTERNAL_FLOW = f"({NOT_TRANSFER_PAIR} AND {NOT_INTERNAL_SWEEP})"
NOT_DOUBLE_COUNTED = f"({NOT_INTERNAL_FLOW} AND {NOT_EXCLUDED_CATEGORY})"

_INCOME = (
    f"CASE WHEN amount > 0 AND {NOT_UNPAIRED_CC_PAYMENT_CREDIT} AND {NOT_REIMBURSEMENT_IN} "
    "THEN amount ELSE 0 END"
)
_EXPENSES = (
    f"SUM(CASE WHEN amount < 0 THEN ABS(amount) ELSE 0 END) - SUM({REIMBURSEMENT_IN_AMOUNT})"
)
_MERCHANT_SPENDING = f"merchant_normalized IS NOT NULL AND amount < 0 AND {NOT_DOUBLE_COUNTED}"

_MERCHANT_SORTS = {"merchant", "amount", "count", "category"}
_TRANSACTION_SORTS = {
    **{column: column for column in (
        "transaction_date", "posted_date", "amount", "description_normalized", "merchant_normalized",
        "category_normalized",
    )},
    "institution": "(SELECT institution FROM accounts WHERE id = account_id)",
    "account": "(SELECT short_name FROM accounts WHERE id = account_id)",
}


def _ids(scope: tuple[int, ...]) -> str:
    return f"({', '.join(str(int(account_id)) for account_id in scope)})"


def household_transfer(scope: Scope) -> str:
    """The condition for one side of a transfer whose other side is outside the scope.

    It depends on the scope alone. A filter must not turn a transfer between the scope's own
    accounts into money sent to someone else.
    """
    if scope is None:
        return "(1 = 0)"
    return (
        "(transfer_pair_id IN (SELECT transfer_pair_id FROM transactions "
        f"WHERE transfer_pair_id IS NOT NULL AND account_id NOT IN {_ids(scope)}))"
    )


def build_where(scope: Scope, filters: FilterParams) -> Query:
    conditions: list[str] = []
    params: list[Any] = []

    def add(condition: str, *values: Any) -> None:
        conditions.append(condition)
        params.extend(values)

    if scope is not None:
        # The + keeps SQLite from looking up each row by the account, which is slower for large ones.
        add(f"+account_id IN {_ids(scope)}")
    if filters.get("startDate"):
        add("transaction_date >= ?", filters["startDate"])
    if filters.get("endDate"):
        add("transaction_date <= ?", filters["endDate"])
    for key, column in (
        ("accounts", "account_id"),
        ("categories", "category_normalized"),
        ("merchants", "merchant_normalized"),
    ):
        values = filters.get(key)
        if values:
            add(f"{column} IN ({', '.join('?' for _ in values)})", *values)
    if filters.get("institutions"):
        banks = ", ".join("?" for _ in filters["institutions"])
        add(f"account_id IN (SELECT id FROM accounts WHERE institution IN ({banks}))", *filters["institutions"])
    if filters.get("direction"):
        add("direction = ?", filters["direction"])
    if filters.get("minAmount") is not None:
        add("ABS(amount) >= ?", filters["minAmount"])
    if filters.get("maxAmount") is not None:
        add("ABS(amount) <= ?", filters["maxAmount"])
    if filters.get("search"):
        like = f"%{filters['search']}%"
        add(
            "(LOWER(description_raw) LIKE LOWER(?) OR LOWER(description_normalized) LIKE LOWER(?) "
            "OR LOWER(merchant_normalized) LIKE LOWER(?))",
            like, like, like,
        )
    if filters.get("uncategorizedOnly"):
        add("(category_normalized IS NULL OR category_normalized = 'Uncategorized')")
    if filters.get("transferCandidatesOnly"):
        add("(is_transfer_candidate = 1 OR is_internal_payment_candidate = 1)")
    if filters.get("householdTransfersOnly"):
        add(household_transfer(scope))
    return ("WHERE " + " AND ".join(conditions) if conditions else ""), params


def _and(clause: str, condition: str) -> str:
    return f"{clause} AND {condition}" if clause else f"WHERE {condition}"


def _page(page: int, page_size: int) -> list[int]:
    return [page_size, (page - 1) * page_size]


def categorization_review_candidates(scope: Scope, filters: FilterParams) -> Query:
    clause, params = build_where(scope, filters)
    return f"""SELECT * FROM transactions {clause or "WHERE 1 = 1"}
      AND category_normalized IS NOT NULL AND category_normalized != 'Uncategorized'
      AND {NOT_INTERNAL_FLOW}""", params


def categorization_review_baseline(filters: FilterParams) -> Query:
    """What is usual comes from the whole household. Otherwise a transaction could need a check
    in one view and not in another."""
    accounts: FilterParams = {k: filters[k] for k in ("institutions", "accounts") if k in filters}
    clause, params = build_where(None, accounts)
    return f"""SELECT transaction_id, amount, currency, direction, merchant_normalized, category_normalized
      FROM transactions {clause or "WHERE 1 = 1"}
      AND amount != 0 AND category_normalized IS NOT NULL AND category_normalized != 'Uncategorized'
      AND {NOT_INTERNAL_FLOW}""", params


def overview_metrics(scope: Scope, filters: FilterParams) -> Query:
    clause, params = build_where(scope, filters)
    where = _and(clause, NOT_INTERNAL_FLOW)
    paired = _and(clause, "transfer_pair_id IS NOT NULL")
    household = _and(clause, household_transfer(scope))
    return f"""
    WITH net AS (
      SELECT
        COALESCE(SUM({_INCOME}), 0) AS "totalIncome",
        COALESCE({_EXPENSES}, 0) AS "totalExpenses",
        COALESCE(SUM({_INCOME}), 0)
          - COALESCE({_EXPENSES}, 0) AS "netCashflow",
        COALESCE(SUM(CASE WHEN amount < 0 AND (category_normalized IS NULL OR category_normalized = 'Uncategorized') THEN ABS(amount) ELSE 0 END), 0) AS "uncategorizedSpend",
        COUNT(*) AS "transactionCount"
      FROM transactions
      {where}
    ),
    transfers AS (
      SELECT
        COUNT(*) AS "transferPairCount",
        COALESCE(SUM(abs_amount), 0) AS "transferAmount"
      FROM (
        SELECT
          transfer_pair_id,
          ABS(amount) AS abs_amount,
          ROW_NUMBER() OVER (PARTITION BY transfer_pair_id ORDER BY direction DESC, transaction_date) AS rn,
          COUNT(*) OVER (PARTITION BY transfer_pair_id) AS pair_row_count
        FROM transactions
        {paired}
      ) transfer_legs
      WHERE rn = 1 AND pair_row_count >= 2
    ),
    household AS (
      SELECT
        COALESCE(SUM(CASE WHEN amount > 0 THEN amount ELSE 0 END), 0) AS "householdReceived",
        COALESCE(SUM(CASE WHEN amount < 0 THEN ABS(amount) ELSE 0 END), 0) AS "householdSent"
      FROM transactions
      {household}
    )
    SELECT net.*, transfers."transferPairCount", transfers."transferAmount",
      household."householdReceived", household."householdSent",
      net."netCashflow" + household."householdReceived" - household."householdSent" AS "netAfterHousehold"
    FROM net, transfers, household
  """, [*params, *params, *params]


def expenses_by_account(scope: Scope, filters: FilterParams) -> Query:
    clause, params = build_where(scope, filters)
    where = _and(clause, NOT_INTERNAL_FLOW)
    return f"SELECT account_id, {_EXPENSES} AS expenses FROM transactions {where} GROUP BY account_id", params


def other_sides(pair_ids: str) -> Query:
    """Both sides of the pairs in a JSON list of IDs."""
    return (
        "SELECT transfer_pair_id, transaction_id, account_id FROM transactions "
        "WHERE transfer_pair_id IN (SELECT value FROM json_each(?))"
    ), [pair_ids]


def cashflow_series(scope: Scope, filters: FilterParams) -> Query:
    clause, params = build_where(scope, filters)
    where = _and(clause, NOT_INTERNAL_FLOW)
    return f"""
    SELECT
      strftime('%Y-%m', transaction_date) AS month,
      COALESCE(SUM({_INCOME}), 0) AS income,
      COALESCE({_EXPENSES}, 0) AS expenses,
      COALESCE(SUM({_INCOME}), 0)
        - COALESCE({_EXPENSES}, 0) AS net
    FROM transactions
    {where}
    GROUP BY month
    ORDER BY month
  """, params


def category_breakdown(scope: Scope, filters: FilterParams) -> Query:
    clause, params = build_where(scope, filters)
    where = _and(clause, f"amount < 0 AND {NOT_DOUBLE_COUNTED}")
    return f"""
    WITH cats AS (
      SELECT
        COALESCE(category_normalized, 'Uncategorized') AS category,
        SUM(ABS(amount)) AS amount,
        COUNT(*) AS count
      FROM transactions
      {where}
      GROUP BY COALESCE(category_normalized, 'Uncategorized')
    ),
    total AS (
      SELECT SUM(amount) AS total_amount FROM cats
    )
    SELECT
      c.category,
      c.amount,
      c.count,
      CASE WHEN t.total_amount > 0 THEN ROUND(c.amount / t.total_amount * 100, 2) ELSE 0 END AS percentage
    FROM cats c, total t
    ORDER BY c.amount DESC
  """, params


def latest_transaction_date(scope: Scope, filters: FilterParams) -> Query:
    clause, params = build_where(scope, filters)
    return f"""SELECT MAX(transaction_date) AS "latestDate", COUNT(*) AS "importedCount" FROM transactions {clause}""", params


def monthly_spending(scope: Scope, filters: FilterParams) -> Query:
    """Report how many rows exist even when none of them is spending."""
    clause, params = build_where(scope, filters)
    return f"""
      WITH scoped AS (SELECT * FROM transactions {clause}),
      coverage AS (
        SELECT COUNT(*) AS "importedCount", MAX(transaction_date) AS "latestDate" FROM scoped
      ),
      spending AS (
        SELECT COALESCE(category_normalized, 'Uncategorized') AS category,
          SUM(ABS(amount)) AS amount, COUNT(*) AS count
        FROM scoped WHERE amount < 0 AND {NOT_DOUBLE_COUNTED}
        GROUP BY COALESCE(category_normalized, 'Uncategorized')
      )
      SELECT spending.category, COALESCE(spending.amount, 0) AS amount,
        COALESCE(spending.count, 0) AS count, coverage.*
      FROM coverage LEFT JOIN spending ON 1 = 1
      ORDER BY amount DESC
    """, params


def top_merchants(scope: Scope, filters: FilterParams, limit: int = 10) -> Query:
    clause, params = build_where(scope, filters)
    where = _and(clause, _MERCHANT_SPENDING)
    return f"""
    SELECT
      merchant_normalized AS merchant,
      SUM(ABS(amount)) AS amount,
      COUNT(*) AS count,
      (SELECT t2.category_normalized FROM transactions t2 WHERE t2.merchant_normalized = transactions.merchant_normalized GROUP BY t2.category_normalized ORDER BY COUNT(*) DESC LIMIT 1) AS category
    FROM transactions
    {where}
    GROUP BY merchant_normalized
    ORDER BY amount DESC
    LIMIT ?
  """, [*params, limit]


def all_merchants(
    scope: Scope, filters: FilterParams, page: int, page_size: int, sort_by: str, sort_dir: str
) -> Query:
    clause, params = build_where(scope, filters)
    where = _and(clause, _MERCHANT_SPENDING)
    sort = sort_by if sort_by in _MERCHANT_SORTS else "amount"
    direction = "ASC" if sort_dir == "asc" else "DESC"
    return f"""
    SELECT
      merchant_normalized AS merchant,
      SUM(ABS(amount)) AS amount,
      COUNT(*) AS count,
      (SELECT t2.category_normalized FROM transactions t2 WHERE t2.merchant_normalized = transactions.merchant_normalized GROUP BY t2.category_normalized ORDER BY COUNT(*) DESC LIMIT 1) AS category
    FROM transactions
    {where}
    GROUP BY merchant_normalized
    ORDER BY {sort} {direction}
    LIMIT ? OFFSET ?
  """, [*params, *_page(page, page_size)]


def all_merchants_count(scope: Scope, filters: FilterParams) -> Query:
    clause, params = build_where(scope, filters)
    where = _and(clause, _MERCHANT_SPENDING)
    return f"""
    SELECT COUNT(DISTINCT merchant_normalized) AS total
    FROM transactions
    {where}
  """, params


def transactions(
    scope: Scope, filters: FilterParams, page: int, page_size: int, sort_by: str, sort_dir: str
) -> Query:
    clause, params = build_where(scope, filters)
    sort = _TRANSACTION_SORTS.get(sort_by, "transaction_date")
    direction = "ASC" if sort_dir == "asc" else "DESC"
    return f"""
    SELECT * FROM transactions
    {clause}
    ORDER BY {sort} {direction}
    LIMIT ? OFFSET ?
  """, [*params, *_page(page, page_size)]


def transactions_count(scope: Scope, filters: FilterParams) -> Query:
    clause, params = build_where(scope, filters)
    return f"""SELECT COUNT(*) AS total FROM transactions {clause}""", params


def transaction_by_id(transaction_id: str) -> Query:
    return "SELECT * FROM transactions WHERE transaction_id = ?", [transaction_id]


def category_detail(scope: Scope, category: str, filters: FilterParams) -> Query:
    clause, params = build_where(scope, filters)
    where = _and(clause, "category_normalized = ?")
    return f"""
    SELECT * FROM transactions
    {where}
    ORDER BY transaction_date DESC
  """, [*params, category]


def merchant_detail(scope: Scope, merchant: str, filters: FilterParams) -> Query:
    clause, params = build_where(scope, filters)
    where = _and(clause, "merchant_normalized = ?")
    return f"""
    SELECT * FROM transactions
    {where}
    ORDER BY transaction_date DESC
  """, [*params, merchant]


def unresolved_transactions(scope: Scope, filters: FilterParams) -> Query:
    clause, params = build_where(scope, {**filters, "uncategorizedOnly": True})
    return f"""
    SELECT * FROM transactions
    {clause}
    ORDER BY transaction_date DESC
  """, params


def transfer_candidates(scope: Scope, filters: FilterParams) -> Query:
    """Candidates that already have a pair need no review."""
    clause, params = build_where(scope, {**filters, "transferCandidatesOnly": True})
    where = f"{clause} AND transfer_pair_id IS NULL"
    return f"""
    SELECT * FROM transactions
    {where}
    ORDER BY transaction_date DESC
  """, params


def transfer_pairs(scope: Scope, filters: FilterParams) -> Query:
    clause, params = build_where(scope, filters)
    where = f"{clause} AND" if clause else "WHERE"
    return f"""
    WITH paired AS (
      SELECT
        transfer_pair_id,
        transaction_id,
        transfer_match_confidence,
        transaction_date,
        ABS(amount) AS abs_amount,
        account_id,
        description_normalized,
        direction,
        is_internal_payment_candidate,
        ROW_NUMBER() OVER (PARTITION BY transfer_pair_id ORDER BY direction DESC, transaction_date) AS rn
      FROM transactions
      {where} transfer_pair_id IS NOT NULL
    )
    SELECT
      a.transfer_pair_id,
      a.transaction_id AS transaction1,
      b.transaction_id AS transaction2,
      a.transfer_match_confidence AS confidence,
      a.transaction_date AS date1,
      b.transaction_date AS date2,
      a.abs_amount AS amount,
      a.account_id AS account1,
      b.account_id AS account2,
      a.description_normalized AS description1,
      b.description_normalized AS description2,
      a.direction AS direction1,
      b.direction AS direction2,
      CASE WHEN a.is_internal_payment_candidate = 1 OR b.is_internal_payment_candidate = 1 THEN 1 ELSE 0 END AS is_internal_payment
    FROM paired a
    JOIN paired b ON a.transfer_pair_id = b.transfer_pair_id AND a.rn = 1 AND b.rn = 2
    ORDER BY a.transaction_date DESC
  """, params


def rule_impact(column: str, label: str) -> Query:
    """Count and sample the transactions whose `column` names one rule."""
    return f"""
    SELECT
      COUNT(*) AS count,
      (
        SELECT json_group_array(json_object(
          'description_raw', description_raw,
          'transaction_date', transaction_date,
          'amount', amount,
          'institution', institution
        ))
        FROM (
          SELECT description_raw, transaction_date, amount, institution
          FROM transactions JOIN accounts ON accounts.id = account_id
          WHERE {column} = ?
          ORDER BY transaction_date DESC
          LIMIT 5
        )
      ) AS sample_json
    FROM transactions
    WHERE {column} = ?
  """, [label, label]


def _metric_value(metric: str) -> str:
    if metric == "net":
        return f"COALESCE(SUM({_INCOME}), 0) - COALESCE({_EXPENSES}, 0)"
    return f"COALESCE({_EXPENSES}, 0)"


def calendar_year_series(scope: Scope, filters: FilterParams, metric: str) -> Query:
    clause, params = build_where(scope, filters)
    where = _and(clause, NOT_INTERNAL_FLOW)
    value = _metric_value(metric)
    return f"""
    SELECT
      strftime('%Y', transaction_date) AS year,
      {value} AS value
    FROM transactions
    {where}
    GROUP BY strftime('%Y', transaction_date)
    ORDER BY year
  """, params


def calendar_month_series(scope: Scope, filters: FilterParams, metric: str, year: str) -> Query:
    clause, params = build_where(scope, filters)
    where = _and(clause, f"{NOT_INTERNAL_FLOW} AND strftime('%Y', transaction_date) = ?")
    value = _metric_value(metric)
    return f"""
    SELECT
      strftime('%m', transaction_date) AS month,
      {value} AS value
    FROM transactions
    {where}
    GROUP BY strftime('%m', transaction_date)
    ORDER BY month
  """, [*params, year]


def calendar_year_heatmap(scope: Scope, filters: FilterParams, metric: str, year: str) -> Query:
    clause, params = build_where(scope, filters)
    where = _and(clause, f"{NOT_INTERNAL_FLOW} AND strftime('%Y', transaction_date) = ?")
    value = _metric_value(metric)
    return f"""
    SELECT
      transaction_date AS date,
      {value} AS value,
      COUNT(*) AS txn_count
    FROM transactions
    {where}
    GROUP BY transaction_date
    ORDER BY date
  """, [*params, year]


def calendar_day_heatmap(scope: Scope, filters: FilterParams, metric: str, year: str, month: str) -> Query:
    clause, params = build_where(scope, filters)
    where = _and(clause, f"{NOT_INTERNAL_FLOW} AND strftime('%Y-%m', transaction_date) = ?")
    value = _metric_value(metric)
    return f"""
    SELECT
      transaction_date AS date,
      {value} AS value,
      COUNT(*) AS txn_count
    FROM transactions
    {where}
    GROUP BY transaction_date
    ORDER BY date
  """, [*params, f"{year}-{month}"]


def day_of_week_series(scope: Scope, filters: FilterParams, metric: str) -> Query:
    clause, params = build_where(scope, filters)
    where = _and(clause, NOT_INTERNAL_FLOW)
    value = _metric_value(metric)
    return f"""
    SELECT
      strftime('%w', transaction_date) AS dow,
      {value} AS value,
      COUNT(*) AS txn_count,
      CAST({value} AS REAL) / NULLIF(COUNT(DISTINCT transaction_date), 0) AS avg_value
    FROM transactions
    {where}
    GROUP BY strftime('%w', transaction_date)
    ORDER BY dow
  """, params


# Meteorological seasons, northern hemisphere.
_SEASON = """CASE strftime('%m', transaction_date)
    WHEN '12' THEN 'Winter' WHEN '01' THEN 'Winter' WHEN '02' THEN 'Winter'
    WHEN '03' THEN 'Spring' WHEN '04' THEN 'Spring' WHEN '05' THEN 'Spring'
    WHEN '06' THEN 'Summer' WHEN '07' THEN 'Summer' WHEN '08' THEN 'Summer'
    ELSE 'Autumn'
  END"""


def season_series(scope: Scope, filters: FilterParams, metric: str) -> Query:
    clause, params = build_where(scope, filters)
    where = _and(clause, NOT_INTERNAL_FLOW)
    value = _metric_value(metric)
    return f"""
    SELECT
      {_SEASON} AS season,
      {value} AS value,
      COUNT(*) AS txn_count
    FROM transactions
    {where}
    GROUP BY {_SEASON}
    ORDER BY season
  """, params


def month_of_year_series(scope: Scope, filters: FilterParams, metric: str) -> Query:
    clause, params = build_where(scope, filters)
    where = _and(clause, NOT_INTERNAL_FLOW)
    value = _metric_value(metric)
    return f"""
    SELECT
      strftime('%m', transaction_date) AS month,
      {value} AS value,
      COUNT(*) AS txn_count
    FROM transactions
    {where}
    GROUP BY strftime('%m', transaction_date)
    ORDER BY month
  """, params


def account_summary(scope: Scope, filters: FilterParams) -> Query:
    """Summarize each account that has transactions.

    On a card, payments from the bank are neither income nor spending, matched or not.
    """
    clause, params = build_where(scope, filters)
    return f"""
    SELECT
      account_id,
      account_type,
      MIN(transaction_date) AS first_seen,
      MAX(transaction_date) AS last_seen,
      COUNT(*) AS transaction_count,
      COALESCE(SUM(CASE
        WHEN amount > 0
         AND transfer_pair_id IS NULL
         AND (subcategory_normalized IS NULL OR subcategory_normalized != 'Internal Sweep')
         AND NOT (COALESCE(category_normalized, '') = 'Reimbursement' AND amount > 0)
         AND (account_type != 'credit' OR
              category_normalized IS NULL OR
              category_normalized NOT IN ('Credit Card Payment', 'Transfers'))
        THEN amount ELSE 0 END), 0) AS total_income,
      COALESCE(
        SUM(CASE
          WHEN amount < 0
           AND transfer_pair_id IS NULL
           AND (subcategory_normalized IS NULL OR subcategory_normalized != 'Internal Sweep')
           AND (account_type != 'credit' OR
                category_normalized IS NULL OR
                category_normalized NOT IN ('Credit Card Payment', 'Transfers'))
          THEN ABS(amount) ELSE 0 END)
        - SUM(CASE
          WHEN amount > 0
           AND category_normalized = 'Reimbursement'
           AND transfer_pair_id IS NULL
          THEN amount ELSE 0 END)
      , 0) AS total_expenses
    FROM transactions JOIN accounts ON accounts.id = account_id
    {clause}
    GROUP BY account_id, account_type
    ORDER BY institution, short_name, account_type
  """, params
