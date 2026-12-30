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

from ledgerlift.accounts import Account, ensure_account, find_account, statement_type_of
from ledgerlift.models import CanonicalTransaction, ParsedStatement
from ledgerlift.normalize import normalize_rows, savings_account_name
from ledgerlift.overlaps import Purchase, Question, identifying, match
from ledgerlift.parsers import STATEMENT_TYPES
from ledgerlift.parsers.base import ParseError
from ledgerlift.services.reconciliation import load_statement
from ledgerlift.store import get_meta, mark_transfers_pending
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
    """The file's statement. If it has several, the one its transactions belong to."""
    return conn.execute(
        "SELECT s.* FROM statements s WHERE s.source_file_hash = ? ORDER BY "
        "EXISTS (SELECT 1 FROM transactions t WHERE t.statement_id = s.id) DESC, s.rowid DESC LIMIT 1",
        (file_hash,),
    ).fetchone()


def _held_by(conn: sqlite3.Connection, file_hash: str) -> set[str]:
    """The transactions a file has a row for, including those not linked to a row."""
    return {
        row[0]
        for row in conn.execute(
            "SELECT transaction_id FROM transactions WHERE source_file_hash = ? UNION "
            "SELECT r.transaction_id FROM raw_transactions r JOIN statements s ON s.id = r.statement_id "
            "WHERE s.source_file_hash = ? AND r.transaction_id IS NOT NULL",
            (file_hash, file_hash),
        )
    }


