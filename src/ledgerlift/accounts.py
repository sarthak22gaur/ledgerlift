"""The accounts in a ledger, whose they are, their numbers and names.

An account is known by its ID. It also has a short name, unique within its bank, for folders,
rule files and commands. That never changes, because transaction IDs are made from it. People
see the display name.
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from ledgerlift.normalize import savings_short_name
from ledgerlift.parsers import STATEMENT_TYPES, default_statement_type


class AccountError(ValueError):
    """Something names an account or a person that can't be used. The message is for the user."""


# What to call an account without a name of its own.
_BANKS = {
    "chase": "Chase",
    "amex": "American Express",
    "capitalone": "Capital One",
    "sofi": "SoFi",
    "wealthfront": "Wealthfront",
    "deserve": "Deserve",
}
_KINDS = {
    "checking": "Checking",
    "credit": "Credit Card",
    "bank": "Bank Account",
    "cash": "Cash Account",
    "cash_greendot": "Cash (Green Dot)",
    "savings": "Savings",
}


@dataclass(frozen=True)
class Owner:
    """Whose an account is. Where nobody said so yet, there is no Owner at all."""

    id: int | None  # None: shared by the household


@dataclass(frozen=True)
class Account:
    id: int
    owner_id: int | None  # None: shared by the household
    institution: str
    short_name: str
    statement_type: str | None = None
    display_name: str | None = None
    opened_date: str | None = None
    closed_date: str | None = None
    savings_of: int | None = None  # the account whose statements include this one
    numbers: tuple[str, ...] = ()  # the last four characters of each

    @property
    def slug(self) -> str:
        """Its name in folders, rule files and commands, such as chase/checking."""
        return f"{self.institution}/{self.short_name}"

    @property
    def label(self) -> str:
        """What people see."""
        if self.display_name:
            return self.display_name
        bank, kind = (
            names.get(name, name[:1].upper() + name[1:])
            for names, name in ((_BANKS, self.institution), (_KINDS, self.short_name))
        )
        return f"{bank} {kind}"

    def describe(self) -> dict[str, Any]:
        """The one form in which the API names an account."""
        return {"id": self.id, "name": self.label, "institution": self.institution, "ownerId": self.owner_id}


def list_accounts(conn: sqlite3.Connection) -> list[Account]:
    numbers: dict[int, list[str]] = defaultdict(list)
    for account_id, last4 in conn.execute(
        "SELECT account_id, last4 FROM account_numbers WHERE last4 IS NOT NULL ORDER BY rowid"
    ):
        numbers[account_id].append(last4)
    return [
        Account(*row, numbers=tuple(numbers[row[0]]))
        for row in conn.execute(
            "SELECT id, owner_id, institution, short_name, statement_type, display_name, opened_date, "
            "closed_date, savings_of FROM accounts ORDER BY institution, short_name"
        )
    ]


def accounts_by_id(conn: sqlite3.Connection) -> dict[int, Account]:
    return {account.id: account for account in list_accounts(conn)}


def find_account(conn: sqlite3.Connection, account_id: int) -> Account | None:
    return accounts_by_id(conn).get(account_id)


def find_by_name(conn: sqlite3.Connection, institution: str, short_name: str) -> Account | None:
    return next(
        (a for a in list_accounts(conn) if (a.institution, a.short_name) == (institution, short_name)), None
    )


def split_slug(text: str) -> tuple[str, str]:
    """Take a name such as chase/checking apart."""
    institution, slash, short_name = text.partition("/")
    if not (institution and slash and short_name) or "/" in short_name:
        raise AccountError(f"“{text}” isn't an account. Write the bank and the account, such as chase/checking.")
    return institution, short_name


def find_by_slug(conn: sqlite3.Connection, slug: str) -> Account:
    account = find_by_name(conn, *split_slug(slug))
    if account is None:
        raise AccountError(f"There is no account {slug} in this ledger.")
    return account


def statement_type_of(account: Account) -> str | None:
    if account.statement_type in STATEMENT_TYPES:
        return account.statement_type
    return default_statement_type(account.institution, account.short_name)


def list_people(conn: sqlite3.Connection) -> dict[int, str]:
    """The names of the people by ID, in the order in which they were added."""
    return dict(conn.execute("SELECT id, name FROM people ORDER BY id").fetchall())


