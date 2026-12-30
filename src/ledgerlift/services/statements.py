"""List saved statement files, and move, read again or remove them."""

from __future__ import annotations

import os
import sqlite3
from collections import Counter
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from ledgerlift import linking, store
from ledgerlift.accounts import Owner, accounts_by_id, create_account, find_account, move_numbers, statement_type_of
from ledgerlift.detection import covered_by_saved, detect, is_covered
from ledgerlift.hashing import hash_file
from ledgerlift.linking import NeedsAnswers, Removal
from ledgerlift.models import ParsedStatement
from ledgerlift.parsers import NO_BALANCE_CHECK
from ledgerlift.parsers.base import ParseError
from ledgerlift.paths import Paths, free_path
from ledgerlift.pipeline import discover_source_files, save_file
from ledgerlift.reconciliation import reconcile_statement
from ledgerlift.services import AlreadyCovered, NotPossible
from ledgerlift.services.people import owner_of_new
from ledgerlift.services.queries import Scope
from ledgerlift.services.reconciliation import load_statement
from ledgerlift.store import list_source_files


def status_counts(conn: sqlite3.Connection) -> Counter[str]:
    """Count statement files by parse status."""
    return Counter(row["parse_status"] for row in list_source_files(conn))


def balance_check(parsed: ParsedStatement) -> dict[str, Any]:
    """Compare a statement's balances with its rows. `matches` is null when that isn't possible."""
    result = reconcile_statement(parsed)
    if result is not None:
        return {
            "matches": result.is_reconciled,
            "beginning": float(result.beginning_balance),
            "ending": float(result.ending_balance),
            "expected_ending": float(result.expected_ending),
            "discrepancy": float(result.discrepancy),
        }
    if parsed.parser_name in NO_BALANCE_CHECK:
        reason = NO_BALANCE_CHECK[parsed.parser_name]
    elif parsed.metadata.beginning_balance is None or parsed.metadata.ending_balance is None:
        reason = "This file doesn't say what the balances were."
    else:
        reason = "No transactions were found in this file."
    return {"matches": None, "reason": reason}


def list_statements(conn: sqlite3.Connection, scope: Scope) -> list[dict[str, Any]]:
    """Describe the known files of a scope. `balance_check` is null for one that was never read."""
    rows = conn.execute(
        """
        SELECT f.file_hash, f.relative_path, f.account_id, f.parse_status,
               f.parse_error, f.parsed_at, f.enrich_status, s.id AS statement_id,
               s.statement_start_date, s.statement_end_date, s.imported_at,
               COALESCE(NULLIF((SELECT COUNT(*) FROM raw_transactions r WHERE r.statement_id = s.id), 0),
                   (SELECT COUNT(*) FROM transactions t WHERE t.source_file_hash = f.file_hash))
                   AS transaction_count
        FROM source_files f JOIN accounts a ON a.id = f.account_id
        LEFT JOIN statements s ON s.source_file_hash = f.file_hash
        ORDER BY a.institution, a.short_name, s.statement_start_date, f.relative_path
        """
    ).fetchall()
    known = accounts_by_id(conn)
    statements = {row["id"]: row for row in conn.execute("SELECT * FROM statements")}
    return [
        {
            **{key: row[key] for key in row.keys() if key != "account_id"},
            "account": known[row["account_id"]].describe(),
            "balance_check": (
                balance_check(load_statement(conn, statements[row["statement_id"]]))
                if row["statement_id"]
                else None
            ),
        }
        for row in rows
        if scope is None or row["account_id"] in scope
    ]


def statement_file(conn: sqlite3.Connection, file_hash: str) -> sqlite3.Row:
    file = store.get_source_file(conn, file_hash)
    if file is None:
        raise NotPossible("This statement is no longer in your ledger.")
    return file


