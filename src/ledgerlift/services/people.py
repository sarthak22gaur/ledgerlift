"""The people in a household, and whose each account is."""

from __future__ import annotations

import sqlite3
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from ledgerlift import accounts
from ledgerlift.accounts import SHARED, Owner
from ledgerlift.services import NotPossible
from ledgerlift.services.transfers import keeping_named_pairs
from ledgerlift.store import mark_transfers_pending, transaction

GONE = "This person is no longer in your ledger."


def _name(value: str) -> str:
    value = " ".join(value.split())
    if not value:
        raise ValueError("Enter a name")
    if value.lower() == SHARED:
        raise ValueError("“Shared” is for accounts that belong to everyone. Choose another name")
    return value


Name = Annotated[str, Field(max_length=60), AfterValidator(_name)]
StatementName = Annotated[str, Field(max_length=100)]


class NewPerson(BaseModel):
    model_config = ConfigDict(strict=True)

    name: Name
    first_name: Name | None = None  # what to call the person who was alone until now


class PersonChange(BaseModel):
    model_config = ConfigDict(strict=True)

    name: Name | None = None
    statement_names: list[StatementName] | None = None  # how banks write the name


class AccountOwner(BaseModel):
    model_config = ConfigDict(strict=True)

    id: int  # of the account
    owner_id: int | None  # null: shared


class AccountOwners(BaseModel):
    model_config = ConfigDict(strict=True)

    accounts: list[AccountOwner]


def list_people(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Everyone, in the order in which they were added."""
    owned = dict(conn.execute("SELECT owner_id, COUNT(*) FROM accounts GROUP BY owner_id").fetchall())
    names: dict[int, list[str]] = {}
    for person_id, name in conn.execute("SELECT person_id, name FROM person_statement_names ORDER BY rowid"):
        names.setdefault(person_id, []).append(name)
    return [
        {"id": person_id, "name": name, "statement_names": names.get(person_id, []), "accounts": owned.get(person_id, 0)}
        for person_id, name in accounts.list_people(conn).items()
    ]


def find_person(conn: sqlite3.Connection, name: str) -> int:
    """The ID of the person with this name."""
    people = accounts.list_people(conn)
    found = next((person_id for person_id, known in people.items() if known.lower() == name.strip().lower()), None)
    if found is None:
        raise NotPossible(f"There is nobody called {name} in this ledger. It has {', '.join(people.values())}.")
    return found


def check_owner(conn: sqlite3.Connection, owner: Owner) -> Owner:
    if owner.id is not None and owner.id not in accounts.list_people(conn):
        raise NotPossible(GONE)
    return owner


def owner_of_new(conn: sqlite3.Connection, owner: Owner | None) -> int | None:
    """Whose a new account is. Somebody has to say so, unless there is only one person."""
    if (person := accounts.only_person(conn)) is not None:
        return person
    if owner is None:
        raise NotPossible("Choose whose account this is.")
    return check_owner(conn, owner).id


# Everything here can change which transfers belong together, and the copy of the people in
# accounts.yaml. Both follow with the next refresh, which leaves categories alone.


def _check_free(conn: sqlite3.Connection, name: str, person_id: int | None = None) -> None:
    for known_id, known in accounts.list_people(conn).items():
        if known_id != person_id and known.lower() == name.lower():
            raise NotPossible(f"There is already someone called {known}.")


def _rename(conn: sqlite3.Connection, person_id: int, name: str) -> None:
    _check_free(conn, name, person_id)
    if not conn.execute("UPDATE people SET name = ? WHERE id = ?", (name, person_id)).rowcount:
        raise NotPossible(GONE)


def add_person(conn: sqlite3.Connection, entry: NewPerson) -> int:
    """Add someone, without any account. Returns their ID."""
    with transaction(conn):
        if entry.first_name is not None:
            person = accounts.only_person(conn)
            if person is None:
                raise NotPossible("Someone else was added meanwhile. Please look at the list again.")
            _rename(conn, person, entry.first_name)
        _check_free(conn, entry.name)
        person_id = conn.execute("INSERT INTO people (name) VALUES (?)", (entry.name,)).lastrowid
        mark_transfers_pending(conn)
    return person_id


def change_person(conn: sqlite3.Connection, person_id: int, change: PersonChange) -> None:
    with transaction(conn):
        if person_id not in accounts.list_people(conn):
            raise NotPossible(GONE)
        if change.name is not None:
            _rename(conn, person_id, change.name)
        if change.statement_names is not None:
            names = {name.lower(): name for text in change.statement_names if (name := " ".join(text.split()))}
            conn.execute("DELETE FROM person_statement_names WHERE person_id = ?", (person_id,))
            conn.executemany(
                "INSERT INTO person_statement_names (person_id, name) VALUES (?, ?)",
                [(person_id, name) for name in names.values()],
            )
        mark_transfers_pending(conn)


def remove_person(conn: sqlite3.Connection, person_id: int, to: Owner | None = None) -> None:
    """Take someone out. Their accounts go to `to`, or to the last person who is left."""
    with transaction(conn), keeping_named_pairs(conn):
        others = accounts.list_people(conn)
        if others.pop(person_id, None) is None:
            raise NotPossible(GONE)
        if not others:
            raise NotPossible("There has to be at least one person.")
        if len(others) == 1:
            # Nobody is left to share with, so everything is theirs.
            conn.execute("UPDATE accounts SET owner_id = ?", (next(iter(others)),))
        elif conn.execute("SELECT 1 FROM accounts WHERE owner_id = ?", (person_id,)).fetchone():
            if to is None or to.id == person_id:
                raise NotPossible("Choose who gets the accounts first.")
            new_owner = check_owner(conn, to).id
            conn.execute("UPDATE accounts SET owner_id = ? WHERE owner_id = ?", (new_owner, person_id))
        conn.execute("DELETE FROM people WHERE id = ?", (person_id,))
        mark_transfers_pending(conn)


def set_owners(conn: sqlite3.Connection, owners: list[AccountOwner]) -> None:
    """Change whose some accounts are, all or none. Everything in them goes along."""
    with transaction(conn), keeping_named_pairs(conn):
        if accounts.only_person(conn) is not None:
            raise NotPossible("There is only one person. Add someone else first.")
        for entry in owners:
            if accounts.find_account(conn, entry.id) is None:
                raise NotPossible("This account is no longer in your ledger.")
            accounts.set_owner(conn, entry.id, check_owner(conn, Owner(entry.owner_id)).id)
        mark_transfers_pending(conn)