def first_person(conn: sqlite3.Connection) -> int:
    """There is always at least one."""
    return conn.execute("SELECT MIN(id) FROM people").fetchone()[0]


def only_person(conn: sqlite3.Connection) -> int | None:
    """The person whose accounts all are, or None if there are several people."""
    people = list_people(conn)
    return next(iter(people)) if len(people) == 1 else None


def owner_name(people: dict[int, str], owner_id: int | None) -> str:
    return "Shared" if owner_id is None else people[owner_id]


# The functions below leave the commit to their caller.


def _add_account(
    conn: sqlite3.Connection,
    owner_id: int | None,
    institution: str,
    short_name: str,
    statement_type: str | None = None,
    display_name: str | None = None,
    savings_of: int | None = None,
) -> Account:
    account_id = conn.execute(
        "INSERT INTO accounts (owner_id, institution, short_name, statement_type, display_name, savings_of) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (
            owner_id, institution, short_name,
            statement_type or default_statement_type(institution, short_name), display_name, savings_of,
        ),
    ).lastrowid
    return find_account(conn, account_id)


def account_of_folder(conn: sqlite3.Connection, institution: str, short_name: str) -> Account | None:
    """The account whose statements are in raw/<institution>/<short name>.

    Without one, it is added. With several people that isn't possible, because a folder doesn't
    say whose it is.
    """
    found = find_by_name(conn, institution, short_name)
    if found is None and (person := only_person(conn)) is not None:
        return _add_account(conn, person, institution, short_name)
    return found


def kind_of_name(institution: str, short_name: str) -> str | None:
    """The type of statement that a short name such as credit, credit-1234 or credit-2 stands for."""
    return next(
        (
            kind.id for kind in STATEMENT_TYPES.values()
            if kind.institution == institution and re.fullmatch(rf"{kind.short_name}(-.+)?", short_name)
        ),
        None,
    )


def add_named_account(
    conn: sqlite3.Connection, owner_id: int | None, slug: str, statement_type: str | None = None,
    display_name: str | None = None,
) -> Account:
    """Add an account whose short name was chosen by the user, such as the name of its folder."""
    institution, short_name = split_slug(slug)
    if not re.fullmatch(r"\w[\w-]*", short_name):
        raise AccountError(f"“{short_name}” can't be the name of a folder. Use letters, digits, - and _.")
    if find_by_name(conn, institution, short_name):
        raise AccountError(f"There is an account {slug} already.")
    kind = statement_type or kind_of_name(institution, short_name)
    if kind is None or STATEMENT_TYPES[kind].institution != institution:
        raise AccountError(f"LedgerLift can't tell what kind of statements {slug} has. Say so with --kind.")
    return _add_account(conn, owner_id, institution, short_name, kind, display_name)


def set_owner(conn: sqlite3.Connection, account_id: int, owner_id: int | None) -> None:
    """Give an account to somebody else. Accounts in the same statements go together."""
    conn.execute(
        "UPDATE accounts SET owner_id = ? WHERE ? IN (id, savings_of) "
        "OR id = (SELECT savings_of FROM accounts WHERE id = ?)",
        (owner_id, account_id, account_id),
    )


def savings_part(conn: sqlite3.Connection, account: Account) -> Account:
    """The savings account that the statements of a bank account include. It is added when first needed."""
    found = next((a for a in list_accounts(conn) if a.savings_of == account.id), None)
    if found is not None:
        return found
    short_name = savings_short_name(account.short_name)
    if unlinked := find_by_name(conn, account.institution, short_name):  # from a folder or an accounts.yaml
        conn.execute(
            "UPDATE accounts SET savings_of = ?, owner_id = ? WHERE id = ?",
            (account.id, account.owner_id, unlinked.id),
        )
        return find_account(conn, unlinked.id)
    return _add_account(
        conn, account.owner_id, account.institution, short_name,
        display_name=f"{account.display_name} (savings)" if account.display_name else None,
        savings_of=account.id,
    )


def _add_numbers(conn: sqlite3.Connection, account_id: int, numbers: Iterable[str]) -> None:
    conn.executemany(
        "INSERT OR IGNORE INTO account_numbers (account_id, last4) VALUES (?, ?)",
        [(account_id, number) for number in numbers],
    )