def change_account(
    conn: sqlite3.Connection,
    paths: Paths,
    file_hash: str,
    account_id: int | None,
    new_name: str | None = None,
    answers: Mapping[str, str] | None = None,
    anyway: bool = False,
    owner: Owner | None = None,
) -> None:
    """Move a statement to another account, or to a new one of `owner`. Raises NeedsAnswers.

    Raises AlreadyCovered, unless `anyway` is set, if that account has a statement for these days.

    Later files with the same number follow it there.
    """
    path = paths.raw / statement_file(conn, file_hash)["relative_path"]
    numbers = detect(path, file_hash).numbers if path.is_file() else ()
    with store.transaction(conn):
        file = statement_file(conn, file_hash)
        kind = statement_type_of(find_account(conn, file["account_id"]))
        if kind is None:
            raise NotPossible("LedgerLift doesn't know what kind of statement this is.")
        if account_id is None:
            target = create_account(conn, owner_of_new(conn, owner), kind, new_name, numbers)
        else:
            target = find_account(conn, account_id)
        if target is None or target.statement_type != kind:
            raise NotPossible("This statement doesn't belong to that kind of account.")
        if target.id == file["account_id"]:
            return
        saved = linking.saved_statement(conn, file_hash)
        if saved is not None and not anyway and not linking.is_export(file["relative_path"]):
            if is_covered(conn, file_hash, target.id, covered_by_saved(saved)):
                raise AlreadyCovered
        try:
            linking.move_statement(conn, file_hash, target, answers)
        except ParseError as exc:
            raise NotPossible(str(exc)) from exc
        move_numbers(conn, file["account_id"], target.id, numbers)


def _original_problem(path: Path, file_hash: str) -> str | None:
    if not path.is_file():
        return "is gone"
    return "has changed" if hash_file(path) != file_hash else None


def lost_originals(conn: sqlite3.Connection, paths: Paths) -> list[str]:
    """The names of the files that can't be read again, because they are gone or have changed."""
    return sorted(
        Path(file["relative_path"]).name
        for file in list_source_files(conn)
        if _original_problem(paths.raw / file["relative_path"], file["file_hash"])
    )


def reprocess(conn: sqlite3.Connection, paths: Paths, file_hash: str) -> Path:
    """Read a saved file again. If that fails, it keeps what it had.

    Raises ParseError, NeedsAnswers, or NotPossible without the original file as it was imported.
    """
    file = statement_file(conn, file_hash)
    path = paths.raw / file["relative_path"]
    if problem := _original_problem(path, file_hash):
        raise NotPossible(f"The original file {problem}, so it can't be read again. Its data is unchanged.")
    save_file(conn, paths, path, find_account(conn, file["account_id"]))
    return path


def reprocess_all(
    conn: sqlite3.Connection,
    paths: Paths,
    file_hashes: list[str],
    ask: Callable[[str, Path], Any],
    progress: Callable[[int, int, str], None] = lambda *_: None,
    stopping: Callable[[], bool] = lambda: False,
) -> dict[str, int]:
    """Read files again, one by one. `ask` gets the ones that need an answer first."""
    counts = {"reprocessed": 0, "failed": 0}
    for number, file_hash in enumerate(file_hashes):
        file = store.get_source_file(conn, file_hash)
        if stopping():
            break
        if file is None:
            continue
        progress(number, len(file_hashes), Path(file["relative_path"]).name)
        try:
            reprocess(conn, paths, file_hash)
            counts["reprocessed"] += 1
        except NeedsAnswers:
            ask(file_hash, paths.raw / file["relative_path"])
            counts["failed"] += 1
        except (ParseError, NotPossible):
            counts["failed"] += 1
    return counts


def removal_effect(conn: sqlite3.Connection, file_hash: str) -> Removal:
    statement_file(conn, file_hash)
    return linking.removal_effect(conn, file_hash)


def remove(conn: sqlite3.Connection, paths: Paths, file_hash: str) -> list[Path]:
    """Take a statement out of the ledger. Every copy of its file moves to the removed folder.

    The files move first. If the app stops right after that, the statement is still listed and
    can be removed again. The other way round, the next scan would bring it back.
    """
    file = statement_file(conn, file_hash)
    # A copy can have another name, or be in another folder than the ledger says.
    copies = {path for path, *_ in discover_source_files(paths) if hash_file(path) == file_hash}
    known = paths.raw / file["relative_path"]
    if known.is_file():
        copies.add(known)
    moved: dict[Path, Path] = {}
    try:
        for path in sorted(copies):
            paths.removed.mkdir(parents=True, exist_ok=True)
            target = free_path(paths.removed, path.name)
            os.replace(path, target)
            moved[path] = target
        with store.transaction(conn):
            linking.remove_statement(conn, file_hash)
    except BaseException:
        for path, target in moved.items():
            os.replace(target, path)
        raise
    return list(moved.values())
