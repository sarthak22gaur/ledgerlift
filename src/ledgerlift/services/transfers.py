"""Match transfers between accounts as they stand now, without saving the result."""

from __future__ import annotations

import sqlite3
from collections import defaultdict

from ledgerlift.enrich.transfers import match_transfer_pairs
from ledgerlift.exporters import deduplicate_transactions
from ledgerlift.models import CanonicalTransaction
from ledgerlift.pipeline import _row_to_txn
from ledgerlift.store import list_transactions


def find_transfer_pairs(conn: sqlite3.Connection) -> dict[str, list[CanonicalTransaction]]:
    """Return the transactions of each pair, by pair ID."""
    transactions = deduplicate_transactions([_row_to_txn(row) for row in list_transactions(conn)])
    pairs: dict[str, list[CanonicalTransaction]] = defaultdict(list)
    for txn in match_transfer_pairs(transactions):
        if txn.transfer_pair_id:
            pairs[txn.transfer_pair_id].append(txn)
    return dict(pairs)
