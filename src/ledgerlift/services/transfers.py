"""Match transfers between accounts as they stand now, and ask about those that aren't certain."""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from typing import Any

from pydantic import BaseModel, ConfigDict

from ledgerlift.accounts import Account, accounts_by_id, only_person
from ledgerlift.enrich.transfers import Household, match_transfer_pairs, mentioned_people
from ledgerlift.exporters import deduplicate_transactions
from ledgerlift.models import CanonicalTransaction
from ledgerlift.pipeline import _row_to_txn, transfer_household
from ledgerlift.services import NotPossible
from ledgerlift.services.queries import NOT_INTERNAL_FLOW, NOT_TRANSFER_PAIR, Scope
from ledgerlift.store import list_transactions, mark_transfers_pending, transaction

MAX_DAYS_APART = 5
MAX_DAYS_BY_HAND = 60  # between two that the user puts together
# How banks write a payment from one person to another.
_BETWEEN_PEOPLE = ("zelle", "venmo", "cash app", "cashapp", "paypal", "transfer")


class TransferAnswer(BaseModel):
    model_config = ConfigDict(strict=True)

    first: str  # transaction IDs
    second: str


class TransferAnswers(BaseModel):
    model_config = ConfigDict(strict=True)

    transfers: list[TransferAnswer]
    is_transfer: bool


def find_transfer_pairs(conn: sqlite3.Connection, scope: Scope) -> dict[str, list[CanonicalTransaction]]:
    """Return the transactions of each pair with both sides in the scope, by pair ID."""
    transactions = deduplicate_transactions([_row_to_txn(row) for row in list_transactions(conn)])
    pairs: dict[str, list[CanonicalTransaction]] = defaultdict(list)
    for txn in match_transfer_pairs(transactions, household=transfer_household(conn)):
        if txn.transfer_pair_id and (scope is None or txn.account_id in scope):
            pairs[txn.transfer_pair_id].append(txn)
    return {pair_id: sides for pair_id, sides in pairs.items() if len(sides) == 2}


def possible_transfers(conn: sqlite3.Connection, scope: Scope) -> list[dict[str, Any]]:
    """Pairs that could be a transfer between people, newest first. Only the user can say.

    The scope decides which ones to return: those with a side in it. It has no influence on which
    transactions are put together, and each is in one question at most, so all can get a yes.
    """
    if only_person(conn) is not None:
        return []
    reads_like_one = " OR ".join(
        f"description_raw || ' ' || COALESCE(merchant_normalized, '') LIKE '%{word}%'" for word in _BETWEEN_PEOPLE
    )
    rows = conn.execute(
        f"""
        WITH open AS MATERIALIZED (
          SELECT transaction_id, account_id, transaction_date, description_normalized, amount,
            CAST(ROUND(ABS(amount) * 100) AS INTEGER) AS cents, ({reads_like_one}) AS between_people
          FROM transactions
          WHERE {NOT_INTERNAL_FLOW} AND amount != 0 AND transaction_id NOT IN (
            SELECT first_id FROM transfer_answers WHERE is_transfer
            UNION ALL SELECT second_id FROM transfer_answers WHERE is_transfer
          )
        )
        SELECT * FROM open
        WHERE cents IN (
          SELECT cents FROM open GROUP BY cents HAVING MIN(amount) < 0 AND MAX(amount) > 0 AND MAX(between_people)
        )
        ORDER BY transaction_id
        """
    ).fetchall()
    known = accounts_by_id(conn)
    denied = {(row[0], row[1]) for row in conn.execute("SELECT first_id, second_id FROM transfer_answers")}
    received: dict[int, list[sqlite3.Row]] = defaultdict(list)
    for row in rows:
        if row["amount"] > 0:
            received[row["cents"]].append(row)

    def days(row: sqlite3.Row) -> int:
        return date.fromisoformat(row["transaction_date"]).toordinal()

    possible = [
        (abs(days(out) - days(into)), out["transaction_id"], into["transaction_id"], out, into)
        for out in rows if out["amount"] < 0
        for into in received[out["cents"]]
        if known[out["account_id"]].owner_id != known[into["account_id"]].owner_id
        and (out["between_people"] or into["between_people"])
        and abs(days(out) - days(into)) <= MAX_DAYS_APART
        and tuple(sorted((out["transaction_id"], into["transaction_id"]))) not in denied
    ]
    questions, used = [], set()
    for _, out_id, into_id, out, into in sorted(possible, key=lambda item: item[:3]):
        if used & {out_id, into_id}:
            continue
        used |= {out_id, into_id}
        if scope is None or out["account_id"] in scope or into["account_id"] in scope:
            questions.append({"amount": into["amount"], "from": _side(out, known), "to": _side(into, known)})
    return sorted(questions, key=lambda question: question["from"]["date"], reverse=True)


def _side(row: sqlite3.Row, known: dict) -> dict[str, Any]:
    return {
        "transaction_id": row["transaction_id"],
        "account": known[row["account_id"]].describe(),
        "date": row["transaction_date"],
        "description": row["description_normalized"],
    }


