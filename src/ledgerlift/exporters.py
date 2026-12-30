"""Export canonical transactions to CSV and JSON."""

from __future__ import annotations

import csv
import json
import logging
from collections.abc import Set
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from ledgerlift.accounts import Account, owner_name
from ledgerlift.models import CanonicalTransaction

logger = logging.getLogger(__name__)

CSV_FIELDS = [
    "transaction_id",
    "person",
    "institution",
    "account",
    "account_label",
    "account_type",
    "transaction_date",
    "posted_date",
    "description_raw",
    "description_normalized",
    "merchant_normalized",
    "merchant_confidence",
    "merchant_rule_id",
    "amount",
    "currency",
    "direction",
    "transaction_type",
    "category_raw",
    "category_normalized",
    "category_confidence",
    "category_rule_id",
    "subcategory_normalized",
    "is_transfer_candidate",
    "is_internal_payment_candidate",
    "transfer_pair_id",
    "transfer_match_confidence",
    "household_transfer",
    "reference_number",
    "source_file_hash",
    "statement_start_date",
    "statement_end_date",
    "parser_name",
    "parser_version",
    "import_timestamp",
    "enriched_at",
]


def _columns(
    txn: CanonicalTransaction, accounts: dict[int, Account], people: dict[int, str], household_pairs: Set[str]
) -> dict[str, Any]:
    """A transaction with its account in words, because an ID means nothing outside the ledger.

    `household_pairs` are the transfers with one side outside the exported accounts. For those,
    `household_transfer` says whether the money was sent or received. With all accounts exported
    it is always empty.
    """
    direction = "sent" if txn.amount < 0 else "received"
    account = accounts[txn.account_id]
    return {
        **txn.model_dump(exclude={"account_id"}),
        "person": owner_name(people, account.owner_id),
        "institution": account.institution,
        "account": account.slug,
        "account_label": account.label,
        "household_transfer": direction if txn.transfer_pair_id in household_pairs else None,
    }


def deduplicate_transactions(
    transactions: list[CanonicalTransaction],
) -> list[CanonicalTransaction]:
    """Deduplicate transactions using a conservative key.

    Dedup key: transaction_id

    Transaction IDs include source-file and in-statement identity. This only
    removes exact parser reruns of the same canonical transaction.
    """
    seen: set[str] = set()
    unique: list[CanonicalTransaction] = []

    for txn in transactions:
        key = txn.transaction_id
        if key not in seen:
            seen.add(key)
            unique.append(txn)
        else:
            logger.debug("Deduplicating transaction: %s", key)

    deduped = len(transactions) - len(unique)
    if deduped > 0:
        logger.info("Deduplicated %d transactions", deduped)

    return unique


def sort_transactions(
    transactions: list[CanonicalTransaction], accounts: dict[int, Account]
) -> list[CanonicalTransaction]:
    """Sort transactions deterministically for stable output."""
    def place(txn: CanonicalTransaction) -> tuple:
        account = accounts[txn.account_id]
        return txn.transaction_date, account.institution, account.short_name, txn.amount, txn.transaction_id

    return sorted(transactions, key=place)


class JsonEncoder(json.JSONEncoder):
    """Custom JSON encoder for our data types."""

    def default(self, o: object) -> object:
        if isinstance(o, Decimal):
            return str(o)
        if isinstance(o, (date, datetime)):
            return o.isoformat()
        return super().default(o)


def as_text_cell(text: str) -> str:
    """Keep a spreadsheet from running text as a formula. Only for text, because amounts can start with a minus."""
    return f"'{text}" if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text


def export_csv(
    transactions: list[CanonicalTransaction], output_path: Path, accounts: dict[int, Account], people: dict[int, str],
    household_pairs: Set[str] = frozenset(),
) -> Path:
    """Export transactions to CSV."""
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for txn in transactions:
            values, row = _columns(txn, accounts, people, household_pairs), {}
            for field in CSV_FIELDS:
                value = values[field]
                if isinstance(value, (date, datetime)):
                    row[field] = value.isoformat()
                elif isinstance(value, Decimal):
                    row[field] = str(value)
                elif hasattr(value, "value"):  # Enum
                    row[field] = value.value
                elif value is None:
                    row[field] = ""
                elif isinstance(value, str):
                    row[field] = as_text_cell(value)
                else:
                    row[field] = str(value)
            writer.writerow(row)

    logger.info("Exported %d transactions to %s", len(transactions), output_path)
    return output_path


def export_json(
    transactions: list[CanonicalTransaction], output_path: Path, accounts: dict[int, Account], people: dict[int, str],
    household_pairs: Set[str] = frozenset(),
) -> Path:
    """Export transactions to JSON."""
    output_path.parent.mkdir(parents=True, exist_ok=True)

    data = []
    for txn in transactions:
        d = _columns(txn, accounts, people, household_pairs)
        # Convert enums to values
        for key, val in d.items():
            if hasattr(val, "value"):
                d[key] = val.value
        data.append(d)

    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, cls=JsonEncoder)

    logger.info("Exported %d transactions to %s", len(transactions), output_path)
    return output_path
