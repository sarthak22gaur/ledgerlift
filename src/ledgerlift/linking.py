"""Save, move and remove statements whose rows can share transactions.

Every file keeps all its rows in raw_transactions, and each row names its transaction. When
exports overlap, rows of several files name the same one. The file with the latest end date
owns it: transactions.source_file_hash and statement_id point there, and its date,
description and amount are the ones shown. Transaction IDs never change hands or values,
so the overrides for them keep working.

Everything here runs inside a transaction opened by the caller.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from ledgerlift.accounts import Account, find_account, savings_part, statement_type_of
from ledgerlift.models import CanonicalTransaction, ParsedStatement
from ledgerlift.normalize import is_savings, normalize_rows
from ledgerlift.overlaps import Purchase, Question, identifying, match
from ledgerlift.parsers import STATEMENT_TYPES
from ledgerlift.parsers.base import ParseError
from ledgerlift.services.reconciliation import load_statement
from ledgerlift.store import mark_transfers_pending
from ledgerlift.utils.money import parse_amount

FIRST, SECOND = "first", "second"

_OVERRIDE_TABLES = ("merchant_overrides", "category_overrides")

# Set by enrichment. They stay as they are until the next run replaces them.
_ENRICHED_COLUMNS = {
    "category_normalized", "subcategory_normalized", "merchant_normalized", "merchant_confidence",
    "merchant_rule_id", "category_confidence", "category_rule_id", "is_transfer_candidate",
    "is_internal_payment_candidate", "transfer_pair_id", "transfer_match_confidence", "enriched_at",
}


class NeedsAnswers(Exception):
    """Some rows might already be in the ledger, and only the user can tell."""

    def __init__(self, questions: list[Question]) -> None:
        count = sum(len(question.rows) for question in questions)
        super().__init__(
            f"{count} transaction{'s' if count != 1 else ''} might already be in your ledger. "
            "Open LedgerLift to answer."
        )
        self.questions = questions


@dataclass
class Saved:
    """What saving a file did with its rows."""

    new: int = 0
    already: list[CanonicalTransaction] = field(default_factory=list)  # also in an earlier file
    missing: int = 0  # in the ledger on days this file covers, but not in the file


def is_export(name: str) -> bool:
    """Exports can cover any days, so theirs overlap. Statements cover fixed periods."""
    return name.lower().endswith(".csv")


def _cents(amount: Any) -> int:
    return int((abs(Decimal(str(amount))) * 100).to_integral_value())


def _day(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


# --- Reading what is saved ------------------------------------------------------


def _source_file(conn: sqlite3.Connection, file_hash: str) -> sqlite3.Row:
    return conn.execute("SELECT * FROM source_files WHERE file_hash = ?", (file_hash,)).fetchone()


def saved_statement(conn: sqlite3.Connection, file_hash: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM statements WHERE source_file_hash = ?", (file_hash,)).fetchone()


def normalize_for(conn: sqlite3.Connection, parsed: ParsedStatement, account: Account) -> list[CanonicalTransaction | None]:
    """The rows of a statement as transactions of an account, and of its savings part if there are any."""
    has_savings = account.institution == "sofi" and any(map(is_savings, parsed.raw_transactions))
    savings = savings_part(conn, account) if has_savings else None
    return normalize_rows(parsed, account, savings)


def _saved_rows(conn: sqlite3.Connection, statement: sqlite3.Row) -> list[CanonicalTransaction | None]:
    account = find_account(conn, _source_file(conn, statement["source_file_hash"])["account_id"])
    return normalize_for(conn, load_statement(conn, statement), account)


def _held_by(conn: sqlite3.Connection, file_hash: str) -> set[str]:
    """The transactions a file has a row for."""
    return {
        row[0]
        for row in conn.execute(
            "SELECT r.transaction_id FROM raw_transactions r JOIN statements s ON s.id = r.statement_id "
            "WHERE s.source_file_hash = ?",
            (file_hash,),
        )
    }


def _shared(conn: sqlite3.Connection, file_hash: str) -> set[str]:
    """The transactions of a file that another file has too."""
    return {
        row[0]
        for row in conn.execute(
            """
            SELECT DISTINCT own.transaction_id FROM raw_transactions own
            JOIN statements s ON s.id = own.statement_id
            WHERE s.source_file_hash = :file AND EXISTS (
                SELECT 1 FROM raw_transactions r JOIN statements other ON other.id = r.statement_id
                WHERE r.transaction_id = own.transaction_id AND other.source_file_hash != :file
            )
            """,
            {"file": file_hash},
        )
    }


def _overridden(conn: sqlite3.Connection) -> set[str]:
    return {
        row[0]
        for table in _OVERRIDE_TABLES
        for row in conn.execute(f"SELECT transaction_id FROM {table} WHERE transaction_id IS NOT NULL")
    }


def override_text(conn: sqlite3.Connection, transaction_id: str) -> str:
    """Say what the user chose for a transaction, such as "Costco, Groceries"."""
    values = [
        value
        for table in _OVERRIDE_TABLES
        for row in conn.execute(
            f"SELECT merchant, category, subcategory FROM {table} WHERE transaction_id = ?", (transaction_id,)
        )
        for value in row
        if value
    ]
    return ", ".join(dict.fromkeys(values))


def _purchase(
    row: sqlite3.Row, periods: Iterable[tuple[date, date]], references: Iterable[str] = ()
) -> Purchase:
    return Purchase(
        key=row["transaction_id"],
        day=date.fromisoformat(row["transaction_date"]),
        direction=row["direction"],
        cents=_cents(row["amount"]),
        description=row["description_normalized"],
        reference=row["reference_number"],
        file=row["source_file_hash"],
        periods=tuple(periods),
        references=frozenset(references),
    )


def _purchases(transactions: list[CanonicalTransaction], file_hash: str, period: tuple) -> list[Purchase]:
    """The rows of one file, with their positions as keys."""
    references = identifying(txn.reference_number for txn in transactions)
    return [
        Purchase(
            index, txn.transaction_date, txn.direction.value, _cents(txn.amount), txn.description_normalized,
            txn.reference_number, file_hash, (period,) if None not in period else (), references[index],
        )
        for index, txn in enumerate(transactions)
    ]


def _isnt_another_row(rows: list[Purchase]) -> Callable[[Purchase, Purchase], bool]:
    """Rules out a transaction with the reference of another row of the file."""
    references = frozenset().union(*(row.references for row in rows))
    return lambda row, item: not item.references & (references - row.references)


Exported = dict[str, tuple[Purchase, list[str]]]


def _exported(conn: sqlite3.Connection, account_id: int) -> Exported:
    """The account's transactions that came from exports, each with the files that have it.

    Files and transactions are in the order in which they were imported.
    """
    exports = {
        row["source_file_hash"]: (_day(row["statement_start_date"]), _day(row["statement_end_date"]))
        for row in conn.execute(
            "SELECT s.* FROM statements s JOIN source_files f ON f.file_hash = s.source_file_hash "
            "WHERE f.account_id = ? AND LOWER(f.relative_path) LIKE '%.csv' ORDER BY s.imported_at, s.rowid",
            (account_id,),
        )
    }
    holders: dict[str, list[str]] = defaultdict(list)
    references: dict[str, set[str]] = defaultdict(set)
    for file in exports:
        rows = dict(conn.execute(
            "SELECT r.transaction_id, r.reference_number FROM raw_transactions r "
            "JOIN statements s ON s.id = r.statement_id "
            "WHERE s.source_file_hash = ? ORDER BY r.id", (file,)
        ).fetchall())
        for transaction_id, found in zip(rows, identifying(rows.values())):
            holders[transaction_id].append(file)
            references[transaction_id] |= found
    transactions = {
        row["transaction_id"]: row
        for row in conn.execute("SELECT * FROM transactions WHERE account_id = ?", (account_id,))
    }
    return {
        transaction_id: (
            _purchase(
                transactions[transaction_id], [exports[file] for file in files if None not in exports[file]],
                references[transaction_id],
            ),
            files,
        )
        for transaction_id, files in holders.items()
        if transaction_id in transactions
    }


def _different(conn: sqlite3.Connection) -> set[frozenset[str]]:
    """The pairs that the user said are different purchases."""
    return {frozenset(row) for row in conn.execute("SELECT first_id, second_id FROM different_transactions")}


def _remember_different(conn: sqlite3.Connection, pairs: Iterable[tuple[str, str]]) -> None:
    """Remember the user's answers for as long as both transactions exist."""
    conn.executemany(
        "INSERT OR IGNORE INTO different_transactions (first_id, second_id) VALUES (?, ?)",
        [tuple(sorted(pair)) for pair in pairs if pair[0] != pair[1]],
    )


