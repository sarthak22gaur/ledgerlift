"""Group transactions that no rule has resolved, to help write rules."""

from __future__ import annotations

import csv
import sqlite3
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from ledgerlift.store import list_transactions


@dataclass(frozen=True)
class UnresolvedGroup:
    description: str
    count: int
    spend: float


def _is_unresolved(row: sqlite3.Row, what: str) -> bool:
    if what == "merchants":
        return not row["merchant_rule_id"]
    return not row["category_rule_id"] or row["category_normalized"] == "Uncategorized"


def unresolved_groups(conn: sqlite3.Connection, what: str) -> list[UnresolvedGroup]:
    """Group unresolved "merchants" or "categories" by description, most frequent first."""
    counts: Counter[str] = Counter()
    spend: Counter[str] = Counter()
    for row in list_transactions(conn):
        if not _is_unresolved(row, what):
            continue
        key = (what == "merchants" and row["merchant_normalized"]) or row["description_normalized"]
        counts[key] += 1
        spend[key] += abs(row["amount"])
    return [UnresolvedGroup(key, count, spend[key]) for key, count in counts.most_common()]


def write_unresolved_csv(groups: list[UnresolvedGroup], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["description", "count", "total_spend"])
        writer.writerows([g.description, g.count, f"{g.spend:.2f}"] for g in groups)
