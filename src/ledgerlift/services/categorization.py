"""Find categorized transactions that are worth a second look."""

from __future__ import annotations

import logging
import re
from bisect import bisect_left
from typing import Any

Row = dict[str, Any]

logger = logging.getLogger(__name__)

MIXED_RETAILERS = frozenset({"Costco", "Amazon", "Walmart", "Target"})


class _Confirmed:
    """Recognize transactions whose category the user has already decided."""

    def __init__(self, overrides: list[Row]) -> None:
        self.ids: set[str] = set()
        self.patterns: list[re.Pattern[str]] = []
        for override in overrides:
            if not override.get("category"):
                continue
            if override.get("transaction_id"):
                self.ids.add(override["transaction_id"])
            elif override.get("pattern"):
                try:  # compiled as the rule engine does
                    self.patterns.append(re.compile(override["pattern"], re.IGNORECASE))
                except re.error as exc:
                    logger.debug("Ignoring override %s: %s", override.get("id"), exc)

    def __contains__(self, row: Row) -> bool:
        return (
            (row["category_rule_id"] or "").startswith("override:")
            or row["transaction_id"] in self.ids
            or any(pattern.search(row["description_raw"]) for pattern in self.patterns)
        )


class _Cohorts:
    """Amounts of comparable transactions: same currency, direction and merchant or category."""

    def __init__(self, rows: list[Row], field: str) -> None:
        self.field = field
        self.amounts: dict[tuple, list[float]] = {}
        self.members: set[str] = set()
        for row in rows:
            if row[field] and row["amount"] != 0:
                self.amounts.setdefault(self._key(row), []).append(abs(row["amount"]))
                self.members.add(row["transaction_id"])
        for amounts in self.amounts.values():
            amounts.sort()

    def _key(self, row: Row) -> tuple:
        return row["currency"], row["direction"], row[self.field]

    def unusual_amount(self, row: Row, baseline: str, minimum: int, threshold: float) -> Row | None:
        amounts = self.amounts.get(self._key(row)) if row[self.field] else None
        if not amounts:
            return None
        amount = abs(row["amount"])
        # Compare with the others only. Removing any equal amount gives the same median.
        skipped = bisect_left(amounts, amount) if row["transaction_id"] in self.members else None
        count = len(amounts) - (skipped is not None)
        if count < minimum:
            return None

        def at(index: int) -> float:
            return amounts[index + (skipped is not None and index >= skipped)]

        middle = count // 2
        median = at(middle) if count % 2 else (at(middle - 1) + at(middle)) / 2
        if median <= 0 or amount / median < threshold:
            return None
        return {
            "kind": "unusual-amount",
            "label": "Unusually large amount",
            "baseline": baseline,
            "ratio": amount / median,
            "median": median,
            "sampleCount": count,
            "currency": row["currency"],
        }


def detect_categorization_review(
    candidates: list[Row], baseline: list[Row], overrides: list[Row], page: int = 1, page_size: int = 50
) -> Row:
    """Return one page of transactions to review. A page past the end becomes the last one."""
    merchants = _Cohorts(baseline, "merchant_normalized")
    categories = _Cohorts(baseline, "category_normalized")
    confirmed = _Confirmed(overrides)

    reviewed = []
    for row in candidates:
        if not row["category_normalized"] or row in confirmed:
            continue
        rule = row["category_rule_id"] or ""
        reasons: list[Row] = []
        if row["merchant_normalized"] in MIXED_RETAILERS and rule and rule == row["merchant_rule_id"]:
            reasons.append(
                {"kind": "mixed-retailer", "label": "Mixed retailer with a merchant-default category"}
            )
        confidence = row["category_confidence"]
        if rule.startswith(("fuzzy:", "type:")) or (confidence is not None and confidence < 0.8):
            reasons.append({"kind": "weak-mapping", "label": "Weak category mapping"})
        unusual = merchants.unusual_amount(row, "merchant", 5, 3) or categories.unusual_amount(
            row, "category", 10, 5
        )
        if unusual:
            reasons.append(unusual)
        if reasons:
            reviewed.append({**row, "reviewReasons": reasons})

    # Newest first within the groups the second sort makes; it keeps this order for ties.
    reviewed.sort(key=lambda row: row["transaction_id"])
    reviewed.sort(key=lambda row: row["transaction_date"], reverse=True)
    reviewed.sort(key=lambda row: (-len(row["reviewReasons"]), row["currency"], -abs(row["amount"])))

    last_page = max(1, -(-len(reviewed) // page_size))
    page = min(max(1, page), last_page)
    return {
        "data": reviewed[(page - 1) * page_size : page * page_size],
        "total": len(reviewed),
        "page": page,
        "pageSize": page_size,
    }
