"""Generate made-up ledgers, for tests and for the app's sample data.

The same input always gives the same database.
"""

from __future__ import annotations

import hashlib
import random
import sqlite3
from collections import defaultdict
from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from ledgerlift import migrations, pipeline, store
from ledgerlift.accounts import SHARED, account_of_folder, save_entries, save_people
from ledgerlift.paths import HOME_ENV_VAR, Paths, resolve_paths

_CREATED_AT = "2020-01-01T00:00:00+00:00"
_OPENING_BALANCE = 2500.0


@dataclass(frozen=True)
class Account:
    institution: str
    name: str
    type: str


CHECKING = Account("chase", "checking", "checking")
CHASE_CARD = Account("chase", "credit", "credit")
AMEX_CARD = Account("amex", "credit", "credit")
CASH = Account("wealthfront", "cash", "cash")
BANK = Account("sofi", "bank", "checking")


@dataclass
class Entry:
    """One made-up transaction, already enriched. A negative amount is money out."""

    account: Account
    day: date
    amount: float
    description: str
    merchant: str | None = None
    category: str | None = "Uncategorized"
    subcategory: str | None = None
    merchant_rule: str | None = None
    category_rule: str | None = None
    confidence: float | None = 0.9
    type: str = "purchase"
    currency: str = "USD"
    pair: str | None = None  # entries with the same value are one matched transfer
    transfer: bool = False
    payment: bool = False
    raw_description: str | None = None


def _digest(*parts: Any) -> str:
    return hashlib.sha256(repr(parts).encode()).hexdigest()


def _insert(conn: sqlite3.Connection, table: str, rows: list[dict[str, Any]]) -> None:
    columns = list(rows[0])
    conn.executemany(
        f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
        [tuple(row[column] for column in columns) for row in rows],
    )


def build_ledger(db: Path, entries: Iterable[Entry]) -> None:
    """Create a database holding the entries, in one statement per account and month."""
    statements: dict[tuple[Account, str], list[tuple[int, Entry]]] = defaultdict(list)
    for index, entry in enumerate(entries):
        statements[entry.account, entry.day.strftime("%Y-%m")].append((index, entry))

    balances: dict[Account, float] = defaultdict(lambda: _OPENING_BALANCE)
    with closing(sqlite3.connect(db)) as conn, conn:
        migrations.create_schema(conn)
        for (account, month), items in sorted(
            statements.items(), key=lambda item: (item[0][1], item[0][0].institution, item[0][0].name)
        ):
            _insert_statement(conn, account, month, items, balances)


