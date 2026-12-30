"""Statement parsers for different financial institutions."""

from __future__ import annotations

import re
from dataclasses import dataclass

from ledgerlift.parsers.amex_credit_csv import AmexCreditCSVParser
from ledgerlift.parsers.base import BaseParser
from ledgerlift.parsers.capital_one_credit_pdf import CapitalOneCreditPDFParser
from ledgerlift.parsers.chase_checking_pdf import ChaseCheckingPDFParser
from ledgerlift.parsers.chase_credit_pdf import ChaseCreditPDFParser
from ledgerlift.parsers.deserve_credit_pdf import DeserveCreditPDFParser
from ledgerlift.parsers.sofi_pdf import SoFiPDFParser
from ledgerlift.parsers.wealthfront_cash_pdf import WealthfrontCashPDFParser
from ledgerlift.parsers.wealthfront_greendot_pdf import WealthfrontGreenDotPDFParser


@dataclass(frozen=True)
class StatementType:
    """One kind of statement: who issues it, how to recognize it and what reads it."""

    institution: str
    account_name: str  # the name of the first account with this type
    label: str
    parser: type[BaseParser]
    file_name: str | None = None  # pattern for the name the bank gives its files, with last4 if it's there
    markers: tuple[str, ...] = ()  # patterns that all appear in the text of a PDF
    extension: str = ".pdf"
    no_balance_check: str | None = None  # why its balances never add up

    @property
    def id(self) -> str:
        return f"{self.institution}_{self.account_name}"

    def match_name(self, name: str) -> re.Match[str] | None:
        return re.match(self.file_name, name, re.IGNORECASE) if self.file_name else None

    def numbers(self, file_name: str, found: str | None) -> tuple[str, ...]:
        """The account's numbers, from the file's name or else from what the parser found."""
        match = self.match_name(file_name)
        if match and match.groupdict().get("last4"):
            return (match["last4"],)
        # A longer or shorter one was cut off in the wrong place.
        return tuple(n for n in (found or "").split(",") if re.fullmatch(r"[0-9A-Za-z]{4}", n))

    def matches_text(self, text: str) -> bool:
        return all(re.search(marker, text, re.IGNORECASE) for marker in self.markers)


_CHASE_FILE = r"\d{8}-statements-(?P<last4>\d{4})-?\.pdf$"

STATEMENT_TYPES: dict[str, StatementType] = {
    kind.id: kind
    for kind in (
        StatementType(
            "chase", "checking", "Chase checking", ChaseCheckingPDFParser, _CHASE_FILE,
            (r"\*start\*transaction\s*detail",),
        ),
        StatementType(
            "chase", "credit", "Chase credit card", ChaseCreditPDFParser, _CHASE_FILE,
            (r"Opening/Closing\s+Date", r"chase"),
        ),
        StatementType(
            "capitalone", "credit", "Capital One credit card", CapitalOneCreditPDFParser,
            r"Statement_\d{6}_(?P<last4>\d{4})\.pdf$", (r"days in Billing Cycle",),
        ),
        StatementType(
            "amex", "credit", "American Express credit card", AmexCreditCSVParser, extension=".csv"
        ),
        StatementType(
            "wealthfront", "cash", "Wealthfront cash account", WealthfrontCashPDFParser,
            r"STATEMENT_\d{4}-\d{2}_", (r"Wealthfront", r"Deposits/Credits", r"Withdrawals/Debits"),
        ),
        StatementType(
            "wealthfront", "cash_greendot", "Wealthfront cash account (Green Dot)",
            WealthfrontGreenDotPDFParser, r"GREEN_DOT_STATEMENT_\d{4}-\d{2}_",
            (r"Green Dot", r"\b\d{4}-\d{4}-\d{4}-\d{2}\b"),
            no_balance_check="Its balances include automatic sweeps, which LedgerLift leaves out.",
        ),
        StatementType(
            "sofi", "bank", "SoFi bank account", SoFiPDFParser,
            markers=(r"SoFi Bank|sofi\.com", r"Monthly Statement Period"),
            no_balance_check="SoFi puts checking and savings in one statement, so its balances can't be compared.",
        ),
        StatementType(
            "deserve", "credit", "Deserve credit card", DeserveCreditPDFParser,
            r"[A-Z][a-z]+_\d{4}_STATEMENT\.pdf$", (r"Deserve", r"Statement Period:"),
        ),
    )
}

NO_BALANCE_CHECK = {
    kind.parser().name: kind.no_balance_check for kind in STATEMENT_TYPES.values() if kind.no_balance_check
}


def default_statement_type(institution: str, account_name: str) -> str | None:
    """The type of an account whose name is the usual one, such as chase/credit."""
    key = f"{institution}_{account_name}".lower()
    return key if key in STATEMENT_TYPES else None


def get_parser(statement_type: str) -> BaseParser:
    return STATEMENT_TYPES[statement_type].parser()
