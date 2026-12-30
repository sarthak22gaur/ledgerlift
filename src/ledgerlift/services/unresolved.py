"""Group transactions that no rule has resolved, to help write rules."""

from __future__ import annotations

import csv
import io
import re
import sqlite3
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from ledgerlift.exporters import as_text_cell
from ledgerlift.services.queries import Scope
from ledgerlift.services.rule_preview import rule_text
from ledgerlift.store import list_transactions


@dataclass(frozen=True)
class UnresolvedGroup:
    description: str
    count: int
    spend: float
    merchant: str | None = None  # the name it goes by so far, which can be a guess
    match: str | None = None  # the text for a rule that covers all of it, if one can
    exact: str = ""  # a pattern for an override, which always can


def _is_unresolved(row: sqlite3.Row, what: str) -> bool:
    if what == "merchants":
        return not row["merchant_rule_id"]
    return not row["category_rule_id"] or row["category_normalized"] == "Uncategorized"


def unresolved_groups(conn: sqlite3.Connection, scope: Scope, what: str) -> list[UnresolvedGroup]:
    """Group unresolved "merchants" or "categories" by description, most frequent first.

    Counts and amounts are those of the scope. How to match a group comes from every account,
    because a rule applies to all of them.
    """
    counts: Counter[str] = Counter()
    spend: Counter[str] = Counter()
    rows: dict[str, list[sqlite3.Row]] = defaultdict(list)
    for row in list_transactions(conn):
        if not _is_unresolved(row, what):
            continue
        key = (what == "merchants" and row["merchant_normalized"]) or row["description_normalized"]
        rows[key].append(row)
        if scope is None or row["account_id"] in scope:
            counts[key] += 1
            spend[key] += abs(row["amount"])
    return [
        UnresolvedGroup(key, count, spend[key], rows[key][-1]["merchant_normalized"], *_ways_to_match(rows[key]))
        for key, count in counts.most_common()
    ]


def _ways_to_match(rows: list[sqlite3.Row]) -> tuple[str | None, str]:
    raw = sorted({row["description_raw"] for row in rows})
    exact = f"^(?:{'|'.join(map(re.escape, raw))})$"
    # A transaction whose merchant the user set doesn't get to the merchant rules.
    if any((row["merchant_rule_id"] or "").startswith("override:") for row in rows):
        return None, exact
    return rule_text({row["description_normalized"] for row in rows}), exact


def count_unresolved(conn: sqlite3.Connection, scope: Scope, files: set[str]) -> int:
    """How many transactions of some source files have no category."""
    return sum(
        row["source_file_hash"] in files
        and (scope is None or row["account_id"] in scope)
        and _is_unresolved(row, "categories")
        for row in list_transactions(conn)
    )


def group_page(groups: list[UnresolvedGroup], page: int, page_size: int = 50) -> dict[str, Any]:
    """One page of groups, with the totals of all of them."""
    start = (page - 1) * page_size
    return {
        "data": [asdict(group) for group in groups[start : start + page_size]],
        "total": len(groups),
        "page": page,
        "pageSize": page_size,
        "transactions": sum(group.count for group in groups),
        "spend": sum(group.spend for group in groups),
    }


def unresolved_csv(groups: list[UnresolvedGroup]) -> bytes:
    text = io.StringIO(newline="")
    writer = csv.writer(text)
    writer.writerow(["description", "count", "total_spend"])
    writer.writerows([as_text_cell(g.description), g.count, f"{g.spend:.2f}"] for g in groups)
    return text.getvalue().encode()


def write_unresolved_csv(groups: list[UnresolvedGroup], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(unresolved_csv(groups))