def learn_numbers(
    conn: sqlite3.Connection, account_id: int, numbers: Iterable[str], chosen: bool = False
) -> list[str]:
    """Note the numbers a file has, except those that belong to another account of its kind.

    If the user chose the account, someone else's card can have the same digits. Both accounts
    then have them, and the next file is asked about. Returns the ones that are new.
    """
    known = accounts_by_id(conn)
    account = known.pop(account_id)
    others = {
        number for other in known.values() if other.statement_type == account.statement_type
        and not (chosen and other.owner_id != account.owner_id)
        for number in other.numbers
    }
    new = [number for number in numbers if number not in others and number not in account.numbers]
    _add_numbers(conn, account_id, new)
    return new


def move_numbers(conn: sqlite3.Connection, old_id: int, new_id: int, numbers: Iterable[str]) -> None:
    """Let the next files with these numbers go to another account.

    Cards of two people can end in the same digits. If the old account still has a statement with
    them, and the new one belongs to someone else, both keep them, so that the next file is asked about.
    """
    numbers = list(numbers)
    known = accounts_by_id(conn)
    for number in numbers:
        if known[old_id].owner_id != known[new_id].owner_id and conn.execute(
            "SELECT 1 FROM statements s JOIN source_files f ON f.file_hash = s.source_file_hash "
            "WHERE f.account_id = ? AND instr(',' || s.account_numbers || ',', ',' || ? || ',')",
            (old_id, number),
        ).fetchone():
            continue
        conn.execute(
            "UPDATE OR IGNORE account_numbers SET account_id = ? WHERE last4 = ? AND account_id = ?",
            (new_id, number, old_id),
        )
        conn.execute("DELETE FROM account_numbers WHERE last4 = ? AND account_id = ?", (number, old_id))
    _add_numbers(conn, new_id, numbers)


def save_details(
    conn: sqlite3.Connection,
    account_id: int,
    display_name: str | None,
    opened_date: str | None,
    closed_date: str | None,
    numbers: tuple[str, ...],
) -> None:
    """Replace what the user can say about an account. Its numbers keep dates of their own."""
    conn.execute(
        "UPDATE accounts SET display_name = ?, opened_date = ?, closed_date = ? WHERE id = ?",
        (display_name, opened_date, closed_date, account_id),
    )
    conn.execute(
        "DELETE FROM account_numbers WHERE account_id = ? "
        "AND (last4 IS NULL OR last4 NOT IN (SELECT value FROM json_each(?)))",
        (account_id, json.dumps(numbers)),
    )
    _add_numbers(conn, account_id, numbers)
    if len(numbers) == 1:  # then its dates are the account's
        conn.execute(
            "UPDATE account_numbers SET opened_date = ?, closed_date = ? WHERE account_id = ?",
            (opened_date, closed_date, account_id),
        )


def suggest_display_name(statement_type: str, numbers: Iterable[str] = ()) -> str:
    label = STATEMENT_TYPES[statement_type].label
    return " ".join([label, *(f"••{number}" for number in numbers)])


def new_short_name(conn: sqlite3.Connection, statement_type: str, numbers: tuple[str, ...] = ()) -> str:
    """Pick an unused short name, such as credit, credit-1234 or credit-2."""
    kind = STATEMENT_TYPES[statement_type]
    taken = {
        row[0]
        for row in conn.execute("SELECT short_name FROM accounts WHERE institution = ?", (kind.institution,))
    }
    base = kind.short_name
    candidates = [base, *(f"{base}-{number}" for number in numbers if re.fullmatch(r"\w{4}", number, re.ASCII))]
    candidates += [f"{base}-{n}" for n in range(2, len(taken) + 3)]
    return next(name for name in candidates if name not in taken)


def create_account(
    conn: sqlite3.Connection,
    owner_id: int | None,
    statement_type: str,
    display_name: str | None,
    numbers: tuple[str, ...] = (),
    folder: str | None = None,
) -> Account:
    """Add an account of a person, or of the whole household with None.

    `folder` is where its first file is below raw/, such as chase/credit-2. The account gets that
    name if it is free. Otherwise a later account could take it, and with it the folder.
    """
    institution, short_name = STATEMENT_TYPES[statement_type].institution, None
    if folder is not None:
        bank, _, name = folder.partition("/")
        if bank == institution and re.fullmatch(r"\w[\w-]*", name) and not find_by_name(conn, bank, name):
            short_name = name
    account = _add_account(
        conn, owner_id, institution, short_name or new_short_name(conn, statement_type, numbers), statement_type,
        (display_name or "").strip() or suggest_display_name(statement_type, numbers),
    )
    _add_numbers(conn, account.id, numbers)
    return find_account(conn, account.id)