def _shared(conn: sqlite3.Connection, file_hash: str) -> set[str]:
    """The transactions of a file that another file has too."""
    return {
        row[0]
        for row in conn.execute(
            """
            WITH held AS (
                SELECT DISTINCT r.transaction_id AS id FROM raw_transactions r
                JOIN statements s ON s.id = r.statement_id
                WHERE s.source_file_hash = :file AND r.transaction_id IS NOT NULL
                UNION SELECT transaction_id FROM transactions WHERE source_file_hash = :file
            )
            SELECT held.id FROM held WHERE EXISTS (
                SELECT 1 FROM raw_transactions r JOIN statements s ON s.id = r.statement_id
                WHERE r.transaction_id = held.id AND s.source_file_hash != :file
            ) OR EXISTS (
                SELECT 1 FROM transactions t
                WHERE t.transaction_id = held.id AND t.source_file_hash != :file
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
    row: sqlite3.Row, periods: Iterable[tuple[date, date]], references: Iterable[str] = (), day: date | None = None
) -> Purchase:
    """`day` is for a transaction that was saved with a wrong date."""
    return Purchase(
        key=row["transaction_id"],
        day=day or date.fromisoformat(row["transaction_date"]),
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


def _exported(conn: sqlite3.Connection, institution: str, account_name: str) -> Exported:
    """The account's transactions that came from exports, each with the files that have it.

    Files and transactions are in the order in which they were imported.
    """
    account = (institution, account_name)
    exports = {
        row["source_file_hash"]: (_day(row["statement_start_date"]), _day(row["statement_end_date"]))
        for row in conn.execute(
            "SELECT s.* FROM statements s JOIN source_files f ON f.file_hash = s.source_file_hash "
            "WHERE s.institution = ? AND s.account_name = ? AND LOWER(f.relative_path) LIKE '%.csv' "
            "ORDER BY s.imported_at, s.rowid",
            account,
        )
    }
    holders: dict[str, list[str]] = defaultdict(list)
    references: dict[str, set[str]] = defaultdict(set)
    for file in exports:
        # Transactions without a link to their row come last.
        rows = dict(conn.execute(
            "SELECT r.transaction_id, r.reference_number FROM raw_transactions r "
            "JOIN statements s ON s.id = r.statement_id "
            "WHERE s.source_file_hash = ? AND r.transaction_id IS NOT NULL ORDER BY r.id", (file,)
        ).fetchall())
        for transaction_id, reference in conn.execute(
            "SELECT transaction_id, reference_number FROM transactions WHERE source_file_hash = ? ORDER BY rowid",
            (file,),
        ):
            rows.setdefault(transaction_id, reference)
        for transaction_id, found in zip(rows, identifying(rows.values())):
            holders[transaction_id].append(file)
            references[transaction_id] |= found
    transactions = {
        row["transaction_id"]: row
        for row in conn.execute("SELECT * FROM transactions WHERE institution = ? AND account_name = ?", account)
    }
    days = _corrected_days(conn, institution, account_name)
    return {
        transaction_id: (
            _purchase(
                transactions[transaction_id], [exports[file] for file in files if None not in exports[file]],
                references[transaction_id], days.get((transaction_id, transactions[transaction_id]["source_file_hash"])),
            ),
            files,
        )
        for transaction_id, files in holders.items()
        if transaction_id in transactions
    }


# The parser version of a statement that was saved with wrong dates, until it is read again.
WRONG_DATES = ""


def _corrected_days(conn: sqlite3.Connection, institution: str, account_name: str) -> dict[tuple[str, str], date]:
    """The right dates of the rows in files saved with wrong ones, by transaction and file."""
    days = {}
    for statement in conn.execute(
        "SELECT * FROM statements WHERE institution = ? AND account_name = ? AND parser_version = ?",
        (institution, account_name, WRONG_DATES),
    ).fetchall():
        links = conn.execute(
            "SELECT transaction_id FROM raw_transactions WHERE statement_id = ? ORDER BY id", (statement["id"],)
        ).fetchall()
        for link, txn in zip(links, normalize_rows(load_statement(conn, statement))):
            if link[0] and txn is not None:
                days[link[0], statement["source_file_hash"]] = txn.transaction_date
    return days


def _with_unknown_dates(conn: sqlite3.Connection, institution: str, account_name: str) -> dict[str, str]:
    """The exports saved with wrong dates whose right ones can't be told, with their names."""
    unlinked = _unlinked_exports(conn, institution, account_name)
    wrong = {
        row[0] for row in conn.execute("SELECT source_file_hash FROM statements WHERE parser_version = ?", (WRONG_DATES,))
    } if unlinked else set()
    return {file: name for file, name in unlinked.items() if file in wrong}


def _unlinked_exports(conn: sqlite3.Connection, institution: str, account_name: str) -> dict[str, str]:
    """The exports whose transactions aren't linked to their rows, with their names.

    Nothing says that such a file has a transaction, once another file owns it.
    """
    return {
        row[0]: row[1].split("/")[-1]
        for row in conn.execute(
            """
            SELECT f.file_hash, f.relative_path FROM source_files f JOIN statements s ON s.source_file_hash = f.file_hash
            WHERE s.institution = ? AND s.account_name = ? AND LOWER(f.relative_path) LIKE '%.csv' AND (
                EXISTS (SELECT 1 FROM raw_transactions r WHERE r.statement_id = s.id AND r.transaction_id IS NULL)
                OR EXISTS (SELECT 1 FROM transactions t WHERE t.source_file_hash = f.file_hash AND NOT EXISTS (
                    SELECT 1 FROM raw_transactions r JOIN statements o ON o.id = r.statement_id
                    WHERE r.transaction_id = t.transaction_id AND o.source_file_hash = f.file_hash
                ))
            ) ORDER BY s.statement_start_date, f.relative_path
            """,
            (institution, account_name),
        )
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
            statements[statement_id] = row, dict(zip(raw_ids, normalize_rows(load_statement(conn, row))))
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
        if holder not in (None, changed_file) and holder not in {link["source_file_hash"] for link in links}:
            continue  # its file isn't linked to its rows, but it has this one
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


def _look(account: str, day: str, direction: str, amount: Any, description: str) -> tuple:
    return account, day, direction, _cents(amount), " ".join(description.casefold().split())


def _look_of(txn: CanonicalTransaction) -> tuple:
    return _look(
        txn.account_name, txn.transaction_date.isoformat(), txn.direction.value, txn.amount,
        txn.description_normalized,
    )


def _earlier_rows(conn: sqlite3.Connection, file_hash: str) -> list[tuple[tuple, str]]:
    """How the file's rows looked when it was last read, with their transactions."""
    rows: list[tuple[tuple, str]] = []
    linked = set()
    statement = saved_statement(conn, file_hash)
    if statement is not None:
        links = conn.execute(
            "SELECT r.transaction_id, t.* FROM raw_transactions r "
            "LEFT JOIN transactions t ON t.transaction_id = r.transaction_id "
            "WHERE r.statement_id = ? ORDER BY r.id",
            (statement["id"],),
        ).fetchall()
        for link, txn in zip(links, normalize_rows(load_statement(conn, statement))):
            if link[0] is None or link["source_file_hash"] is None:
                continue
            linked.add(link[0])
            # The row says more than its transaction, which can have a wrong date or another file's text.
            if txn is not None:
                rows.append((_look_of(txn), link[0]))
            elif link["source_file_hash"] == file_hash:
                rows.append((_look_of_saved(link), link[0]))
    rows += [
        (_look_of_saved(row), row["transaction_id"])
        for row in conn.execute(
            "SELECT * FROM transactions WHERE source_file_hash = ? ORDER BY rowid", (file_hash,)
        )
        if row["transaction_id"] not in linked
    ]
    return rows


def _look_of_saved(row: sqlite3.Row) -> tuple:
    return _look(
        row["account_name"], row["transaction_date"], row["direction"], row["amount"],
        row["description_normalized"],
    )


def save_statement(
    conn: sqlite3.Connection,
    file_hash: str,
    parsed: ParsedStatement,
    transactions: list[CanonicalTransaction],
    now_iso: str,
    answers: Mapping[str, str] | None = None,
) -> Saved:
    """Save a file that was read completely, replacing what it held before.

    `transactions` are the normalized rows of `parsed`, one for each. Raises NeedsAnswers or
    ParseError when nothing can be saved yet.
    """
    meta = parsed.metadata
    name = _source_file(conn, file_hash)["relative_path"]
    held, shared = _held_by(conn, file_hash), _shared(conn, file_hash)

    # Rows that didn't change keep their transactions, so nothing about them is asked again.
    earlier, current = defaultdict(list), defaultdict(list)
    earlier_rows = _earlier_rows(conn, file_hash)
    for look, transaction_id in earlier_rows:
        earlier[look].append(transaction_id)
    for index, txn in enumerate(transactions):
        current[_look_of(txn)].append(index)
    ids: dict[int, str] = {}
    for look, indexes in current.items():
        if len(earlier[look]) == len(indexes):
            ids.update(zip(indexes, earlier[look]))
    # Without links, a transaction saved with a wrong year is known by the rest, in the same order.
    kept = set(ids.values())
    earlier, current = defaultdict(list), defaultdict(list)
    for (account_name, day, *rest), transaction_id in earlier_rows:
        if transaction_id not in kept:
            earlier[account_name, day[5:], *rest].append(transaction_id)
    for index, txn in enumerate(transactions):
        if index not in ids:
            account_name, day, *rest = _look_of(txn)
            current[account_name, day[5:], *rest].append(index)
    for look, indexes in current.items():
        if len(earlier[look]) == len(indexes):
            ids.update(zip(indexes, earlier[look]))

    result = Saved(already=[transactions[i] for i, transaction_id in ids.items() if transaction_id in shared])
    if is_export(name):
        period = (meta.statement_start_date, meta.statement_end_date)
        rows = _purchases(transactions, file_hash, period)
        kept = set(ids.values())
        unknown = _with_unknown_dates(conn, meta.institution, meta.account_name)
        unknown.pop(file_hash, None)
        if unknown and saved_statement(conn, file_hash) is None:
            raise ParseError(f"Read {next(iter(unknown.values()))} again first, then add this file.")
        known = [
            purchase
            for transaction_id, (purchase, files) in _exported(conn, meta.institution, meta.account_name).items()
            if files != [file_hash] and transaction_id not in kept and not unknown.keys() & set(files)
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
        f"{file_hash}:{meta.institution}:{meta.account_name}".encode()
    ).hexdigest()[:16]
    kind = statement_type_of(conn, meta.institution, meta.account_name)
    numbers = STATEMENT_TYPES[kind].numbers(name.split("/")[-1], meta.account_number_last4) if kind else ()
    _save_source_rows(conn, file_hash, statement_id, parsed, ids, numbers)
    account = find_account(conn, meta.institution, meta.account_name)
    for account_name in {txn.account_name for txn in transactions} - {meta.account_name}:
        named = f"{account.display_name} (savings)" if account and account.display_name else None
        ensure_account(conn, meta.institution, account_name, display_name=named)
    ensure_account(conn, meta.institution, meta.account_name)
    _settle(conn, held | taken, file_hash, {ids[index]: txn for index, txn in enumerate(transactions)})
    if is_export(name):
        _remember_different(conn, [(ids[index], known_id) for index, known_id in matches.different])
    conn.execute("DELETE FROM removed_files WHERE file_hash = ?", (file_hash,))
    conn.execute("DELETE FROM statements WHERE source_file_hash = ? AND id != ?", (file_hash, statement_id))
    conn.execute(
        "UPDATE source_files SET institution = ?, account_name = ?, parse_status = 'parsed', parsed_at = ?, "
        "parse_error = NULL, enrich_status = 'pending' WHERE file_hash = ?",
        (meta.institution, meta.account_name, now_iso, file_hash),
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
        "institution": meta.institution,
        "account_name": meta.account_name,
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


def _merge(conn: sqlite3.Connection, keep: str, drop: str) -> set[frozenset[str]]:
    """Returns what `keep` now differs from, because `drop` did."""
    inherited = {
        frozenset((keep, other))
        for row in conn.execute(
            "SELECT first_id, second_id FROM different_transactions WHERE ? IN (first_id, second_id)", (drop,)
        )
        for other in set(row) - {keep, drop}
    }
    _remember_different(conn, map(tuple, inherited))
    conn.execute("UPDATE raw_transactions SET transaction_id = ? WHERE transaction_id = ?", (keep, drop))
    conn.execute("DELETE FROM transactions WHERE transaction_id = ?", (drop,))
    return inherited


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

    Those that only this file has keep their IDs. Those another file has too stay behind, and
    this file's rows are compared with the new account instead. Raises NeedsAnswers.
    """
    answers = answers or {}
    file = _source_file(conn, file_hash)
    statement = saved_statement(conn, file_hash)
    old_name = file["account_name"]
    held, shared = _held_by(conn, file_hash), _shared(conn, file_hash)
    if file_hash in _unlinked_exports(conn, file["institution"], old_name):
        raise ParseError("Read this file again first, then change its account.")
    ensure_account(conn, *target.key)
    conn.execute(
        "UPDATE source_files SET account_name = ?, enrich_status = 'pending' WHERE file_hash = ?",
        (target.name, file_hash),
    )
    if statement is None:
        return
    conn.execute("UPDATE statements SET account_name = ? WHERE source_file_hash = ?", (target.name, file_hash))

    links = conn.execute(
        "SELECT id, transaction_id FROM raw_transactions WHERE statement_id = ? ORDER BY id", (statement["id"],)
    ).fetchall()
    moved = conn.execute("SELECT * FROM statements WHERE id = ?", (statement["id"],)).fetchone()
    rows = normalize_rows(load_statement(conn, moved))
    affected = set(shared)
    if is_export(file["relative_path"]):
        if None in rows:
            raise ParseError("Read this file again first, then change its account.")
        period = (_day(statement["statement_start_date"]), _day(statement["statement_end_date"]))
        purchases = _purchases(rows, file_hash, period)
        isnt_another_row = _isnt_another_row(purchases)
        exported, unlinked = _exported(conn, *target.key), _unlinked_exports(conn, *target.key)
        if unknown := _with_unknown_dates(conn, *target.key):
            raise ParseError(f"Read {next(iter(unknown.values()))} again first, then change this statement's account.")
        known = {
            transaction_id: purchase
            for transaction_id, (purchase, _) in exported.items()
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
                choice = _choose(known[twin], mine, mine, overridden, answers, questions)
                if choice:
                    merges.append(choice)
                    ids[index] = choice[0]
                    needed = [unlinked[file] for file in exported[twin][1] if file in unlinked]
                    if choice[1] == twin and needed:
                        raise ParseError(f"Read {needed[0]} again first, then change this statement's account.")
        if questions:
            raise NeedsAnswers(questions)
        for keep, drop in merges:
            _merge(conn, keep, drop)
            affected.add(keep)

    # The savings part of a SoFi statement has an account of its own.
    names = {old_name: target.name, savings_account_name(old_name): savings_account_name(target.name)}
    for before, after in names.items():
        changed = conn.execute(
            "UPDATE transactions SET account_name = ? WHERE institution = ? AND account_name = ? "
            "AND transaction_id IN (SELECT value FROM json_each(?))",
            (after, target.institution, before, json.dumps(sorted(held - shared))),
        ).rowcount
        if changed:
            ensure_account(conn, target.institution, after)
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


# --- Repeats from before files were compared ------------------------------------


@dataclass
class Repeats:
    """Purchases that one account counts twice."""

    institution: str
    account_name: str
    files: int
    merged: list[Purchase]
    questions: list[Question]
    unlinked: dict[str, str]  # files that have to be read again before they can be compared


def merge_repeats(conn: sqlite3.Connection, answers: Mapping[str, str] | None = None) -> list[Repeats]:
    """Compare the exports of the accounts that had several before the upgrade, and merge repeats.

    Files added since then take part, because a repeat can be between one of them and an
    earlier file. What the user said about them is remembered. An account with unanswered
    questions stays as it is, because each answer can change how the rest is merged.
    """
    answers = answers or {}
    unchecked = [tuple(key) for key in json.loads(get_meta(conn, "unchecked_accounts") or "[]")]
    results, left = [], []
    for key in unchecked:
        conn.execute("SAVEPOINT account")
        repeats = _merge_repeats_of(conn, key, answers)
        if repeats.questions:
            conn.execute("ROLLBACK TO account")
        conn.execute("RELEASE account")
        if repeats.questions or repeats.unlinked:
            left.append(key)
        if repeats.merged or repeats.questions or repeats.unlinked:
            results.append(repeats)
    if left:
        conn.execute("UPDATE pipeline_meta SET value = ? WHERE key = 'unchecked_accounts'", (json.dumps(left),))
    else:
        conn.execute("DELETE FROM pipeline_meta WHERE key = 'unchecked_accounts'")
    return results


def _merge_repeats_of(conn: sqlite3.Connection, key: tuple[str, str], answers: Mapping[str, str]) -> Repeats:
    unlinked = _unlinked_exports(conn, *key)
    items, holders = {}, {}
    for transaction_id, (purchase, files) in _exported(conn, *key).items():
        if not unlinked.keys() & set(files):
            items[transaction_id], holders[transaction_id] = purchase, set(files)
    imported = {transaction_id: position for position, transaction_id in enumerate(items)}
    files = [
        row[0] for row in conn.execute(
            "SELECT source_file_hash FROM statements ORDER BY COALESCE(statement_start_date, ''), imported_at, rowid"
        ) if any(row[0] in held_by for held_by in holders.values())
    ]
    repeats = Repeats(*key, len(files), [], [], unlinked)
    overridden, different = _overridden(conn), _different(conn)

    # In each file, the transaction that each reference stands for.
    named = {
        file: {
            reference: item.key for item in items.values() if file in holders[item.key] for reference in item.references
        } for file in files
    }

    def allowed(row: Purchase, item: Purchase) -> bool:
        # One file never has the same purchase twice, neither directly nor by its reference.
        return not holders[row.key] & holders[item.key] and frozenset((row.key, item.key)) not in different and not any(
            named[file].get(reference, one.key) != one.key
            for one, other in ((row, item), (item, row))
            for file in holders[one.key]
            for reference in other.references
        )

    compared: set[str] = set()
    for file in files:
        rows = [item for item in items.values() if file in holders[item.key] and item.key not in compared]
        known = [item for item in items.values() if item.key in compared and file not in holders[item.key]]
        matches = match(rows, known, answers, allowed)
        repeats.questions += matches.questions
        _remember_different(conn, matches.different)
        different |= {frozenset(pair) for pair in matches.different}
        compared |= {row.key for row in rows}
        merged: dict[str, tuple[Purchase, Purchase]] = {}
        for row in rows:
            if row.key not in matches.pairs:
                continue
            twin = items[matches.pairs[row.key]]
            preferred = min(twin, row, key=lambda item: imported[item.key])
            choice = _choose(twin, row, preferred, overridden, answers, repeats.questions)
            if choice is None:
                continue
            keep, drop = choice
            different |= _merge(conn, keep, drop)
            holders[keep] |= holders.pop(drop)
            merged[keep] = items[keep], items.pop(drop)
            compared.discard(drop)
            repeats.merged.append(row)
        # One pass for the whole file, because settling reads its statements completely.
        if merged:
            _settle(conn, merged)
        for keep, (kept, dropped) in merged.items():
            saved = _transaction(conn, keep)
            items[keep] = _purchase(
                saved, {*kept.periods, *dropped.periods}, kept.references | dropped.references,
                {dropped.file: dropped.day, kept.file: kept.day}.get(saved["source_file_hash"]),
            )
            for holder in holders[keep]:
                named[holder] |= dict.fromkeys(items[keep].references, keep)
    return repeats