def _transaction(conn: sqlite3.Connection, transaction_id: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM transactions WHERE transaction_id = ?", (transaction_id,)).fetchone()


# --- Owners ---------------------------------------------------------------------


def _write(conn: sqlite3.Connection, txn: CanonicalTransaction, file_hash: str, statement_id: str) -> None:
    from ledgerlift.pipeline import _txn_to_row  # noqa: PLC0415

    row = _txn_to_row(txn, file_hash, statement_id)
    updates = ", ".join(
        f"{c} = excluded.{c}" for c in row if c != "transaction_id" and c not in _ENRICHED_COLUMNS
    )
    conn.execute(
        f"INSERT INTO transactions ({', '.join(row)}) VALUES ({', '.join('?' for _ in row)}) "
        f"ON CONFLICT(transaction_id) DO UPDATE SET {updates}",
        list(row.values()),
    )


def _settle(
    conn: sqlite3.Connection,
    transaction_ids: Iterable[str],
    changed_file: str | None = None,
    fresh: Mapping[str, CanonicalTransaction] | None = None,
) -> None:
    """Give each transaction to the file that should own it now, and delete those without one.

    `changed_file` is the file whose rows were just added, replaced, moved or taken away.
    `fresh` has the values it was just read with.
    """
    fresh = fresh or {}
    statements: dict[str, tuple[sqlite3.Row, dict[int, CanonicalTransaction | None]]] = {}

    def from_source(statement_id: str, raw_id: int) -> CanonicalTransaction:
        if statement_id not in statements:
            row = conn.execute("SELECT * FROM statements WHERE id = ?", (statement_id,)).fetchone()
            raw_ids = [
                r[0]
                for r in conn.execute(
                    "SELECT id FROM raw_transactions WHERE statement_id = ? ORDER BY id", (statement_id,)
                )
            ]
            statements[statement_id] = row, dict(zip(raw_ids, _saved_rows(conn, row)))
        txn = statements[statement_id][1][raw_id]
        if txn is None:
            raise ParseError("A saved row can no longer be understood")
        return txn

    changed = set()
    for transaction_id in sorted(set(transaction_ids)):
        current = _transaction(conn, transaction_id)
        links = conn.execute(
            "SELECT r.id AS raw_id, s.id, s.source_file_hash FROM raw_transactions r "
            "JOIN statements s ON s.id = r.statement_id WHERE r.transaction_id = ? "
            "ORDER BY COALESCE(s.statement_end_date, '') DESC, s.imported_at DESC, s.rowid DESC",
            (transaction_id,),
        ).fetchall()
        holder = current["source_file_hash"] if current else None
        if not links:
            conn.execute("DELETE FROM transactions WHERE transaction_id = ?", (transaction_id,))
            continue
        owner = links[0]
        file_hash = owner["source_file_hash"]
        if file_hash == changed_file and transaction_id in fresh:
            txn = fresh[transaction_id]
        elif holder == file_hash and changed_file != file_hash:
            continue
        else:
            txn = from_source(owner["id"], owner["raw_id"])
        _write(conn, txn.model_copy(update={"transaction_id": transaction_id}), file_hash, owner["id"])
        changed.add(file_hash)
    conn.executemany(
        "UPDATE source_files SET enrich_status = 'pending' WHERE file_hash = ?", [(file,) for file in changed]
    )
    mark_transfers_pending(conn)


def _unused_id(conn: sqlite3.Connection, wanted: str, taken: set[str], own: set[str] = frozenset()) -> str:
    """A generated ID can be in use, when its transaction passed to another file."""
    transaction_id, attempt = wanted, 0
    while transaction_id in taken or (
        transaction_id not in own and _transaction(conn, transaction_id) is not None
    ):
        attempt += 1
        transaction_id = hashlib.sha256(f"{wanted}|{attempt}".encode()).hexdigest()[:16]
    return transaction_id


# --- Saving a file --------------------------------------------------------------


def _look(account_id: int, day: str, direction: str, amount: Any, description: str) -> tuple:
    return account_id, day, direction, _cents(amount), " ".join(description.casefold().split())


def _look_of(txn: CanonicalTransaction) -> tuple:
    return _look(
        txn.account_id, txn.transaction_date.isoformat(), txn.direction.value, txn.amount,
        txn.description_normalized,
    )


def _earlier_rows(conn: sqlite3.Connection, file_hash: str) -> list[tuple[tuple, str]]:
    """How the file's rows looked when it was last read, with their transactions."""
    statement = saved_statement(conn, file_hash)
    if statement is None:
        return []
    rows: list[tuple[tuple, str]] = []
    links = conn.execute(
        "SELECT t.* FROM raw_transactions r JOIN transactions t ON t.transaction_id = r.transaction_id "
        "WHERE r.statement_id = ? ORDER BY r.id",
        (statement["id"],),
    ).fetchall()
    for link, txn in zip(links, _saved_rows(conn, statement), strict=True):
        # The row says more than its transaction, which can have another file's text.
        if txn is not None:
            rows.append((_look_of(txn), link["transaction_id"]))
        elif link["source_file_hash"] == file_hash:
            rows.append((_look_of_saved(link), link["transaction_id"]))
    return rows


def _look_of_saved(row: sqlite3.Row) -> tuple:
    return _look(
        row["account_id"], row["transaction_date"], row["direction"], row["amount"],
        row["description_normalized"],
    )


def save_statement(
    conn: sqlite3.Connection,
    file_hash: str,
    parsed: ParsedStatement,
    account: Account,
    now_iso: str,
    answers: Mapping[str, str] | None = None,
) -> Saved:
    """Save a file that was read completely as one of an account, replacing what it held before.

    Raises NeedsAnswers or ParseError when nothing can be saved yet.
    """
    meta = parsed.metadata
    transactions = normalize_for(conn, parsed, account)
    if None in transactions:
        raise ParseError("Some transactions in this file couldn't be understood.")
    name = _source_file(conn, file_hash)["relative_path"]
    held, shared = _held_by(conn, file_hash), _shared(conn, file_hash)

    # Rows that didn't change keep their transactions, so nothing about them is asked again.
    earlier, current = defaultdict(list), defaultdict(list)
    for look, transaction_id in _earlier_rows(conn, file_hash):
        earlier[look].append(transaction_id)
    for index, txn in enumerate(transactions):
        current[_look_of(txn)].append(index)
    ids: dict[int, str] = {}
    for look, indexes in current.items():
        if len(earlier[look]) == len(indexes):
            ids.update(zip(indexes, earlier[look]))

    result = Saved(already=[transactions[i] for i, transaction_id in ids.items() if transaction_id in shared])
    if is_export(name):
        period = (meta.statement_start_date, meta.statement_end_date)
        rows = _purchases(transactions, file_hash, period)
        kept = set(ids.values())
        known = [
            purchase
            for transaction_id, (purchase, files) in _exported(conn, account.id).items()
            if files != [file_hash] and transaction_id not in kept
        ]
        matches = match([row for row in rows if row.key not in ids], known, answers, _isnt_another_row(rows))
        if matches.questions:
            raise NeedsAnswers(matches.questions)
        ids.update(matches.pairs)
        result.already += [transactions[index] for index in matches.pairs]
        used = set(matches.pairs.values())
        if None not in period:
            result.missing = sum(
                1 for item in known if item.key not in used and period[0] <= item.day <= period[1]
            )

    if (held - shared - set(ids.values())) & _overridden(conn):
        raise ParseError(
            "Cannot safely preserve a transaction-specific override; "
            "review the changed statement before retrying"
        )
    taken = set(ids.values())
    if len(taken) != len(ids):
        raise ParseError("Replacement would produce duplicate transaction identities")
    for index, txn in enumerate(transactions):
        if index not in ids:
            ids[index] = _unused_id(conn, txn.transaction_id, taken, own=held - shared)
            taken.add(ids[index])
    result.new = len(transactions) - len(result.already)

    statement = saved_statement(conn, file_hash)
    statement_id = statement["id"] if statement else hashlib.sha256(
        f"{file_hash}:{account.institution}:{account.short_name}".encode()
    ).hexdigest()[:16]
    kind = statement_type_of(account)
    numbers = STATEMENT_TYPES[kind].numbers(name.split("/")[-1], meta.account_number_last4) if kind else ()
    _save_source_rows(conn, file_hash, statement_id, parsed, ids, numbers)
    _settle(conn, held | taken, file_hash, {ids[index]: txn for index, txn in enumerate(transactions)})
    if is_export(name):
        _remember_different(conn, [(ids[index], known_id) for index, known_id in matches.different])
    conn.execute("DELETE FROM removed_files WHERE file_hash = ?", (file_hash,))
    conn.execute(
        "UPDATE source_files SET account_id = ?, parse_status = 'parsed', parsed_at = ?, "
        "parse_error = NULL, enrich_status = 'pending' WHERE file_hash = ?",
        (account.id, now_iso, file_hash),
    )
    return result


def _save_source_rows(
    conn: sqlite3.Connection, file_hash: str, statement_id: str, parsed: ParsedStatement, ids: dict[int, str],
    numbers: Iterable[str],
) -> None:
    meta = parsed.metadata

    def number(value: Decimal | None) -> float | None:
        return float(value) if value is not None else None

    def day(value: date | None) -> str | None:
        return value.isoformat() if value else None

    statement = {
        "id": statement_id,
        "source_file_hash": file_hash,
        "account_type": meta.account_type,
        "statement_start_date": day(meta.statement_start_date),
        "statement_end_date": day(meta.statement_end_date),
        "beginning_balance": number(meta.beginning_balance),
        "ending_balance": number(meta.ending_balance),
        "total_credits": number(meta.total_credits),
        "total_debits": number(meta.total_debits),
        "parser_name": parsed.parser_name,
        "parser_version": parsed.parser_version,
        "account_numbers": ",".join(numbers) or None,
    }
    updates = ", ".join(f"{column} = excluded.{column}" for column in statement if column != "id")
    conn.execute(
        f"INSERT INTO statements ({', '.join(statement)}) VALUES ({', '.join('?' for _ in statement)}) "
        f"ON CONFLICT(id) DO UPDATE SET {updates}",
        list(statement.values()),
    )
    conn.execute("DELETE FROM raw_transactions WHERE statement_id = ?", (statement_id,))
    conn.executemany(
        "INSERT INTO raw_transactions (statement_id, line_number, raw_text, transaction_date, description, "
        "amount, direction, category_raw, reference_number, transaction_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                statement_id, index, row.description, row.date_str, row.description,
                number(parse_amount(row.amount_str)) if row.amount_str else None,
                row.direction.value if row.direction else None, row.section, row.reference_number,
                ids[index],
            )
            for index, row in enumerate(parsed.raw_transactions)
        ],
    )


