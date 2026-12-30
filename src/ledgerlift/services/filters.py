"""Read filters from a URL query string."""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from typing import Any, TypedDict


class FilterParams(TypedDict, total=False):
    """Named as in the URL and in API responses."""

    startDate: str
    endDate: str
    institutions: list[str]
    accounts: list[int]  # their IDs
    categories: list[str]
    merchants: list[str]
    direction: str
    minAmount: float
    maxAmount: float
    search: str
    uncategorizedOnly: bool
    transferCandidatesOnly: bool
    householdTransfersOnly: bool  # between the accounts of a view and the others


_TEXT = ("startDate", "endDate", "search")
_LISTS = ("institutions", "accounts", "categories", "merchants")
_AMOUNTS = ("minAmount", "maxAmount")
_FLAGS = ("uncategorizedOnly", "transferCandidatesOnly", "householdTransfersOnly")
_KEYS = (*_TEXT, *_LISTS, *_AMOUNTS, *_FLAGS, "direction")

_DECIMAL = re.compile(r"[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?", re.ASCII)
_MAX_PAGE = 2**53 - 1


def first_values(pairs: Iterable[tuple[str, str]]) -> dict[str, str]:
    """Keep the first value of a repeated parameter."""
    values: dict[str, str] = {}
    for key, value in pairs:
        values.setdefault(key, value)
    return values


def _amount(value: str) -> float | None:
    text = value.strip() or "0"
    number = float(text) if _DECIMAL.fullmatch(text) else math.nan
    return number if math.isfinite(number) and number >= 0 else None


def parse_filters(query: Mapping[str, str]) -> FilterParams:
    """Return the filters in a query. One invalid value discards all of them."""
    filters: dict[str, Any] = {}
    for key in _KEYS:
        value = query.get(key)
        if not value:
            continue
        if key in _LISTS:
            items = [item for item in value.split(",") if item]
            if key == "accounts":
                if not all(re.fullmatch(r"\d{1,15}", item, re.ASCII) for item in items):
                    return {}
                items = [int(item) for item in items]
            filters[key] = items
        elif key in _FLAGS:
            if value in ("true", "1"):
                filters[key] = True
        elif key in _AMOUNTS:
            amount = _amount(value)
            if amount is None:
                return {}
            filters[key] = amount
        elif key == "direction" and value not in ("debit", "credit"):
            return {}
        else:
            filters[key] = value
    return filters  # type: ignore[return-value]


def without_dates(filters: FilterParams) -> FilterParams:
    return {k: v for k, v in filters.items() if k not in ("startDate", "endDate")}  # type: ignore[return-value]


def parse_monthly_filters(query: Mapping[str, str]) -> FilterParams:
    """Read each filter on its own, so one invalid value keeps the rest. Dates are ignored."""
    filters: dict[str, Any] = {}
    for key in _KEYS:
        if key in query:
            filters.update(parse_filters({key: query[key]}))
    return without_dates(filters)  # type: ignore[arg-type]


def parse_page(value: str | None) -> int:
    if value and re.fullmatch(r"\d{1,16}", value.strip(), re.ASCII):
        return min(max(int(value), 1), _MAX_PAGE)
    return 1
