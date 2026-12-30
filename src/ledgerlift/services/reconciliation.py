"""Check every saved statement's balances against its own rows."""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

from ledgerlift.models import Direction, ParsedStatement, RawTransaction, StatementMetadata
from ledgerlift.reconciliation import ReconciliationResult, reconcile_statement


def _date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def _decimal(value: float | None) -> Decimal | None:
    return Decimal(str(value)) if value is not None else None


def _direction(value: str | None) -> Direction | None:
    try:
        return Direction(value) if value else None
    except ValueError:
        return None


def load_statement(conn: sqlite3.Connection, row: sqlite3.Row) -> ParsedStatement:
    """Rebuild what the parser returned, in the same row order, without its text and warnings."""
    raw_rows = conn.execute(
        "SELECT * FROM raw_transactions WHERE statement_id = ? ORDER BY id", (row["id"],)
    )
    return ParsedStatement(
        source_file_hash=row["source_file_hash"],
        source_file_path=row["source_file_hash"],
        metadata=StatementMetadata(
            institution=row["institution"],
            account_name=row["account_name"],
            account_type=row["account_type"],
            statement_start_date=_date(row["statement_start_date"]),
            statement_end_date=_date(row["statement_end_date"]),
            beginning_balance=_decimal(row["beginning_balance"]),
            ending_balance=_decimal(row["ending_balance"]),
        ),
        raw_transactions=[
            RawTransaction(
                date_str=raw["transaction_date"] or "",
                description=raw["description"] or "",
                amount_str=str(raw["amount"]) if raw["amount"] is not None else "0",
                direction=_direction(raw["direction"]),
                reference_number=raw["reference_number"],
                section=raw["category_raw"],
            )
            for raw in raw_rows
        ],
        extracted_text="",
        parser_name=row["parser_name"],
        parser_version=row["parser_version"],
    )


def reconcile_all(conn: sqlite3.Connection) -> dict[str, ReconciliationResult]:
    """Return a result per statement ID. Statements that can't be checked are left out."""
    results = {}
    for row in conn.execute("SELECT * FROM statements").fetchall():
        result = reconcile_statement(load_statement(conn, row))
        if result is not None:
            results[row["id"]] = result
    return results
