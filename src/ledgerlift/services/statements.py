"""List imported statement files."""

from __future__ import annotations

import sqlite3
from collections import Counter
from typing import Any

from ledgerlift.reconciliation import ReconciliationResult
from ledgerlift.services.reconciliation import reconcile_all
from ledgerlift.store import list_source_files


def status_counts(conn: sqlite3.Connection) -> Counter[str]:
    """Count statement files by parse status."""
    return Counter(row["parse_status"] for row in list_source_files(conn))


def _describe_balance(result: ReconciliationResult | None) -> dict[str, Any] | None:
    if result is None:
        return None
    return {
        "beginning": float(result.beginning_balance),
        "ending": float(result.ending_balance),
        "expected_ending": float(result.expected_ending),
        "discrepancy": float(result.discrepancy),
        "matches": result.is_reconciled,
    }


def list_statements(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Describe every known file. `balance_check` is null when it can't be checked."""
    rows = conn.execute(
        """
        SELECT f.file_hash, f.relative_path, f.institution, f.account_name, f.parse_status,
               f.parse_error, f.parsed_at, f.enrich_status, s.id AS statement_id,
               s.statement_start_date, s.statement_end_date,
               (SELECT COUNT(*) FROM transactions t WHERE t.source_file_hash = f.file_hash)
                   AS transaction_count
        FROM source_files f LEFT JOIN statements s ON s.source_file_hash = f.file_hash
        ORDER BY f.institution, f.account_name, s.statement_start_date, f.relative_path
        """
    ).fetchall()
    checks = reconcile_all(conn)
    return [
        {**dict(row), "balance_check": _describe_balance(checks.get(row["statement_id"]))}
        for row in rows
    ]
