"""Find the purchases that two exports of the same account have in common.

Exports overlap whenever their dates do, and nothing in them says so. Rows are paired one
to one, the surest pairs first. A pair that is only likely becomes a question.
"""

from __future__ import annotations

import hashlib
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date

from rapidfuzz import fuzz

DAYS_APART = 5  # between a purchase and its posting

Period = tuple[date, date]

SAME, DIFFERENT = "same", "different"


@dataclass(frozen=True)
class Purchase:
    """One row of a file, or one transaction in the ledger."""

    key: int | str
    day: date
    direction: str
    cents: int  # never negative
    description: str
    reference: str | None = None
    file: str = ""
    periods: tuple[Period, ...] = ()  # the days covered by the files it is in
    references: frozenset[str] = frozenset()  # that identify it, from all the files it is in

    @property
    def text(self) -> str:
        return " ".join(self.description.casefold().split())

    @property
    def looks(self) -> tuple[date, str, int, str]:
        return self.day, self.direction, self.cents, self.text


@dataclass(frozen=True)
class Question:
    """Rows that might already be in the ledger. rows[i] might be the same as known[i]."""

    id: str
    rows: tuple[Purchase, ...]
    known: tuple[Purchase, ...]
    about_override: bool = False  # they are the same, and the question is which one to keep


@dataclass
class Matches:
    pairs: dict[int | str, int | str] = field(default_factory=dict)  # row key -> transaction key
    questions: list[Question] = field(default_factory=list)
    different: list[tuple[int | str, int | str]] = field(default_factory=list)  # as the user answered


def identifying(references: Iterable[str | None]) -> list[frozenset[str]]:
    """For each row of one file, the reference that identifies it. One used twice doesn't."""
    references = list(references)
    uses = Counter(references)
    return [frozenset([r]) if r and uses[r] == 1 else frozenset() for r in references]


def _on_shared_days(row: Purchase, known: Purchase) -> bool:
    return any(
        max(a[0], b[0]) <= min(row.day, known.day) and max(row.day, known.day) <= min(a[1], b[1])
        for a in row.periods
        for b in known.periods
    )


Allowed = Callable[[Purchase, Purchase], bool]


def _pair_up(rows: list[Purchase], items: list[Purchase], allowed: Allowed) -> list[tuple[Purchase, Purchase]]:
    """Pair as many as possible, in order. Earlier pairs change partners if that makes room."""
    taken: dict[int, int] = {}  # position in items -> position in rows

    def place(row: int, tried: set[int]) -> bool:
        options = [i for i, item in enumerate(items) if i not in tried and allowed(rows[row], item)]
        for i in options:
            if i not in taken:
                taken[i] = row
                return True
        for i in options:
            if i not in tried:
                tried.add(i)
                if place(taken[i], tried):
                    taken[i] = row
                    return True
        return False

    for row in range(len(rows)):
        place(row, set())
    return [(rows[row], items[i]) for i, row in sorted(taken.items(), key=lambda pair: pair[1])]


def match(
    rows: list[Purchase],
    known: list[Purchase],
    answers: Mapping[str, str] | None = None,
    allowed: Allowed = lambda row, item: True,
) -> Matches:
    """Pair the rows of one file with transactions that other files put in the account.

    Those that come first in `known` are taken first. `allowed` rules out pairs that are
    already known to be different purchases.
    """
    answers = answers or {}
    result = Matches()
    open_rows = {row.key: row for row in rows}
    open_known = {item.key: item for item in known}
    asked: Counter[str] = Counter()

    def pair(row: Purchase, item: Purchase) -> None:
        del open_rows[row.key], open_known[item.key]
        result.pairs[row.key] = item.key

    def ask(pairs: list[tuple[Purchase, Purchase]]) -> bool:
        """Apply the answer, or add the question. Returns whether these rows are dealt with."""
        content = repr([(*side.looks, side.reference) for couple in pairs for side in couple])
        asked[content] += 1
        question_id = hashlib.sha256(f"{content}|{asked[content]}".encode()).hexdigest()[:16]
        answer = answers.get(question_id)
        if answer == DIFFERENT:
            result.different += [(row.key, item.key) for row, _ in pairs for _, item in pairs]
            return False
        for row, item in pairs:
            pair(row, item)
        if answer != SAME:
            result.questions.append(
                Question(question_id, tuple(row for row, _ in pairs), tuple(item for _, item in pairs))
            )
            for row, _ in pairs:
                del result.pairs[row.key]
        return True

    # 1. The same reference and amount, even if the date or description changed.
    by_reference = defaultdict(list)
    for item in known:
        for reference in item.references:
            by_reference[reference, item.cents, item.direction].append(item)
    for row in rows:
        same = [
            item
            for reference in sorted(row.references)
            for item in by_reference.get((reference, row.cents, row.direction), ())
            if item.key in open_known and abs((item.day - row.day).days) <= DAYS_APART and allowed(row, item)
        ]
        if same:
            pair(row, min(same, key=lambda item: abs((item.day - row.day).days)))

    # 2. Rows that look the same, by count, unless both have a reference.
    alike: dict[tuple, tuple[list[Purchase], list[Purchase]]] = defaultdict(lambda: ([], []))
    for row in open_rows.values():
        alike[row.looks][0].append(row)
    for item in open_known.values():
        if item.looks in alike:
            alike[item.looks][1].append(item)
    differing = []
    for group_rows, group_known in alike.values():
        with_reference = [row for row in group_rows if row.references]
        without = [row for row in group_rows if not row.references]
        known_with = [item for item in group_known if item.references]
        known_without = [item for item in group_known if not item.references]
        # Rows with a reference can only take the transactions that have none, so they go first.
        for row, item in _pair_up(with_reference, known_without, allowed):
            pair(row, item)
        # Two of these with one reference are the same purchase, not merged yet. It is there once.
        taken = {reference for item in known_with if item.key not in open_known for reference in item.references}
        rest = []
        for item in (*known_with, *known_without):
            if item.key in open_known and not item.references & taken:
                rest.append(item)
                taken |= item.references
        for row, item in _pair_up(without, rest, allowed):
            pair(row, item)
        left = [row for row in with_reference if row.key in open_rows]
        known_left = [item for item in known_with if item.key in open_known]
        if pairs := _pair_up(left, known_left, allowed):
            differing.append(pairs)

    # 3. They look the same, but their references differ.
    for pairs in differing:
        ask(pairs)

    # 4. Left over on both sides, on days that both files cover.
    candidates = []
    known_by_side = defaultdict(list)
    for item in open_known.values():
        known_by_side[item.direction].append(item)
    for row in open_rows.values():
        for item in known_by_side[row.direction]:
            days = abs((item.day - row.day).days)
            if days > DAYS_APART or item.looks == row.looks or not _on_shared_days(row, item) or not allowed(row, item):
                continue
            same_reference = bool(row.references & item.references)
            if row.cents == item.cents or same_reference:
                likeness = fuzz.token_set_ratio(row.text, item.text)
                candidates.append((not same_reference, days, -likeness, row.looks, item.looks, row, item))
    for *_, row, item in sorted(candidates, key=lambda c: c[:5]):
        if row.key in open_rows and item.key in open_known:
            ask([(row, item)])
    return result
