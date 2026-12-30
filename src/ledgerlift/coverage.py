"""Statement coverage analysis: find missing statements across all accounts."""

from __future__ import annotations

import logging
import sqlite3
from calendar import monthrange
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, timedelta

from ledgerlift.accounts import list_accounts

logger = logging.getLogger(__name__)

Month = tuple[int, int]

# Banks take a few days to publish a statement, and a cycle can close a few days later than usual.
PUBLISHED_AFTER = timedelta(days=7)
# Fewer days than this between two statements is a cycle that shifted, not a missing statement.
_SHORTEST_GAP = timedelta(days=15)
# The first statement of a new account can be this short.
_SHORTEST_FIRST = timedelta(days=7)
# The old and the new number of a replaced card can both have a statement for about one cycle.
_REPLACED_WITHIN = timedelta(days=35)
# A card without statements for this long, while the account's other card has them, is no longer used.
_STOPPED_AFTER = timedelta(days=100)


@dataclass
class AccountCoverage:
    institution: str
    account_name: str
    statement_count: int
    first_date: date
    last_date: date
    covered_months: set[Month]  # without the missing ones
    missing_months: list[Month]  # sorted
    opened_date: date | None = None
    closed_date: date | None = None


@dataclass(frozen=True)
class _Period:
    start: date
    end: date
    numbers: frozenset[str] = frozenset()
    is_export: bool = False


def _day(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def _month(day: date) -> Month:
    return day.year, day.month


def _months(first: Month, last: Month) -> Iterator[Month]:
    for index in range(first[0] * 12 + first[1] - 1, last[0] * 12 + last[1]):
        yield index // 12, index % 12 + 1


def _shift(day: date, months: int) -> date:
    """The same day of another month. The last day of a month stays the last one."""
    index = day.year * 12 + day.month - 1 + months
    year, month = index // 12, index % 12 + 1
    last = monthrange(year, month)[1]
    is_last = day.day == monthrange(day.year, day.month)[1]
    return date(year, month, last if is_last else min(day.day, last))


def _by_card(periods: list[_Period]) -> list[list[_Period]]:
    """Separate the statements of cards that were used side by side.

    A card that replaced another one continues its statements. Statements without a number
    can belong to any card, so they count for each.
    """
    cards: list[tuple[set[str], list[_Period]]] = []
    for period in periods:
        if not period.numbers:
            continue
        same = [card for card in cards if card[0] & period.numbers]
        cards = [card for card in cards if card not in same]
        cards.append((
            set(period.numbers).union(*(card[0] for card in same)),
            [*(p for card in same for p in card[1]), period],
        ))
    lines: list[list[_Period]] = []
    for _, own in sorted(cards, key=lambda card: min(p.start for p in card[1])):
        start = min(p.start for p in own)
        earlier = [line for line in lines if max(p.end for p in line) - start <= _REPLACED_WITHIN]
        if earlier:
            max(earlier, key=lambda line: max(p.end for p in line)).extend(own)
        else:
            lines.append(own)
    unnumbered = [period for period in periods if not period.numbers]
    return [sorted(line + unnumbered, key=lambda p: p.start) for line in lines] or [unnumbered]


def _ends_before(end: date, after: date, shortest_first: timedelta = _SHORTEST_GAP) -> Iterator[date]:
    """When the statements that would fill the time from `after` to `end` closed, latest first."""
    if end - after < _SHORTEST_GAP:
        return
    count = 0
    while (day := _shift(end, -count)) - after >= shortest_first:
        yield day
        count += 1


def _missing_statements(
    periods: list[_Period], today: date, opened: date | None, closed: date | None, in_use: bool
) -> set[Month]:
    """The months in which the missing statements of one card would have closed."""
    missing: set[Month] = set()
    if opened is not None:
        ends = _ends_before(periods[0].start - timedelta(days=1), opened - timedelta(days=1), _SHORTEST_FIRST)
        missing.update(map(_month, ends))
    last = periods[0].end
    for period in periods[1:]:
        missing.update(map(_month, _ends_before(period.start - timedelta(days=1), last)))
        last = max(last, period.end)
    # The newest ones, as far as the bank should have them by now.
    previous, count = last, 1
    while in_use and (end := _shift(last, count)) + PUBLISHED_AFTER <= today:
        if closed is not None and closed < end:
            if closed - previous >= _SHORTEST_GAP:
                missing.add(_month(closed))
            break
        missing.add(_month(end))
        previous, count = end, count + 1
    return missing


def analyze_coverage(
    conn: sqlite3.Connection, today: date | None = None, published_only: bool = False
) -> list[AccountCoverage]:
    """Find the months each account has no statement for, and those a missing statement closes in.

    A statement covers its own dates. An export has only those of its transactions, so for
    exports a month counts as covered when any of it is. With `published_only`, nothing is
    missing that the bank may not have made available yet.
    """
    today = today or date.today()
    lifecycle = {
        account.key: (_day(account.opened_date), _day(account.closed_date)) for account in list_accounts(conn)
    }

    accounts: dict[tuple[str, str], list[_Period]] = defaultdict(list)
    for institution, name, start, end, numbers, path in conn.execute(
        "SELECT s.institution, s.account_name, statement_start_date, statement_end_date, account_numbers, "
        "relative_path FROM statements s JOIN source_files f ON f.file_hash = s.source_file_hash"
    ):
        if not institution or not name or not start or not end:
            continue
        try:
            period = _Period(
                date.fromisoformat(start), date.fromisoformat(end),
                frozenset(filter(None, (numbers or "").split(","))), path.lower().endswith(".csv"),
            )
        except ValueError:
            continue
        accounts[institution, name].append(period)

    results: list[AccountCoverage] = []
    for (institution, name), periods in sorted(accounts.items()):
        periods.sort(key=lambda p: (p.start, p.end))
        statements = [p for p in periods if not p.is_export]
        opened, closed = lifecycle.get((institution, name), (None, None))
        covered = {month for p in periods for month in _months(_month(p.start), _month(p.end))}

        first, last = min(covered), _month(today)
        if statements and published_only:
            last = max(covered)  # what comes after it is looked at statement by statement
        else:
            if published_only:
                last = _month(today.replace(day=1) - timedelta(days=1))
            if opened is not None:
                first = min(first, _month(opened))
            if closed is not None:
                last = min(last, _month(closed))
        missing = {month for month in _months(first, last) if month not in covered}
        if statements:
            newest = max(p.end for p in statements)
            for card in _by_card(statements):
                in_use = newest - max(p.end for p in card) <= _STOPPED_AFTER
                missing |= _missing_statements(card, today, opened, closed, in_use)

        results.append(AccountCoverage(
            institution=institution,
            account_name=name,
            statement_count=len(periods),
            first_date=periods[0].start,
            last_date=max(p.end for p in periods),
            covered_months=covered - missing,
            missing_months=sorted(missing),
            opened_date=opened,
            closed_date=closed,
        ))
    return results


def format_month(year: int, month: int) -> str:
    """Format (year, month) as 'YYYY-MM'."""
    return f"{year}-{month:02d}"
