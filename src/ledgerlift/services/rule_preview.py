"""Suggest the text for a merchant rule, and say what a rule would do before it is saved."""

from __future__ import annotations

import re
import sqlite3
from collections import Counter
from collections.abc import Iterable
from typing import Any

from pydantic import BaseModel, ConfigDict

from ledgerlift.enrich.engine import RuleEngine
from ledgerlift.enrich.fuzzy_match import FuzzyMerchantMatcher
from ledgerlift.enrich.text_cleaning import clean_for_matching
from ledgerlift.pipeline import _row_to_txn
from ledgerlift.services.rules import Integer, MerchantMatch
from ledgerlift.store import list_merchant_rules, list_transactions

_DEFAULT_PRIORITY = 50
_EXAMPLES = 5
_DRAFT = "\0draft"  # an id that no rule has


def rule_text(descriptions: Iterable[str]) -> str | None:
    """The words that the rule engine finds at the start of all these descriptions, or None.

    The engine doesn't look at a description itself, but at what cleaning leaves of it.
    """
    common: list[str] | None = None
    for description in descriptions:
        words = clean_for_matching(description).split(" ")
        if common is None:
            common = words
        else:
            same = [a == b for a, b in zip(common, words)]
            common = common[: same.index(False) if False in same else len(same)]
    text = " ".join(common or [])
    # A date would limit the rule to that day.
    return re.split(r"\s+(?:on\s+)?\d{1,2}/\d{1,2}(?:/\d{2,4})?(?!\S)", text)[0] or None


class RuleDraft(BaseModel):
    """A merchant rule that isn't saved yet."""

    model_config = ConfigDict(strict=True)

    match: MerchantMatch
    merchant: str | None = None
    category: str | None = None
    priority: Integer | None = None  # None finds one that is high enough
    rule_id: Integer | None = None  # of the rule it would replace
    group: str | None = None  # the description it was started from


def preview_rule(conn: sqlite3.Connection, draft: RuleDraft) -> dict[str, Any]:
    """Apply a rule without saving it. Says which transactions it would name, and the priority it needs."""
    rules = [rule for rule in list_merchant_rules(conn) if rule["rule_id"] != draft.rule_id]
    new = {
        "id": _DRAFT, "priority": _DEFAULT_PRIORITY if draft.priority is None else draft.priority, "source": "user",
        "match": draft.match.model_dump(), "canonical_merchant": draft.merchant or _DRAFT, "category": draft.category,
    }
    [compiled] = RuleEngine(_merchant_rules_raw=[new]).merchant_rules
    similar = FuzzyMerchantMatcher([compiled])

    rows, wanted = [], []
    for row in list_transactions(conn):
        text = clean_for_matching(row["description_normalized"])
        if compiled.compiled.search(text):
            rows.append(row)
            if draft.group in (None, row["description_normalized"]):
                wanted.append(text)
        elif similar.find_match(text):
            rows.append(row)

    if draft.priority is None:
        # Go before the rules that these transactions have now.
        others = RuleEngine(enable_fuzzy=False, _merchant_rules_raw=rules).merchant_rules
        first = (next((rule.priority for rule in others if rule.compiled.search(text)), None) for text in set(wanted))
        new["priority"] = max([_DEFAULT_PRIORITY, *(priority + 1 for priority in first if priority is not None)])

    # As in store.RULE_ORDER, with the new rule as the user's latest.
    place = next(
        (i for i, rule in enumerate(rules)
         if rule["priority"] < new["priority"] or (rule["priority"] == new["priority"] and rule["source"] == "base")),
        len(rules),
    )
    engine = RuleEngine.from_db(conn, merchant_rules=[*rules[:place], new, *rules[place:]])

    direct = guessed = changed = renamed = 0
    examples: Counter[tuple[str, str | None, str | None]] = Counter()
    surprising = set()
    for row in rows:
        after = engine.enrich(_row_to_txn(row))
        if after.merchant_rule_id not in (_DRAFT, f"fuzzy:{_DRAFT}"):
            continue
        is_guess = after.merchant_rule_id != _DRAFT
        before = row["category_normalized"] if row["category_normalized"] != "Uncategorized" else None
        # Without a name or a category, nobody can tell yet which category rules will apply.
        differs = bool(draft.merchant or draft.category) and before is not None and after.category_normalized != before
        old_name = row["merchant_normalized"] if draft.merchant != row["merchant_normalized"] else None
        renames = bool(draft.merchant and old_name)
        direct += not is_guess
        guessed += is_guess
        changed += differs
        renamed += renames
        example = (row["description_normalized"], before, old_name if renames else None)
        examples[example] += 1
        # Names that no rule gave are only guesses, which a rule is meant to replace.
        if differs or is_guess or (renames and row["merchant_rule_id"]):
            surprising.add(example)
    shown = sorted(examples, key=lambda example: (example not in surprising, -examples[example], example[0], example[2] or ""))
    return {
        "priority": new["priority"],
        "count": direct + guessed,
        "similar": guessed,  # it only resembles their description
        "changed": changed,  # they have another category now
        "renamed": renamed,  # they go by another merchant name now
        "examples": [
            {
                "description": description, "category": category, "merchant": merchant,
                "count": examples[description, category, merchant],
            }
            for description, category, merchant in shown[:_EXAMPLES]
        ],
        "more": max(0, len(shown) - _EXAMPLES),
    }