def _insert_statement(
    conn: sqlite3.Connection,
    account: Account,
    month: str,
    items: list[tuple[int, Entry]],
    balances: dict[Account, float],
) -> None:
    file_hash = _digest(account, month)
    statement_id = file_hash[:16]
    start = date.fromisoformat(f"{month}-01")
    end = (start + timedelta(days=31)).replace(day=1) - timedelta(days=1)
    change = sum(entry.amount for _, entry in items)
    beginning = balances[account]
    # A card's balance is what is owed, so spending raises it.
    ending = round(beginning + (-change if account.type == "credit" else change), 2)
    balances[account] = ending
    identity = {"account_id": account_of_folder(conn, account.institution, account.name).id}
    parser = {"parser_name": "demo", "parser_version": "1"}

    _insert(conn, "source_files", [{
        "file_hash": file_hash,
        "relative_path": f"{account.institution}/{account.name}/{month[:4]}/demo-{month}.pdf",
        **identity,
        "parse_status": "parsed",
        "parsed_at": _CREATED_AT,
        "enrich_status": "enriched",
        "enriched_at": _CREATED_AT,
        "enriched_transaction_count": len(items),
        "created_at": _CREATED_AT,
    }])
    _insert(conn, "statements", [{
        "id": statement_id,
        "source_file_hash": file_hash,
        "account_type": account.type,
        "statement_start_date": start.isoformat(),
        "statement_end_date": end.isoformat(),
        "beginning_balance": beginning,
        "ending_balance": ending,
        **parser,
        "imported_at": _CREATED_AT,
    }])
    raw_rows, rows = [], []
    for line, (index, entry) in enumerate(items):
        description = entry.raw_description or entry.description
        direction = "credit" if entry.amount > 0 else "debit"
        transaction_id = _digest(index, account, entry.day, entry.description)[:16]
        raw_rows.append({
            "statement_id": statement_id,
            "line_number": line,
            "raw_text": description,
            "transaction_date": entry.day.isoformat(),
            "description": description,
            "amount": entry.amount,
            "direction": direction,
            "transaction_id": transaction_id,
        })
        rows.append({
            "transaction_id": transaction_id,
            "source_file_hash": file_hash,
            "statement_id": statement_id,
            **identity,
            "account_type": account.type,
            "statement_start_date": start.isoformat(),
            "statement_end_date": end.isoformat(),
            "transaction_date": entry.day.isoformat(),
            "posted_date": (entry.day + timedelta(days=1)).isoformat(),
            "description_raw": description,
            "description_normalized": entry.description,
            "amount": entry.amount,
            "currency": entry.currency,
            "direction": direction,
            "transaction_type": entry.type,
            "category_normalized": entry.category,
            "subcategory_normalized": entry.subcategory,
            "merchant_normalized": entry.merchant,
            "merchant_confidence": 0.95 if entry.merchant_rule else 0.3,
            "merchant_rule_id": entry.merchant_rule,
            "category_confidence": entry.confidence,
            "category_rule_id": entry.category_rule,
            "is_transfer_candidate": int(entry.transfer),
            "is_internal_payment_candidate": int(entry.payment),
            "transfer_pair_id": _digest("pair", entry.pair)[:12] if entry.pair else None,
            "transfer_match_confidence": 1.0 if entry.pair else None,
            **parser,
            "import_timestamp": _CREATED_AT,
            "enriched_at": _CREATED_AT,
        })
    _insert(conn, "raw_transactions", raw_rows)
    _insert(conn, "transactions", rows)


# Merchant, description, category, subcategory, typical amount, purchases per month, card.
_SPENDING = (
    ("Costco", "COSTCO WHSE", "Groceries", None, 140, 2, AMEX_CARD),
    ("Trader Joe's", "TRADER JOE S", "Groceries", None, 55, 4, CHASE_CARD),
    ("Amazon", "AMAZON MKTPL", "Shopping", "Online Shopping", 38, 3, AMEX_CARD),
    ("Target", "TARGET", "Shopping", None, 46, 1, CHASE_CARD),
    ("Blue Door Cafe", "BLUE DOOR CAFE", "Dining", "Coffee", 7, 6, CHASE_CARD),
    ("Noodle House", "NOODLE HOUSE", "Dining", None, 32, 3, AMEX_CARD),
    ("Shell", "SHELL OIL", "Transportation", "Gas", 44, 2, CHASE_CARD),
    ("City Transit", "CITY TRANSIT", "Transportation", "Transit", 3, 5, CHASE_CARD),
)
_MONTHLY_BILLS = (
    (1, "Oakwood Apartments", "OAKWOOD APARTMENTS RENT", "Housing", 1850.0, CHECKING),
    (6, "Bright Electric", "BRIGHT ELECTRIC UTILITY", "Utilities", 92.4, CHECKING),
    (11, "Netflix", "NETFLIX.COM", "Subscriptions", 15.49, AMEX_CARD),
)
_UNKNOWN = ("KIOSK 0417", "QZR SERVICES", "MARKET STALL 9", "TKT ONLINE")


