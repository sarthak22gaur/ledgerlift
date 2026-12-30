"""The accounts in a ledger, their numbers and names.

An account is identified by its institution and account name. The account name never
changes, because transactions, rules and links refer to it. People see the display name.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from ledgerlift.parsers import STATEMENT_TYPES, default_statement_type


@dataclass(frozen=True)
class Account:
    institution: str
    name: str
    statement_type: str | None = None
    display_name: str | None = None
    opened_date: str | None = None
    closed_date: str | None = None
    numbers: tuple[str, ...] = ()  # the last four characters of each

    @property
    def key(self) -> tuple[str, str]:
        return self.institution, self.name

    @property
    def id(self) -> str:
        return f"{self.institution}/{self.name}"


def list_accounts(conn: sqlite3.Connection) -> list[Account]:
    numbers: dict[int, list[str]] = defaultdict(list)
    for account_id, last4 in conn.execute(
        "SELECT account_id, last4 FROM account_numbers WHERE last4 IS NOT NULL ORDER BY rowid"
    ):
        numbers[account_id].append(last4)
    return [
        Account(*row, numbers=tuple(numbers[account_id]))
        for account_id, *row in conn.execute(
            "SELECT id, institution, account_name, statement_type, display_name, opened_date, closed_date "
            "FROM accounts ORDER BY institution, account_name"
        )
    ]


def find_account(conn: sqlite3.Connection, institution: str, name: str) -> Account | None:
    return next((a for a in list_accounts(conn) if a.key == (institution, name)), None)


def statement_type_of(conn: sqlite3.Connection, institution: str, name: str) -> str | None:
    account = find_account(conn, institution, name)
    if account is not None and account.statement_type in STATEMENT_TYPES:
        return account.statement_type
    return default_statement_type(institution, name)


# The functions below leave the commit to their caller.


def ensure_account(
    conn: sqlite3.Connection,
    institution: str,
    name: str,
    statement_type: str | None = None,
    display_name: str | None = None,
    numbers: Iterable[str] = (),
) -> None:
    """Add an account, or fill in what an existing one lacks."""
    conn.execute(
        "INSERT INTO accounts (institution, account_name, statement_type, display_name) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(institution, account_name) DO UPDATE SET "
        "statement_type = COALESCE(statement_type, excluded.statement_type), "
        "display_name = COALESCE(display_name, excluded.display_name)",
        (institution, name, statement_type or default_statement_type(institution, name), display_name),
    )
    _add_numbers(conn, institution, name, numbers)


def _add_numbers(conn: sqlite3.Connection, institution: str, name: str, numbers: Iterable[str]) -> None:
    conn.executemany(
        "INSERT OR IGNORE INTO account_numbers (account_id, last4) "
        "SELECT id, ? FROM accounts WHERE institution = ? AND account_name = ?",
        [(number, institution, name) for number in numbers],
    )


def learn_numbers(conn: sqlite3.Connection, institution: str, name: str, numbers: Iterable[str]) -> list[str]:
    """Note the numbers a file has, except those that belong to another account of its kind.

    Returns the ones that are new.
    """
    account = find_account(conn, institution, name)
    others = {
        number for other in list_accounts(conn)
        if other.statement_type == account.statement_type and other.key != account.key
        for number in other.numbers
    }
    new = [number for number in numbers if number not in others and number not in account.numbers]
    _add_numbers(conn, institution, name, new)
    return new


def move_numbers(conn: sqlite3.Connection, old: tuple[str, str], new: tuple[str, str], numbers: Iterable[str]) -> None:
    """Let the next files with these numbers go to another account."""
    numbers = list(numbers)
    account_id = "(SELECT id FROM accounts WHERE institution = ? AND account_name = ?)"
    for number in numbers:
        conn.execute(
            f"UPDATE OR IGNORE account_numbers SET account_id = {account_id} WHERE last4 = ? AND account_id = {account_id}",
            (*new, number, *old),
        )
        conn.execute(f"DELETE FROM account_numbers WHERE last4 = ? AND account_id = {account_id}", (number, *old))
    _add_numbers(conn, *new, numbers)


def save_account(conn: sqlite3.Connection, account: Account) -> None:
    """Add an account or replace what is known about it. Its numbers keep dates of their own."""
    ensure_account(conn, *account.key)
    conn.execute(
        "UPDATE accounts SET statement_type = COALESCE(?, statement_type), display_name = ?, "
        "opened_date = ?, closed_date = ? WHERE institution = ? AND account_name = ?",
        (account.statement_type, account.display_name, account.opened_date, account.closed_date, *account.key),
    )
    this_account = "account_id = (SELECT id FROM accounts WHERE institution = ? AND account_name = ?)"
    conn.execute(
        f"DELETE FROM account_numbers WHERE {this_account} "
        "AND (last4 IS NULL OR last4 NOT IN (SELECT value FROM json_each(?)))",
        (*account.key, json.dumps(account.numbers)),
    )
    _add_numbers(conn, *account.key, account.numbers)
    if len(account.numbers) == 1:  # then its dates are the account's
        conn.execute(
            f"UPDATE account_numbers SET opened_date = ?, closed_date = ? WHERE {this_account}",
            (account.opened_date, account.closed_date, *account.key),
        )


def suggest_display_name(statement_type: str, numbers: Iterable[str] = ()) -> str:
    label = STATEMENT_TYPES[statement_type].label
    return " ".join([label, *(f"••{number}" for number in numbers)])


def new_account_name(conn: sqlite3.Connection, statement_type: str, numbers: tuple[str, ...] = ()) -> str:
    """Pick an unused account name, such as credit, credit-1234 or credit-2."""
    kind = STATEMENT_TYPES[statement_type]
    taken = {
        row[0]
        for table in ("accounts", "source_files", "transactions")
        for row in conn.execute(
            f"SELECT DISTINCT account_name FROM {table} WHERE institution = ?", (kind.institution,)
        )
    }
    base = kind.account_name
    candidates = [base, *(f"{base}-{number}" for number in numbers if re.fullmatch(r"\w{4}", number, re.ASCII))]
    candidates += [f"{base}-{n}" for n in range(2, len(taken) + 3)]
    return next(name for name in candidates if name not in taken)


def create_account(
    conn: sqlite3.Connection, statement_type: str, display_name: str | None, numbers: tuple[str, ...] = ()
) -> Account:
    kind = STATEMENT_TYPES[statement_type]
    name = new_account_name(conn, statement_type, numbers)
    display_name = (display_name or "").strip() or suggest_display_name(statement_type, numbers)
    ensure_account(conn, kind.institution, name, statement_type, display_name, numbers)
    return Account(kind.institution, name, statement_type, display_name, numbers=numbers)


# --- YAML -----------------------------------------------------------------------


Dates = tuple[str | None, str | None]  # opened and closed


def _dates_of_account(dates: list[Dates]) -> Dates:
    """An account opened with its first number, and is closed when every number is."""
    opened, closed = ([value for value in column if value] for column in zip(*dates))
    return min(opened, default=None), max(closed) if closed and len(closed) == len(dates) else None


def to_entries(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """List the accounts as in accounts.yaml, which has one entry per number with its dates.

    The account's own dates are added when they don't follow from those.
    """
    entries = []
    for account in list_accounts(conn):
        numbers = [tuple(row) for row in conn.execute(
            "SELECT last4, n.opened_date, n.closed_date FROM account_numbers n JOIN accounts a ON a.id = account_id "
            "WHERE institution = ? AND account_name = ? ORDER BY n.rowid", account.key,
        )]
        own = (account.opened_date, account.closed_date)
        extra = {}
        if not any(row[1] or row[2] for row in numbers):
            numbers = [(row[0], *own) for row in numbers] or [(None, *own)]
        elif _dates_of_account([row[1:] for row in numbers]) != own:
            extra = {"account_opened_date": own[0], "account_closed_date": own[1]}
        for last4, opened, closed in numbers:
            values = {
                "last4": last4,
                "institution": account.institution,
                "account_name": account.name,
                "opened_date": opened,
                "closed_date": closed,
                "statement_type": account.statement_type,
                "display_name": account.display_name,
            }
            entries.append({key: value for key, value in values.items() if value is not None} | extra)
    return entries


def _text(entry: dict[str, Any], key: str) -> str | None:
    return str(entry[key]) if entry.get(key) not in (None, "") else None


def entry_key(entry: dict[str, Any]) -> tuple[str, str, str | None]:
    return (
        entry.get("institution") or "",
        entry.get("account_name") or entry.get("account") or "",
        _text(entry, "last4"),
    )


def distinct(entries: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """The last entry for each number, and every one without a number."""
    keys = {(entry_key(entry), None if entry_key(entry)[2] else n): entry for n, entry in enumerate(entries)}
    return list(keys.values())


def add_number(conn: sqlite3.Connection, entry: dict[str, Any]) -> None:
    """Save the number of an accounts.yaml entry with its dates. The account has to exist."""
    institution, name, last4 = entry_key(entry)
    conn.execute(
        "INSERT INTO account_numbers (account_id, last4, opened_date, closed_date) "
        "SELECT id, ?, ?, ? FROM accounts WHERE institution = ? AND account_name = ? "
        "ON CONFLICT(account_id, last4) DO UPDATE SET opened_date = excluded.opened_date, "
        "closed_date = excluded.closed_date",
        (last4, _text(entry, "opened_date"), _text(entry, "closed_date"), institution, name),
    )


def save_entries(conn: sqlite3.Connection, entries: Iterable[dict[str, Any]]) -> None:
    """Save accounts.yaml entries. Those for one account are combined, and all their dates count.

    Files from before accounts had types and names leave those as they are.
    """
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for entry in distinct(entries):
        groups[entry_key(entry)[:2]].append(entry)
    for (institution, name), rows in groups.items():
        dates = [(_text(row, "opened_date"), _text(row, "closed_date")) for row in rows]
        given = next((row for row in rows if "account_opened_date" in row or "account_closed_date" in row), None)
        opened, closed = _dates_of_account(dates) if given is None else (
            _text(given, "account_opened_date"), _text(given, "account_closed_date")
        )
        kind = next((v for row in rows if (v := _text(row, "statement_type")) in STATEMENT_TYPES), None)
        ensure_account(conn, institution, name, kind)
        conn.execute(
            "UPDATE accounts SET opened_date = ?, closed_date = ?, statement_type = COALESCE(?, statement_type), "
            "display_name = COALESCE(?, display_name) WHERE institution = ? AND account_name = ?",
            (
                opened, closed, kind,
                next((value for row in rows if (value := _text(row, "display_name"))), None),
                institution, name,
            ),
        )
        conn.execute(
            "DELETE FROM account_numbers WHERE last4 IS NULL AND account_id = "
            "(SELECT id FROM accounts WHERE institution = ? AND account_name = ?)", (institution, name),
        )
        for row, own in zip(rows, dates):
            # One entry without a number says nothing that the account doesn't.
            if entry_key(row)[2] is not None or (len(rows) > 1 and any(own)):
                add_number(conn, row)
