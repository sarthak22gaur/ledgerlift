"""Match transfers between accounts as they stand now, and ask about those that aren't certain."""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from datetime import date
from typing import Any

from pydantic import BaseModel, ConfigDict

from ledgerlift.accounts import accounts_by_id, only_person
from ledgerlift.enrich.transfers import match_transfer_pairs
from ledgerlift.exporters import deduplicate_transactions
from ledgerlift.models import CanonicalTransaction
from ledgerlift.pipeline import _row_to_txn, transfer_household
from ledgerlift.services import NotPossible
from ledgerlift.services.queries import NOT_INTERNAL_FLOW, Scope
from ledgerlift.store import list_transactions, mark_transfers_pending, transaction

MAX_DAYS_APART = 5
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


def save_answers(conn: sqlite3.Connection, answers: TransferAnswers) -> None:
    """Remember whether these are transfers, all or none. The next refresh matches by it."""
    with transaction(conn):
        used: set[str] = set()
        for answer in answers.transfers:
            pair = sorted((answer.first, answer.second))
            rows = conn.execute(
                f"SELECT account_id, amount FROM transactions WHERE {NOT_INTERNAL_FLOW} "
                "AND transaction_id IN (SELECT value FROM json_each(?))",
                (json.dumps(pair),),
            ).fetchall()
            taken = answers.is_transfer and (used & set(pair) or conn.execute(
                "SELECT 1 FROM transfer_answers WHERE is_transfer "
                "AND (first_id IN (?, ?) OR second_id IN (?, ?)) AND NOT (first_id = ? AND second_id = ?)",
                (*pair, *pair, *pair),
            ).fetchone())
            if len(rows) != 2 or taken or not _are_opposite(*rows):
                raise NotPossible("These transactions changed meanwhile. Please look at the list again.")
            used |= set(pair)
            conn.execute(
                "INSERT OR REPLACE INTO transfer_answers (first_id, second_id, is_transfer) VALUES (?, ?, ?)",
                (*pair, answers.is_transfer),
            )
        mark_transfers_pending(conn)


def _are_opposite(first: sqlite3.Row, second: sqlite3.Row) -> bool:
    return first["account_id"] != second["account_id"] and round(first["amount"] + second["amount"], 2) == 0
