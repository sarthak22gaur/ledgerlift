"""Build ledgers as version 3 of the schema stored them."""

from __future__ import annotations

import hashlib
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

from ledgerlift.hashing import hash_file
from ledgerlift.normalize import generate_transaction_id, normalize_statement
from ledgerlift.models import CanonicalTransaction, RawTransaction
from ledgerlift.parsers import STATEMENT_TYPES
from ledgerlift.paths import Paths, read_resource
from ledgerlift.pipeline import _txn_to_row
from ledgerlift.utils.dates import parse_transaction_date
from ledgerlift.utils.money import parse_amount


def create(db: Path) -> None:
    db.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(read_resource("resources/schema.v3.sql"))
        conn.execute("INSERT INTO schema_versions VALUES (3)")
        conn.commit()


def _insert(conn: sqlite3.Connection, table: str, row: dict) -> None:
    conn.execute(
        f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' for _ in row)})", list(row.values())
    )


def _with_old_date(txn: CanonicalTransaction, row: RawTransaction, number: int) -> CanonicalTransaction:
    """Version 3 gave rows of the later year the earlier one, from the month the file starts in."""
    start, end = txn.statement_start_date, txn.statement_end_date
    day = parse_transaction_date(row.date_str, end.year)
    if start.year < end.year and day.month >= start.month:
        day = day.replace(year=start.year)
    if day == txn.transaction_date:
        return txn
    transaction_id = generate_transaction_id(
        txn.institution, txn.account_name, day.isoformat(), str(txn.amount), txn.description_normalized,
        txn.source_file_hash, number, txn.reference_number, row.date_str,
    )
    return txn.model_copy(update={"transaction_date": day, "transaction_id": transaction_id})


def add_file(paths: Paths, source: Path, kind: str) -> str:
    """Save a statement file as version 3 did, without comparing it with others."""
    statement_type = STATEMENT_TYPES[kind]
    institution, account = statement_type.institution, statement_type.account_name
    file_hash = hash_file(source)
    parsed = statement_type.parser().parse(source, file_hash)
    meta = parsed.metadata
    path = paths.raw / institution / account / str(meta.statement_end_date.year) / source.name
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, path)
    statement_id = hashlib.sha256(f"{file_hash}:{institution}:{account}".encode()).hexdigest()[:16]
    with closing(sqlite3.connect(paths.db)) as conn, conn:
        _insert(conn, "source_files", {
            "file_hash": file_hash, "relative_path": path.relative_to(paths.raw).as_posix(),
            "institution": institution, "account_name": account, "parse_status": "parsed", "parsed_at": "2025-06-01",
        })
        _insert(conn, "statements", {
            "id": statement_id, "source_file_hash": file_hash, "institution": institution, "account_name": account,
            "account_type": meta.account_type, "statement_start_date": meta.statement_start_date.isoformat(),
            "statement_end_date": meta.statement_end_date.isoformat(), "parser_name": parsed.parser_name,
            "parser_version": parsed.parser_version,
            "beginning_balance": float(meta.beginning_balance) if meta.beginning_balance is not None else None,
            "ending_balance": float(meta.ending_balance) if meta.ending_balance is not None else None,
        })
        for number, row in enumerate(parsed.raw_transactions):
            _insert(conn, "raw_transactions", {
                "statement_id": statement_id, "line_number": number, "raw_text": row.description,
                "transaction_date": row.date_str, "description": row.description,
                "amount": float(parse_amount(row.amount_str)), "direction": row.direction.value,
                "category_raw": row.section, "reference_number": row.reference_number,
            })
        for number, (row, txn) in enumerate(zip(parsed.raw_transactions, normalize_statement(parsed), strict=True)):
            txn = _with_old_date(txn, row, number)
            _insert(conn, "transactions", _txn_to_row(txn, file_hash, statement_id))
    return file_hash