# Accounts that something refers to, and those whose statements include such an account.
_IN_USE = """
    WITH used AS (
        SELECT account_id AS id FROM source_files UNION SELECT account_id FROM transactions
        UNION SELECT when_account_id FROM category_rules WHERE when_account_id IS NOT NULL
    )
    SELECT id FROM used
    UNION SELECT savings_of FROM accounts WHERE savings_of IS NOT NULL AND id IN used
"""


def delete_unused(conn: sqlite3.Connection, account_id: int | None = None) -> None:
    """Delete every account that nothing refers to, or only this one with its savings part."""
    conn.execute(
        f"DELETE FROM accounts WHERE id NOT IN ({_IN_USE}) AND (? IS NULL OR ? IN (id, savings_of))",
        (account_id, account_id),
    )


# --- YAML -----------------------------------------------------------------------

SHARED = "shared"  # in place of an owner's name


def to_yaml(conn: sqlite3.Connection) -> dict[str, list[dict[str, Any]]]:
    """The people and accounts as in accounts.yaml. Names stand in for IDs, so it can rebuild a ledger."""
    def present(values: dict[str, Any]) -> dict[str, Any]:
        return {key: value for key, value in values.items() if value not in (None, [])}

    names: dict[int, list[str]] = defaultdict(list)
    for person_id, name in conn.execute("SELECT person_id, name FROM person_statement_names ORDER BY person_id, name"):
        names[person_id].append(name)
    numbers: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for account_id, *row in conn.execute(
        "SELECT account_id, last4, opened_date, closed_date FROM account_numbers ORDER BY rowid"
    ):
        numbers[account_id].append(present(dict(zip(("last4", "opened_date", "closed_date"), row))))
    people, known = list_people(conn), accounts_by_id(conn)
    return {
        "people": [present({"name": name, "statement_names": names[person_id]}) for person_id, name in people.items()],
        "accounts": [
            present({
                "account": account.slug,
                "owner": SHARED if account.owner_id is None else people[account.owner_id],
                "statement_type": account.statement_type,
                "display_name": account.display_name,
                "opened_date": account.opened_date,
                "closed_date": account.closed_date,
                "savings_of": known[account.savings_of].slug if account.savings_of else None,
                "numbers": numbers[account.id],
            })
            for account in known.values()
        ],
    }


_ENTRY_KEYS = {
    "account", "owner", "statement_type", "display_name", "opened_date", "closed_date", "savings_of", "numbers",
}


def _text(entry: dict[str, Any], key: str) -> str | None:
    return str(entry[key]).strip() or None if entry.get(key) is not None else None