# --- Merging two transactions ---------------------------------------------------


def _merge(conn: sqlite3.Connection, keep: str, drop: str) -> None:
    """`keep` takes over what the user said about `drop`: what it differs from, and its transfers."""
    inherited = {
        (keep, other)
        for row in conn.execute(
            "SELECT first_id, second_id FROM different_transactions WHERE ? IN (first_id, second_id)", (drop,)
        )
        for other in set(row) - {keep, drop}
    }
    _remember_different(conn, inherited)
    conn.executemany(
        "INSERT OR IGNORE INTO transfer_answers (first_id, second_id, is_transfer) VALUES (?, ?, ?)",
        [
            (*sorted((keep, other)), is_transfer)
            for first, second, is_transfer in conn.execute(
                "SELECT first_id, second_id, is_transfer FROM transfer_answers WHERE ? IN (first_id, second_id)", (drop,)
            ).fetchall()
            for other in {first, second} - {keep, drop}
        ],
    )
    conn.execute("UPDATE raw_transactions SET transaction_id = ? WHERE transaction_id = ?", (keep, drop))
    conn.execute("DELETE FROM transactions WHERE transaction_id = ?", (drop,))


def _choose(
    first: Purchase, second: Purchase, preferred: Purchase, overridden: set[str],
    answers: Mapping[str, str], questions: list[Question],
) -> tuple[str, str] | None:
    """Decide which of two merged transactions to keep, so that no override loses its target.

    Returns (keep, drop), or None after adding a question because both have an override.
    """
    with_override = [item for item in (first, second) if item.key in overridden]
    if len(with_override) == 2:
        question_id = hashlib.sha256(f"override|{first.key}|{second.key}".encode()).hexdigest()[:16]
        answer = answers.get(question_id)
        if answer not in (FIRST, SECOND):
            questions.append(Question(question_id, (second,), (first,), about_override=True))
            return None
        preferred = first if answer == FIRST else second
    elif with_override:
        preferred = with_override[0]
    other = second if preferred is first else first
    return preferred.key, other.key


