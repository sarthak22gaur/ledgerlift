"""Find out what a statement file is and which account it belongs to."""

from __future__ import annotations

import csv
import sqlite3
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from ledgerlift.accounts import Account, Owner, list_accounts, only_person
from ledgerlift.parsers import STATEMENT_TYPES
from ledgerlift.parsers.base import ParseError
from ledgerlift.pipeline import ReadStatement, read_statement
from ledgerlift.utils.pdf import extract_text_pages

UNSUPPORTED = "LedgerLift can't read this bank yet."

# Exports without the extra details have fewer columns. They are recognized, so that the
# parser can say what is missing.
_AMEX_COLUMNS = {"Date", "Description", "Amount", "Extended Details", "Appears On Your Statement As", "Category"}


@dataclass
class Detected:
    """What a file turned out to be. `reads` is empty when it can't be used."""

    reads: dict[str, ReadStatement] = field(default_factory=dict)  # by statement type
    numbers: tuple[str, ...] = ()  # of the account, as far as the file says
    supported: bool = True
    reason: str | None = None  # why it can't be used


def detect(path: Path, file_hash: str) -> Detected:
    """Recognize a file by its name and text, and read it with the parser that fits."""
    extension = path.suffix.lower()
    kinds = [kind for kind in STATEMENT_TYPES.values() if kind.extension == extension]
    if extension == ".csv":
        candidates = kinds if _is_amex_export(path) else []
    else:
        try:
            pages = extract_text_pages(path)
        except Exception:
            return Detected(reason="This PDF can't be opened. It may be damaged or protected with a password.")
        text = "\n".join(pages)
        if not text.strip():
            return Detected(reason="This PDF has no text in it. It may be a scan or a photo.")
        named = [kind for kind in kinds if kind.match_name(path.name)]
        worded = [kind for kind in kinds if kind.matches_text(text)]
        # Both agree on one kind, or whichever of them can be read decides.
        candidates = [kind for kind in named if kind in worded] or [*worded, *named]
    if not candidates:
        return Detected(supported=False, reason=UNSUPPORTED)

    result = Detected()
    reasons = []
    for kind in candidates:
        try:
            read = read_statement(path, file_hash, kind.id)
            if read.parsed.metadata.statement_end_date is None:
                raise ParseError("LedgerLift couldn't find the dates this file covers.")
        except ParseError as exc:
            reasons.append(str(exc))
            continue
        result.reads[kind.id] = read
        result.numbers = kind.numbers(path.name, read.parsed.metadata.account_number_last4)
    if not result.reads:
        result.reason = reasons[0]
    return result


def _is_amex_export(path: Path) -> bool:
    try:
        with open(path, newline="", encoding="utf-8") as fh:
            return _AMEX_COLUMNS <= {name.strip() for name in next(csv.reader(fh), [])}
    except (OSError, ValueError, csv.Error):
        return False


@dataclass(frozen=True)
class Found:
    """Where a file belongs, as far as that is certain."""

    possible: list[Account]  # every account of its kind
    account: Account | None = None
    new_for: Owner | None = None  # it is the first statement of a new account, which is theirs
    by_number: bool = False  # the account's number says so


def find_accounts(
    conn: sqlite3.Connection, statement_types: list[str], numbers: tuple[str, ...], owner: Owner | None = None
) -> Found:
    """Find the account a file belongs to. Without an account and `new_for`, the user has to say.

    `owner` is whose file it is, if the user said so. An account's number goes before that. With
    one person, everything is theirs.
    """
    possible = [a for a in list_accounts(conn) if a.statement_type in statement_types]
    if len(statement_types) != 1:
        return Found(possible)
    with_number = [account for account in possible if set(account.numbers) & set(numbers)]
    if len(with_number) == 1:
        return Found(possible, with_number[0], by_number=True)
    if (person := only_person(conn)) is not None:
        theirs, owner = possible, Owner(person)
    elif owner is None:
        return Found(possible)
    else:
        theirs = [account for account in possible if account.owner_id == owner.id]
        with_number = [account for account in theirs if account in with_number] or with_number
        if len(with_number) == 1:
            return Found(possible, with_number[0])
    if with_number:
        return Found(possible)  # several accounts end in these digits
    if not theirs:
        return Found(possible, new_for=owner)
    # An account can lack a number because nobody needed one to tell its files apart.
    [kind] = statement_types
    named_by_number = "last4" in (STATEMENT_TYPES[kind].file_name or "")
    if len(theirs) == 1 and (not numbers or not (theirs[0].numbers or named_by_number)):
        return Found(possible, theirs[0])
    return Found(possible)


@dataclass(frozen=True)
class Covered:
    """The days that a statement covers, and the account numbers it has."""

    start: date | None
    end: date | None
    numbers: tuple[str, ...] = ()

    def overlaps(self, other: Covered) -> bool:
        """Whether both can be the same statement. Those of two cards in one account aren't."""
        if None in (self.start, self.end, other.start, other.end):
            return False
        if self.numbers and other.numbers and not set(self.numbers) & set(other.numbers):
            return False
        return (min(self.end, other.end) - max(self.start, other.start)).days >= 1  # not just a boundary day


def covered_by(read: ReadStatement, numbers: tuple[str, ...]) -> Covered:
    meta = read.parsed.metadata
    return Covered(meta.statement_start_date, meta.statement_end_date, numbers)


def covered_by_saved(statement: sqlite3.Row) -> Covered:
    start, end = (
        date.fromisoformat(statement[key]) if statement[key] else None
        for key in ("statement_start_date", "statement_end_date")
    )
    return Covered(start, end, tuple(filter(None, (statement["account_numbers"] or "").split(","))))


def is_covered(conn: sqlite3.Connection, file_hash: str, account_id: int, days: Covered) -> bool:
    """Whether the account already has another statement for these days."""
    return any(
        days.overlaps(covered_by_saved(row))
        for row in conn.execute(
            "SELECT s.* FROM statements s JOIN source_files f ON f.file_hash = s.source_file_hash "
            "WHERE f.account_id = ? AND f.file_hash != ?",
            (account_id, file_hash),
        )
    )
