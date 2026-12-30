"""Describe which months of statements each account has."""

from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any

from ledgerlift.coverage import AccountCoverage, analyze_coverage, format_month
from ledgerlift.services.queries import Scope

Month = tuple[int, int]


def group_months(months: list[Month]) -> list[tuple[Month, Month]]:
    """Join consecutive (year, month) pairs into (first, last) ranges."""
    ranges: list[tuple[Month, Month]] = []
    for year, month in months:
        previous = (year, month - 1) if month > 1 else (year - 1, 12)
        if ranges and ranges[-1][1] == previous:
            ranges[-1] = (ranges[-1][0], (year, month))
        else:
            ranges.append(((year, month), (year, month)))
    return ranges


def _describe(coverage: AccountCoverage) -> dict[str, Any]:
    return {
        "account": coverage.account.describe(),
        "statement_count": coverage.statement_count,
        "first_date": coverage.first_date.isoformat(),
        "last_date": coverage.last_date.isoformat(),
        "opened_date": coverage.opened_date.isoformat() if coverage.opened_date else None,
        "closed_date": coverage.closed_date.isoformat() if coverage.closed_date else None,
        "covered_months": [format_month(*month) for month in sorted(coverage.covered_months)],
        "missing_months": [format_month(*month) for month in coverage.missing_months],
    }


def coverage_report(conn: sqlite3.Connection, scope: Scope, today: date | None = None) -> list[dict[str, Any]]:
    """Coverage by account, without statements that the bank may not have made available yet."""
    return [
        _describe(coverage)
        for coverage in analyze_coverage(conn, today, published_only=True)
        if scope is None or coverage.account.id in scope
    ]
