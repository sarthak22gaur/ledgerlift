"""Validation checks for parsed statements."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from decimal import Decimal

from ledgerlift.models import Direction, ParsedStatement

logger = logging.getLogger(__name__)


def validate_parsed_statement(parsed: ParsedStatement) -> list[str]:
    """Run validation checks on a parsed statement. Returns a list of warnings."""
    warnings: list[str] = []

    # Check statement period detected
    if parsed.metadata.statement_start_date is None:
        warnings.append("Statement start date not detected")
    if parsed.metadata.statement_end_date is None:
        warnings.append("Statement end date not detected")

    # Check transactions exist
    if not parsed.raw_transactions:
        if not parsed.empty_statement:
            warnings.append("No transactions extracted")
        return warnings

    # Check all transactions have required fields
    for i, txn in enumerate(parsed.raw_transactions):
        if not txn.date_str:
            warnings.append(f"Transaction {i}: missing date")
        if not txn.description:
            warnings.append(f"Transaction {i}: missing description")
        if not txn.amount_str:
            warnings.append(f"Transaction {i}: missing amount")

    # Balance reconciliation
    from ledgerlift.reconciliation import reconcile_statement

    recon = reconcile_statement(parsed)
    if recon is not None and not recon.is_reconciled:
        warnings.append(
            f"Balance reconciliation failed: beginning={recon.beginning_balance}, "
            f"expected_ending={recon.expected_ending}, actual_ending={recon.ending_balance}, "
            f"discrepancy={recon.discrepancy}"
        )

    # Try to validate totals against statement summary
    if parsed.metadata.total_credits is not None:
        credit_sum = _sum_by_direction(parsed, Direction.CREDIT)
        if credit_sum is not None and credit_sum != parsed.metadata.total_credits:
            warnings.append(
                f"Credit total mismatch: extracted={credit_sum}, "
                f"statement={parsed.metadata.total_credits}"
            )

    if parsed.metadata.total_debits is not None:
        debit_sum = _sum_by_direction(parsed, Direction.DEBIT)
        if debit_sum is not None and debit_sum != parsed.metadata.total_debits:
            warnings.append(
                f"Debit total mismatch: extracted={debit_sum}, "
                f"statement={parsed.metadata.total_debits}"
            )

    return warnings


@dataclass
class ValidationResult:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


# Totals in a statement's summary, such as "Purchases +$350.00" and "Transactions $25.10".
_STATED_TOTAL = re.compile(
    r"^(?:Payments?(?:,| and)(?: Other)? Credits?(?: and Adjustments)?|Other Credits|Purchases|Transactions|"
    r"Cash Advances|Balance Transfers|Fees(?: Charged)?|Interest Charged|Total .+ for this Period)"
    r"\s*[-+]?\s*\$?([\d,]+\.\d{2})\s*$",
    re.IGNORECASE | re.MULTILINE,
)


def _shows_activity(parsed: ParsedStatement) -> bool:
    """Say whether the balances or totals of a statement prove that it has transactions."""
    meta = parsed.metadata
    balances = (meta.beginning_balance, meta.ending_balance)
    stated = [Decimal(total.replace(",", "")) for total in _STATED_TOTAL.findall(parsed.extracted_text)]
    return (
        (None not in balances and balances[0] != balances[1])
        or any((meta.total_credits, meta.total_debits))
        or any(stated)
    )


def check_parsed_statement(parsed: ParsedStatement) -> ValidationResult:
    """Separate incomplete extraction from advisory metadata warnings."""
    from ledgerlift.reconciliation import reconcile_statement

    errors = list(parsed.extraction_errors)
    warnings = validate_parsed_statement(parsed)
    strict_parser = parsed.parser_name in {
        "chase_checking_pdf", "wealthfront_cash_pdf", "wealthfront_greendot_pdf",
    }
    if not parsed.raw_transactions and strict_parser and not parsed.empty_statement:
        errors.append("No transactions were found, and the statement doesn't say it is empty.")
    elif not parsed.raw_transactions and _shows_activity(parsed):
        errors.append("This statement shows activity, but no transactions could be read from it.")
    for i, txn in enumerate(parsed.raw_transactions):
        if not txn.date_str or not txn.description or not txn.amount_str:
            errors.append(f"Transaction {i + 1} has no date, description or amount.")
    recon = reconcile_statement(parsed)
    if recon is not None and not recon.is_reconciled:
        errors.append(f"The balances don't add up: off by ${abs(recon.discrepancy):,.2f}")
    warnings = [w for w in warnings if not w.startswith("Balance reconciliation failed:")]
    return ValidationResult(errors=list(dict.fromkeys(errors)), warnings=warnings)


def _sum_by_direction(parsed: ParsedStatement, direction: Direction) -> Decimal | None:
    """Sum transaction amounts for a given direction."""
    from ledgerlift.utils.money import parse_amount

    total = Decimal("0")
    for txn in parsed.raw_transactions:
        if txn.direction == direction:
            amount = parse_amount(txn.amount_str)
            if amount is None:
                return None  # Can't validate if amounts don't parse
            total += abs(amount)
    return total