# --- Changing a file's account --------------------------------------------------


def move_statement(
    conn: sqlite3.Connection, file_hash: str, target: Account, answers: Mapping[str, str] | None = None
) -> None:
    """Put a file's transactions into another account.

    Those that only this file has keep their IDs, unless the new account has the same purchase
    already. Its ID then stays, so that moving a file away and back changes nothing. Those another
    file has too stay behind, and this file's rows are compared with the new account instead.
    Raises NeedsAnswers.
    """
    answers = answers or {}
    file = _source_file(conn, file_hash)
    statement = saved_statement(conn, file_hash)
    old = find_account(conn, file["account_id"])
    held, shared = _held_by(conn, file_hash), _shared(conn, file_hash)
    conn.execute(
        "UPDATE source_files SET account_id = ?, enrich_status = 'pending' WHERE file_hash = ?",
        (target.id, file_hash),
    )
    if statement is None:
        return

    links = conn.execute(
        "SELECT id, transaction_id FROM raw_transactions WHERE statement_id = ? ORDER BY id", (statement["id"],)
    ).fetchall()
    rows = _saved_rows(conn, statement)  # in the new account
    affected = set(shared)
    if is_export(file["relative_path"]):
        if None in rows:
            raise ParseError("Read this file again first, then change its account.")
        period = (_day(statement["statement_start_date"]), _day(statement["statement_end_date"]))
        purchases = _purchases(rows, file_hash, period)
        isnt_another_row = _isnt_another_row(purchases)
        known = {
            transaction_id: purchase
            for transaction_id, (purchase, _) in _exported(conn, target.id).items()
            if transaction_id not in held
        }
        ids, different = [link["transaction_id"] for link in links], _different(conn)
        matches = match(
            purchases, list(known.values()), answers,
            lambda row, item: (
                isnt_another_row(row, item) and frozenset((ids[row.key], item.key)) not in different
            ),
        )
        questions = list(matches.questions)
        overridden, taken, merges = _overridden(conn), set(held), []
        for index, (link, txn) in enumerate(zip(links, rows)):
            own, twin = link["transaction_id"], matches.pairs.get(index)
            if own in shared:
                replacement = twin or _unused_id(conn, txn.transaction_id, taken)
                taken.add(replacement)
                affected.add(replacement)
                ids[index] = replacement
                conn.execute(
                    "UPDATE raw_transactions SET transaction_id = ? WHERE id = ?", (replacement, link["id"])
                )
            elif twin:
                mine = _purchase(_transaction(conn, own), purchases[index].periods)
                choice = _choose(known[twin], mine, known[twin], overridden, answers, questions)
                if choice:
                    merges.append(choice)
                    ids[index] = choice[0]
        if questions:
            raise NeedsAnswers(questions)
        for keep, drop in merges:
            _merge(conn, keep, drop)
            affected.add(keep)

    # The savings part of a SoFi statement has an account of its own.
    new_accounts = {old.id: target.id}
    if any(row is not None and row.account_id != target.id for row in rows):
        new_accounts[savings_part(conn, old).id] = savings_part(conn, target).id
    for before, after in new_accounts.items():
        conn.execute(
            "UPDATE transactions SET account_id = ? WHERE account_id = ? "
            "AND transaction_id IN (SELECT value FROM json_each(?))",
            (after, before, json.dumps(sorted(held - shared))),
        )
    _settle(conn, affected, file_hash)
    if is_export(file["relative_path"]):
        _remember_different(conn, [(ids[index], known_id) for index, known_id in matches.different])


