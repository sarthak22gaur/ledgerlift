"""Transaction normalization: raw parsed data -> canonical schema."""

from __future__ import annotations

import hashlib
import logging
import re
from datetime import date, datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from ledgerlift.models import (
    CanonicalTransaction,
    Direction,
    ParsedStatement,
    RawTransaction,
    TransactionType,
)
from ledgerlift.utils.dates import date_in_statement, parse_transaction_date
from ledgerlift.utils.money import parse_amount
from ledgerlift.utils.text import normalize_description

if TYPE_CHECKING:
    from ledgerlift.accounts import Account

logger = logging.getLogger(__name__)

# Keywords for classifying transaction types
TYPE_KEYWORDS: list[tuple[re.Pattern[str], TransactionType]] = [
    (re.compile(r"\bACH\b", re.IGNORECASE), TransactionType.ACH),
    (re.compile(r"\bOnline Transfer\b", re.IGNORECASE), TransactionType.TRANSFER),
    (re.compile(r"\bZelle\b", re.IGNORECASE), TransactionType.TRANSFER),
    (re.compile(r"\bWire\b", re.IGNORECASE), TransactionType.TRANSFER),
    (re.compile(r"\bATM\b", re.IGNORECASE), TransactionType.ATM),
    (re.compile(r"\bCheck\s*#?\d", re.IGNORECASE), TransactionType.CHECK),
    (re.compile(r"\bFee\b", re.IGNORECASE), TransactionType.FEE),
    (re.compile(r"\bService Charge\b", re.IGNORECASE), TransactionType.FEE),
    (re.compile(r"\bInterest\b", re.IGNORECASE), TransactionType.INTEREST),
    (re.compile(r"\bDeposit\b", re.IGNORECASE), TransactionType.DEPOSIT),
    (re.compile(r"\bWithdrawal\b", re.IGNORECASE), TransactionType.WITHDRAWAL),
    (re.compile(r"\bPayment\b", re.IGNORECASE), TransactionType.PAYMENT),
    (re.compile(r"\bDirect Dep\b", re.IGNORECASE), TransactionType.DEPOSIT),
    (re.compile(r"\bPurchase\b", re.IGNORECASE), TransactionType.PURCHASE),
    (re.compile(r"\bDebit Card\b", re.IGNORECASE), TransactionType.PURCHASE),
]


def classify_transaction_type(description: str, section: str | None = None) -> TransactionType:
    """Classify a transaction type based on description and section."""
    for pattern, txn_type in TYPE_KEYWORDS:
        if pattern.search(description):
            return txn_type

    # Fall back to section-based classification
    if section:
        section_lower = section.lower()
        if "check" in section_lower:
            return TransactionType.CHECK
        if "atm" in section_lower:
            return TransactionType.ATM
        if "fee" in section_lower:
            return TransactionType.FEE
        if "deposit" in section_lower:
            return TransactionType.DEPOSIT
        if "electronic" in section_lower:
            return TransactionType.ACH

    return TransactionType.UNKNOWN


def generate_transaction_id(
    institution: str,
    account_name: str,
    transaction_date: str,
    amount: str,
    description: str,
    source_file_hash: str,
    sequence_in_statement: int,
    reference_number: str | None = None,
    raw_date_key: str | None = None,
) -> str:
    """Generate a stable, deterministic transaction ID.

    `account_name` is the account's short name. Corrections refer to these IDs and have to apply
    again when a removed file returns, so the parts and their order can't change.
    """
    components = (
        f"{institution}|{account_name}|{transaction_date}|{amount}|{description}|"
        f"{source_file_hash}|{sequence_in_statement}|{reference_number or ''}|"
        f"{raw_date_key or ''}"
    )
    return hashlib.sha256(components.encode()).hexdigest()[:16]


def savings_short_name(short_name: str) -> str:
    """Name the savings part of a SoFi account. The first account's part is just "savings"."""
    return "savings" if short_name == "bank" else f"{short_name}-savings"


def is_savings(row: RawTransaction) -> bool:
    """SoFi has checking and savings in one statement. The savings rows go to an account of their own."""
    return row.section == "savings"


def _year_of(parsed: ParsedStatement) -> int:
    day = parsed.metadata.statement_end_date or parsed.metadata.statement_start_date
    if day is None:
        logger.warning("No year available for normalization, using current year")
        return datetime.now().year
    return day.year


def is_understood(parsed: ParsedStatement) -> bool:
    """Whether every row has a date and an amount that can be saved."""
    year = _year_of(parsed)
    return all(_date_and_amount(row, parsed, year) is not None for row in parsed.raw_transactions)


def normalize_rows(
    parsed: ParsedStatement, account: Account, savings: Account | None = None
) -> list[CanonicalTransaction | None]:
    """Normalize each row of a parsed statement. A row that can't be understood gives None.

    `savings` is the account of the savings rows, for a statement that has any.
    """
    year, now = _year_of(parsed), datetime.now()
    return [
        _normalize_transaction(raw_txn, parsed, account, savings, year, now, sequence_in_statement)
        for sequence_in_statement, raw_txn in enumerate(parsed.raw_transactions)
    ]


def _date_and_amount(raw: RawTransaction, parsed: ParsedStatement, year: int) -> tuple[date, Decimal] | None:
    end = parsed.metadata.statement_end_date
    txn_date = date_in_statement(raw.date_str, end) if end else parse_transaction_date(raw.date_str, year)
    amount = parse_amount(raw.amount_str)
    return None if txn_date is None or amount is None else (txn_date, amount)


def _normalize_transaction(
    raw: RawTransaction,
    parsed: ParsedStatement,
    account: Account,
    savings: Account | None,
    year: int,
    import_ts: datetime,
    sequence_in_statement: int,
) -> CanonicalTransaction | None:
    understood = _date_and_amount(raw, parsed, year)
    if understood is None:
        return None
    txn_date, amount = understood
    direction = raw.direction or Direction.DEBIT

    if direction == Direction.DEBIT:
        amount = -abs(amount)
    else:
        amount = abs(amount)

    desc_normalized = normalize_description(raw.description)
    txn_type = classify_transaction_type(raw.description, raw.section)

    account_type = parsed.metadata.account_type
    if savings is not None and is_savings(raw):
        account, account_type = savings, "savings"

    txn_id = generate_transaction_id(
        institution=account.institution,
        account_name=account.short_name,
        transaction_date=txn_date.isoformat(),
        amount=str(amount),
        description=desc_normalized,
        source_file_hash=parsed.source_file_hash,
        sequence_in_statement=sequence_in_statement,
        reference_number=raw.reference_number,
        raw_date_key=raw.date_str,
    )

    # Amex CSVs provide rich categories like "Restaurant-Restaurant" (contains dash, title-case).
    category_raw = None
    if raw.section and "-" in raw.section and raw.section[0].isupper():
        category_raw = raw.section

    return CanonicalTransaction(
        transaction_id=txn_id,
        source_file_hash=parsed.source_file_hash,
        source_file_path=parsed.source_file_path,
        account_id=account.id,
        account_type=account_type,
        statement_start_date=parsed.metadata.statement_start_date,
        statement_end_date=parsed.metadata.statement_end_date,
        transaction_date=txn_date,
        description_raw=raw.description,
        description_normalized=desc_normalized,
        amount=amount,
        direction=direction,
        transaction_type=txn_type,
        category_raw=category_raw,
        reference_number=raw.reference_number,
        parser_name=parsed.parser_name,
        parser_version=parsed.parser_version,
        import_timestamp=import_ts,
    )