def read_yaml(data: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The people and accounts of accounts.yaml, or an AccountError that says what is wrong with it."""
    lists = [data.get(key) or [] for key in ("people", "accounts")] if isinstance(data, dict) else [None]
    if not all(isinstance(items, list) for items in lists):
        raise AccountError("accounts.yaml needs a list of accounts.")
    people, entries = lists
    if not all(isinstance(item, dict) for item in (*people, *entries)):
        raise AccountError("accounts.yaml has an entry that isn't a person or an account.")
    names = [_text(person, "name") for person in people]
    if None in names or any(name.lower() == SHARED for name in names):
        raise AccountError(f"Everyone in accounts.yaml needs a name, and it can't be “{SHARED}”.")
    for entry in entries:
        slug = _text(entry, "account")
        if slug is None:
            raise AccountError("accounts.yaml has an entry without an account, such as “account: chase/checking”.")
        split_slug(slug)
        if unknown := sorted(map(str, entry.keys() - _ENTRY_KEYS)):
            raise AccountError(f"accounts.yaml says something about {slug} that LedgerLift doesn't know: {unknown[0]}")
    for values, what in ((names, "person"), ([_text(entry, "account") for entry in entries], "account")):
        if repeated := [value for value, uses in Counter(value.lower() for value in values).items() if uses > 1]:
            raise AccountError(f"accounts.yaml has the {what} {repeated[0]} more than once.")
    return people, entries


def _owner(conn: sqlite3.Connection, entry: dict[str, Any]) -> int | None:
    name = _text(entry, "owner")
    people = {known.lower(): person_id for person_id, known in list_people(conn).items()}
    if name is None:
        if len(people) > 1:
            raise AccountError(f"accounts.yaml doesn't say whose account {entry['account']} is.")
        return first_person(conn)
    if name.lower() == SHARED:
        return None
    if name.lower() not in people:
        raise AccountError(f"accounts.yaml gives {entry['account']} to {name}, who isn't one of its people.")
    return people[name.lower()]


def save_people(conn: sqlite3.Connection, people: Iterable[dict[str, Any]]) -> None:
    known = {name.lower(): person_id for person_id, name in list_people(conn).items()}
    for person in people:
        name = _text(person, "name")
        person_id = known.get(name.lower())
        if person_id is None:
            person_id = conn.execute("INSERT INTO people (name) VALUES (?)", (name,)).lastrowid
        conn.execute("DELETE FROM person_statement_names WHERE person_id = ?", (person_id,))
        conn.executemany(
            "INSERT OR IGNORE INTO person_statement_names (person_id, name) VALUES (?, ?)",
            [(person_id, str(text).strip()) for text in person.get("statement_names") or []],
        )


def save_entries(conn: sqlite3.Connection, entries: Iterable[dict[str, Any]]) -> None:
    """Save accounts as read_yaml returned them. Each replaces what was known about that account."""
    entries, saved = list(entries), {}
    for entry in entries:
        institution, short_name = split_slug(_text(entry, "account"))
        owner_id = _owner(conn, entry)
        kind = _text(entry, "statement_type")
        account = find_by_name(conn, institution, short_name) or _add_account(conn, owner_id, institution, short_name)
        saved[account.slug] = account.id
        conn.execute(
            "UPDATE accounts SET owner_id = ?, statement_type = COALESCE(?, statement_type), display_name = ?, "
            "opened_date = ?, closed_date = ? WHERE id = ?",
            (
                owner_id, kind if kind in STATEMENT_TYPES else None, _text(entry, "display_name"),
                _text(entry, "opened_date"), _text(entry, "closed_date"), account.id,
            ),
        )
        conn.execute("DELETE FROM account_numbers WHERE account_id = ?", (account.id,))
        add_entry_numbers(conn, account.id, entry)
    for entry in entries:
        if (parent := _text(entry, "savings_of")) is not None:
            # Both are in the same statements, so they get the same owner below.
            main, part = find_by_slug(conn, parent), saved[_text(entry, "account")]
            conn.execute("UPDATE accounts SET savings_of = NULL WHERE savings_of = ? AND id != ?", (main.id, part))
            conn.execute("UPDATE accounts SET savings_of = ? WHERE id = ?", (main.id, part))
    conn.execute(
        "UPDATE accounts SET owner_id = main.owner_id FROM accounts main WHERE main.id = accounts.savings_of"
    )
    _share_nothing_alone(conn)


def _share_nothing_alone(conn: sqlite3.Connection) -> None:
    """With one person, everything is theirs, even if a file calls it shared."""
    if (person := only_person(conn)) is not None:
        conn.execute("UPDATE accounts SET owner_id = ? WHERE owner_id IS NULL", (person,))


def add_entry_numbers(conn: sqlite3.Connection, account_id: int, entry: dict[str, Any]) -> int:
    """Add the numbers of an accounts.yaml entry that the account doesn't have. Returns how many."""
    return conn.executemany(
        "INSERT OR IGNORE INTO account_numbers (account_id, last4, opened_date, closed_date) VALUES (?, ?, ?, ?)",
        [
            (account_id, *(_text(number, key) for key in ("last4", "opened_date", "closed_date")))
            for number in entry.get("numbers") or []
        ],
    ).rowcount


def forget_other_people(conn: sqlite3.Connection, people: list[dict[str, Any]]) -> None:
    """After replacing all accounts, delete the people who aren't listed and have none."""
    listed = {_text(person, "name").lower() for person in people}
    for person_id, name in list_people(conn).items() if listed else ():
        if name.lower() not in listed:
            conn.execute(
                "DELETE FROM people WHERE id = ? AND NOT EXISTS (SELECT 1 FROM accounts WHERE owner_id = people.id)",
                (person_id,),
            )
    _share_nothing_alone(conn)