# --- Removing a file ------------------------------------------------------------


@dataclass(frozen=True)
class Removal:
    deleted: int
    kept: int
    overrides: int  # exact overrides for the deleted transactions


def removal_effect(conn: sqlite3.Connection, file_hash: str) -> Removal:
    """Say what removing a file would do."""
    held, shared = _held_by(conn, file_hash), _shared(conn, file_hash)
    deleted = held - shared
    overrides = sum(
        row[0] in deleted
        for table in _OVERRIDE_TABLES
        for row in conn.execute(f"SELECT transaction_id FROM {table} WHERE transaction_id IS NOT NULL")
    )
    return Removal(len(deleted), len(shared), overrides)


def remove_statement(conn: sqlite3.Connection, file_hash: str) -> None:
    """Forget a file. Transactions another file has too pass to that one.

    Overrides stay. If the same file is added again, they apply again.
    """
    held = _held_by(conn, file_hash)
    conn.execute(
        "DELETE FROM raw_transactions WHERE statement_id IN "
        "(SELECT id FROM statements WHERE source_file_hash = ?)",
        (file_hash,),
    )
    _settle(conn, held, file_hash)
    conn.execute("DELETE FROM source_files WHERE file_hash = ?", (file_hash,))
    conn.execute("INSERT OR REPLACE INTO removed_files (file_hash) VALUES (?)", (file_hash,))