def household(start: date, months: int, seed: int = 1) -> list[Entry]:
    """Invent the everyday finances of one household, starting with a given month."""
    # Only random() is guaranteed to repeat across Python versions.
    rng = random.Random(seed)

    def spread(typical: float) -> float:
        return round(typical * (0.5 + rng.random()), 2)

    entries: list[Entry] = []
    for offset in range(months):
        year, month = divmod(start.year * 12 + start.month - 1 + offset, 12)
        first = date(year, month + 1, 1)
        tag = first.strftime("%Y-%m")

        def on(day: int) -> date:
            return first + timedelta(days=day - 1)

        for day in (1, 15):
            entries.append(Entry(
                CHECKING, on(day), 2900.0, "NORTHWIND PAYROLL DIRECT DEP", "Northwind", "Income",
                "Salary", "northwind", "northwind", type="deposit",
            ))
        for day, merchant, description, category, amount, account in _MONTHLY_BILLS:
            rule = merchant.lower().replace(" ", "_")
            entries.append(Entry(
                account, on(day), -amount, description, merchant, category,
                merchant_rule=rule, category_rule=rule,
            ))
        card_totals = {AMEX_CARD: 15.49, CHASE_CARD: 0.0}
        for merchant, description, category, subcategory, typical, count, account in _SPENDING:
            rule = merchant.lower().replace(" ", "_").replace("'", "")
            for _ in range(count):
                amount = spread(typical)
                card_totals[account] += amount
                entries.append(Entry(
                    account, on(1 + int(rng.random() * 28)), -amount,
                    f"{description} {int(rng.random() * 900) + 100}", merchant, category, subcategory,
                    rule, rule,
                ))
        unknown = _UNKNOWN[int(rng.random() * len(_UNKNOWN))]
        entries.append(Entry(
            CHASE_CARD, on(19), -spread(24), unknown, unknown.title(), confidence=0.0,
        ))
        for account, name in ((AMEX_CARD, "AMEX"), (CHASE_CARD, "CHASE CREDIT CRD")):
            total = round(card_totals[account], 2)
            for side, amount in ((CHECKING, -total), (account, total)):
                entries.append(Entry(
                    side, on(24 if side is CHECKING else 25), amount, f"{name} AUTOPAY PAYMENT",
                    "Card Payment", "Credit Card Payment", None, "card_payment", "card_payment",
                    type="payment", pair=f"card-{account.institution}-{tag}", payment=True,
                ))
        for side, amount in ((CHECKING, -400.0), (CASH, 400.0)):
            entries.append(Entry(
                side, on(16), amount, "TRANSFER TO WEALTHFRONT CASH", "Wealthfront", "Transfers",
                "Bank Transfer", "wealthfront", "wealthfront", type="transfer",
                pair=f"savings-{tag}", transfer=True,
            ))
        entries.append(Entry(
            CASH, on(28), round(6 + offset * 0.35, 2), "INTEREST PAYMENT", "Wealthfront", "Interest",
            None, "wealthfront", "type:interest", 0.7, "interest",
        ))
        if offset % 2:
            entries.append(Entry(
                CHECKING, on(8), spread(60), "ZELLE FROM ROOMMATE", "Roommate", "Reimbursement",
                None, "roommate", "roommate", type="ach",
            ))
    return entries


# --- The app's sample data ------------------------------------------------------


def sample_paths(paths: Paths) -> Paths:
    """The sample ledger has a home folder of its own, so nothing in it is shared with the real one."""
    return resolve_paths({HOME_ENV_VAR: str(paths.settings.parent / "demo")})


_PEOPLE = [{"name": "Alex", "statement_names": ["Alex Morgan"]}, {"name": "Sam", "statement_names": ["Sam Rivera"]}]
_OWNERS = {CHECKING: "Alex", CHASE_CARD: "Alex", BANK: "Sam", AMEX_CARD: "Sam", CASH: SHARED}


