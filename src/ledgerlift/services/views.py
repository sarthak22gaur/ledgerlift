"""Whose numbers to show: everyone's, one person's, or those of the shared accounts.

This is the only place where people become accounts. Everything that reads the ledger gets the
accounts of a view as its `scope`, and knows nothing about people.
"""

from __future__ import annotations

import re
import sqlite3
import unicodedata
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from ledgerlift.accounts import SHARED, accounts_by_id, list_people
from ledgerlift.services import queries
from ledgerlift.services.filters import FilterParams


class UnknownPerson(Exception):
    """A view of someone who isn't in the ledger. It must never fall back to everyone's numbers."""

    def __init__(self) -> None:
        super().__init__("That person is no longer in this ledger.")


@dataclass(frozen=True)
class Everyone:
    pass


@dataclass(frozen=True)
class Person:
    id: int
    with_shared: bool = False


@dataclass(frozen=True)
class Shared:
    pass


View = Everyone | Person | Shared


def parse_view(query: Mapping[str, str]) -> View:
    """Read `person=2`, `person=2&shared=1` or `person=shared`. Without `person`, it is everyone."""
    person = query.get("person")
    if person is None:
        return Everyone()
    if person == SHARED:
        return Shared()
    if not re.fullmatch(r"\d{1,15}", person, re.ASCII):
        raise UnknownPerson
    return Person(int(person), query.get("shared") == "1")


def accounts_in(conn: sqlite3.Connection, view: View) -> queries.Scope:
    """The IDs of the accounts in a view, or None for all of them."""
    if isinstance(view, Everyone):
        return None
    people = list_people(conn)
    if isinstance(view, Person):
        if view.id not in people:
            raise UnknownPerson
        owners = {view.id, None} if view.with_shared else {view.id}
    elif len(people) == 1:  # nobody to share with
        raise UnknownPerson
    else:
        owners = {None}
    return tuple(account.id for account in accounts_by_id(conn).values() if account.owner_id in owners)


def file_label(conn: sqlite3.Connection, view: View) -> str:
    """How a view is written in the name of a file, such as pat-and-shared. Empty for everyone."""
    if isinstance(view, Everyone):
        return ""
    if isinstance(view, Shared):
        return SHARED
    name = unicodedata.normalize("NFKD", list_people(conn)[view.id]).encode("ascii", "ignore").decode().lower()
    label = re.sub(r"[^a-z0-9]+", "-", name).strip("-") or f"person-{view.id}"
    return f"{label}-and-{SHARED}" if view.with_shared else label


def spending_by_person(conn: sqlite3.Connection, filters: FilterParams) -> list[dict[str, Any]]:
    """Everyone's expenses by owner, or nothing if there is only one person. They add up to the total."""
    people = list_people(conn)
    if len(people) == 1:
        return []
    known = accounts_by_id(conn)
    spent: dict[int | None, float] = defaultdict(float)
    for account_id, expenses in conn.execute(*queries.expenses_by_account(None, filters)):
        spent[known[account_id].owner_id] += expenses
    owners: list[int | None] = list(people)
    if any(account.owner_id is None for account in known.values()):
        owners.append(None)
    return [{"ownerId": owner, "expenses": spent[owner]} for owner in owners]
