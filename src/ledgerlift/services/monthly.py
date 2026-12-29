"""Month arithmetic and month-to-month category comparison."""

from __future__ import annotations

import calendar
import re
from datetime import date
from typing import Any

Row = dict[str, Any]


def parse_month(value: str | None) -> str | None:
    return value if value and re.fullmatch(r"[1-9][0-9]{3}-(0[1-9]|1[0-2])", value) else None


def current_month(today: date) -> str:
    return f"{today.year:04d}-{today.month:02d}"


def shift_month(month: str, offset: int) -> str:
    index = int(month[:4]) * 12 + int(month[5:7]) - 1 + offset
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def _last_day(month: str) -> int:
    return calendar.monthrange(int(month[:4]), int(month[5:7]))[1]


def month_range(month: str, through_day: int | None = None) -> dict[str, str]:
    last = _last_day(month)
    day = last if through_day is None else min(through_day, last)
    return {"startDate": f"{month}-01", "endDate": f"{month}-{day:02d}"}


def comparison_day(
    month: str, latest_imported: str | None, latest_in_month: str | None, today: date
) -> int | None:
    """Return the day to compare months through, or None to compare whole months.

    A month that is still running, or only partly imported, is compared with the same
    number of days in earlier months.
    """
    if month == current_month(today):
        return min(today.day, int(latest_in_month[8:10])) if latest_in_month else today.day
    if latest_in_month and latest_imported and latest_imported[:7] == month:
        day = int(latest_in_month[8:10])
        if day < _last_day(month):
            return day
    return None


def _has_data(rows: list[Row]) -> bool:
    return bool(rows) and rows[0]["importedCount"] > 0


def compare_categories(
    actual: list[Row], comparison: list[Row], previous: list[list[Row]]
) -> list[Row]:
    """Combine a month's spending with the same period in the months before, newest first."""

    def by_category(rows: list[Row]) -> dict[str, Row]:
        return {row["category"]: row for row in rows if row["count"] > 0}

    def amount(rows: dict[str, Row], category: str) -> float:
        return rows[category]["amount"] if category in rows else 0

    current, compared = by_category(actual), by_category(comparison)
    history = [by_category(rows) for rows in previous]
    has_previous = _has_data(previous[0])
    has_average = all(_has_data(rows) for rows in previous)
    total = sum(row["amount"] for row in actual)

    result = []
    for category in dict.fromkeys(c for rows in (current, compared, *history) for c in rows):
        spent, comparable = amount(current, category), amount(compared, category)
        before = amount(history[0], category) if has_previous else None
        result.append({
            "category": category,
            "amount": spent,
            "count": current[category]["count"] if category in current else 0,
            "percentage": spent / total * 100 if total > 0 else 0,
            "comparisonAmount": comparable,
            "previousAmount": before,
            "previousDifference": None if before is None else comparable - before,
            "previousPercent": (comparable - before) / before * 100 if before else None,
            "threeMonthAverage": (
                sum(amount(rows, category) for rows in history) / len(history) if has_average else None
            ),
            "isNew": before == 0 and comparable > 0,
        })
    result.sort(key=lambda row: (-row["amount"], row["category"].casefold(), row["category"]))
    return result