def other_side_choices(conn: sqlite3.Connection, transaction_id: str) -> list[dict[str, Any]]:
    """What the user can choose as the other side of a transaction, by account and nearest first.

    An account without any says why: "statement" if none covers that day, "taken" if what would
    fit belongs to another transfer.
    """
    row = conn.execute(
        f"SELECT account_id, amount, transaction_date FROM transactions WHERE transaction_id = ? AND {NOT_TRANSFER_PAIR}",
        (transaction_id,),
    ).fetchone()
    if row is None:
        raise NotPossible("This transaction changed meanwhile. Please look at the list again.")
    known = accounts_by_id(conn)
    confirmed = {key for pair in conn.execute(
        "SELECT first_id, second_id FROM transfer_answers WHERE is_transfer"
    ) for key in pair}
    free: dict[int, list[dict[str, Any]]] = defaultdict(list)
    taken = set()
    for other in conn.execute(
        """
        SELECT transaction_id, account_id, transaction_date, description_normalized, amount, transfer_pair_id
        FROM transactions
        WHERE account_id != :account AND amount * :amount < 0 AND ABS(ROUND(amount + :amount, 2)) <= 0.01
          AND ABS(julianday(transaction_date) - julianday(:day)) <= :days
        ORDER BY ABS(julianday(transaction_date) - julianday(:day)), transaction_date, transaction_id
        """,
        {"account": row["account_id"], "amount": row["amount"], "day": row["transaction_date"], "days": MAX_DAYS_BY_HAND},
    ):
        if other["transfer_pair_id"] or other["transaction_id"] in confirmed:
            taken.add(other["account_id"])
        else:
            free[other["account_id"]].append(_side(other, known))
    covered = {account_id for (account_id,) in conn.execute(
        """
        SELECT f.account_id FROM statements s JOIN source_files f ON f.file_hash = s.source_file_hash
        WHERE COALESCE(s.statement_start_date, '') <= ? AND s.statement_end_date >= ?
        """,
        (row["transaction_date"], row["transaction_date"]),
    )}

    def reason(account: Account) -> str | None:
        if free[account.id]:
            return None
        if account.id in taken:
            return "taken"
        return None if (account.savings_of or account.id) in covered else "statement"

    return [
        {"account": account.describe(), "payments": free[account.id], "reason": reason(account)}
        for account in known.values() if account.id != row["account_id"]
    ]


def save_answers(conn: sqlite3.Connection, answers: TransferAnswers) -> None:
    """Remember whether these are transfers, all or none. The next refresh matches by it.

    A no also undoes a pair, whoever made it, and a later yes replaces it.
    """
    with transaction(conn):
        used: set[str] = set()
        for answer in answers.transfers:
            pair = sorted((answer.first, answer.second))
            rows = conn.execute(
                "SELECT account_id, amount, transaction_date, transfer_pair_id FROM transactions "
                "WHERE transaction_id IN (SELECT value FROM json_each(?))",
                (json.dumps(pair),),
            ).fetchall()
            taken = answers.is_transfer and (used & set(pair) or conn.execute(
                "SELECT 1 FROM transfer_answers WHERE is_transfer "
                "AND (first_id IN (?, ?) OR second_id IN (?, ?)) AND NOT (first_id = ? AND second_id = ?)",
                (*pair, *pair, *pair),
            ).fetchone())
            if len(rows) != 2 or taken or not _can_be_answered(*rows, answers.is_transfer):
                raise NotPossible("These transactions changed meanwhile. Please look at the list again.")
            used |= set(pair)
            conn.execute(
                "INSERT OR REPLACE INTO transfer_answers (first_id, second_id, is_transfer) VALUES (?, ?, ?)",
                (*pair, answers.is_transfer),
            )
            if not answers.is_transfer:  # so that both can be used again at once
                conn.execute(
                    "UPDATE transactions SET transfer_pair_id = NULL, transfer_match_confidence = NULL "
                    "WHERE transaction_id IN (?, ?)", pair,
                )
        mark_transfers_pending(conn)


def _can_be_answered(first: sqlite3.Row, second: sqlite3.Row, is_transfer: bool) -> bool:
    if (
        first["account_id"] == second["account_id"]
        or first["amount"] * second["amount"] >= 0
        or abs(round(first["amount"] + second["amount"], 2)) > 0.01
    ):
        return False
    pairs = {first["transfer_pair_id"], second["transfer_pair_id"]}
    if not is_transfer:
        return len(pairs) == 1  # with each other, or neither has one
    days = date.fromisoformat(first["transaction_date"]) - date.fromisoformat(second["transaction_date"])
    return pairs == {None} and abs(days.days) <= MAX_DAYS_BY_HAND


@contextmanager
def keeping_named_pairs(conn: sqlite3.Connection) -> Iterator[None]:
    """Turn pairs that were matched by a person's name into the user's answers, if what follows
    would undo them. For changes of whose an account is, within the caller's transaction."""
    household = transfer_household(conn)
    if not household.names:
        yield
        return
    unpaired = {"transfer_pair_id": None, "transfer_match_confidence": None}
    transactions = [_row_to_txn(row).model_copy(update=unpaired) for row in list_transactions(conn)]
    named = mentioned_people(transactions, household)
    before = {pair for pair in _matched(transactions, household) if named.keys() & set(pair)}
    yield
    conn.executemany(
        "INSERT OR IGNORE INTO transfer_answers (first_id, second_id, is_transfer) VALUES (?, ?, 1)",
        before - _matched(transactions, transfer_household(conn)),
    )


def _matched(transactions: list[CanonicalTransaction], household: Household) -> set[tuple[str, ...]]:
    sides: dict[str, list[str]] = defaultdict(list)
    for txn in match_transfer_pairs(transactions, household=household):
        if txn.transfer_pair_id:
            sides[txn.transfer_pair_id].append(txn.transaction_id)
    return {tuple(sorted(pair)) for pair in sides.values()}