def _shared_finances(start: date, months: int) -> list[Entry]:
    """The same everyday finances for two people. Both pay into a shared account, which pays the bills."""
    entries = []
    for entry in household(start, months):
        month = (entry.day.year - start.year) * 12 + entry.day.month - start.month
        if entry.merchant in ("Oakwood Apartments", "Bright Electric"):
            entry = replace(entry, account=CASH)
        elif entry.merchant == "Wealthfront" and entry.transfer:
            entry = replace(entry, amount=1100.0 if entry.amount > 0 else -1100.0)
        elif entry.account == CHECKING and entry.description.startswith("AMEX") and month != months - 2:
            entry = replace(entry, account=BANK)  # once, Alex pays Sam's card
        entries.append(entry)

    for offset in range(months):
        year, month = divmod(start.year * 12 + start.month - 1 + offset, 12)
        for day in (1, 15):
            entries.append(Entry(
                BANK, date(year, month + 1, day), 2100.0, "HARBOR CLINIC PAYROLL", "Harbor Clinic", "Income",
                "Salary", type="deposit",
            ))
        for side, amount in ((BANK, -1000.0), (CASH, 1000.0)):
            entries.append(Entry(
                side, date(year, month + 1, 17), amount, "TRANSFER TO WEALTHFRONT CASH", "Wealthfront", "Transfers",
                "Bank Transfer", type="transfer", transfer=True,
            ))
    # The last month has a payment that names the other person, and one that only the user can explain.
    for side, day, amount, description in (
        (CHECKING, 12, -150.0, "ZELLE PAYMENT TO SAM RIVERA"),
        (BANK, 12, 150.0, "ZELLE PAYMENT FROM ALEX MORGAN"),
        (BANK, 20, -64.5, "VENMO PAYMENT 1038"),
        (CHECKING, 21, 64.5, "VENMO CASHOUT"),
    ):
        entries.append(Entry(side, date(year, month + 1, day), amount, description, type="ach"))
    return entries


def create_sample(paths: Paths, today: date | None = None) -> Paths:
    """Make a new sample ledger: a year of two people's finances, up to last month."""
    sample = sample_paths(paths)
    for suffix in ("", "-wal", "-shm"):  # a crash can leave the last one behind
        sample.db.with_name(sample.db.name + suffix).unlink(missing_ok=True)
    sample.db.parent.mkdir(parents=True, exist_ok=True)
    first = (today or date.today()).replace(day=1)
    build_ledger(sample.db, _shared_finances(date(first.year - 1, first.month, 1), 12))
    store.init_db(paths=sample)
    with closing(store.get_connection(sample.db)) as conn:
        with conn:
            conn.execute("UPDATE people SET name = ?", (_PEOPLE[0]["name"],))  # the one every ledger starts with
            save_people(conn, _PEOPLE)
            save_entries(conn, [
                {"account": f"{account.institution}/{account.name}", "owner": owner} for account, owner in _OWNERS.items()
            ])
            _insert(conn, "merchant_rules", [
                {
                    "id": merchant.lower().replace(" ", "_"), "priority": 1000, "match_type": "contains",
                    "match_pattern": text, "canonical_merchant": merchant, "category": category,
                    "subcategory": subcategory, "source": "user",
                }
                for merchant, text, category, subcategory in _INVENTED
            ])
            store.mark_rules_changed(conn)
        # With the real rules, so that editing one doesn't change anything else.
        pipeline.refresh(conn, sample)
    return sample


# Names that the built-in rules can't know.
_INVENTED = (
    ("Northwind", "NORTHWIND PAYROLL", "Income", "Salary"),
    ("Harbor Clinic", "HARBOR CLINIC PAYROLL", "Income", "Salary"),
    ("Oakwood Apartments", "OAKWOOD APARTMENTS", "Rent / Housing", None),
    ("Bright Electric", "BRIGHT ELECTRIC", "Utilities", None),
    ("Blue Door Cafe", "BLUE DOOR CAFE", "Dining", "Coffee"),
    ("Noodle House", "NOODLE HOUSE", "Dining", None),
    ("City Transit", "CITY TRANSIT", "Transportation", "Transit"),
    ("Roommate", "ZELLE FROM ROOMMATE", "Reimbursement", None),
)
