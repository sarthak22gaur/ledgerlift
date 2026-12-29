"""Tests for src/ledgerlift/intake.py — verifies that account lookups read from SQLite."""

from __future__ import annotations

from datetime import date

from ledgerlift.intake import load_account_lifecycle, load_account_map


def test_account_map_reads_from_sqlite(tmp_db) -> None:
    _, conn = tmp_db
    assert load_account_map(conn) == {}
    conn.execute(
        "INSERT INTO accounts (last4, institution, account_name) "
        "VALUES ('4321', 'chase', 'checking')"
    )
    assert load_account_map(conn) == {"4321": ("chase", "checking")}


def test_account_lifecycle_reads_from_sqlite(tmp_db) -> None:
    _, conn = tmp_db
    conn.execute(
        "INSERT INTO accounts (institution, account_name, opened_date, closed_date) "
        "VALUES ('mybank', 'savings', '2020-01-15', '2024-06-30')"
    )
    assert load_account_lifecycle(conn) == {
        ("mybank", "savings"): {"opened_date": date(2020, 1, 15), "closed_date": date(2024, 6, 30)}
    }
