"""Core pipeline orchestration: scan, parse, enrich, export."""

from __future__ import annotations

import logging
import sqlite3
import tempfile
from collections import Counter
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import TYPE_CHECKING

from ledgerlift.accounts import (
    Account,
    account_of_folder,
    accounts_by_id,
    find_account,
    learn_numbers,
    list_people,
    only_person,
    statement_type_of,
)
from ledgerlift.exporters import (
    deduplicate_transactions,
    export_csv,
    export_json,
    sort_transactions,
)
from ledgerlift.hashing import hash_file
from ledgerlift.linking import NeedsAnswers, save_statement, saved_statement
from ledgerlift.models import CanonicalTransaction, ParsedStatement, ParseStatus
from ledgerlift.normalize import is_understood
from ledgerlift.parsers import STATEMENT_TYPES, get_parser
from ledgerlift.parsers.base import ParseError
from ledgerlift.paths import Paths
from ledgerlift.validation import check_parsed_statement
from ledgerlift import store as _store

if TYPE_CHECKING:
    from ledgerlift.enrich.transfers import Household

logger = logging.getLogger(__name__)


SUPPORTED_EXTENSIONS = (".pdf", ".csv")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _txn_to_row(txn: CanonicalTransaction, file_hash: str, statement_id: str) -> dict:
    return {
        "transaction_id": txn.transaction_id,
        "source_file_hash": file_hash,
        "statement_id": statement_id,
        "account_id": txn.account_id,
        "account_type": txn.account_type,
        "statement_start_date": txn.statement_start_date.isoformat() if txn.statement_start_date else None,
        "statement_end_date": txn.statement_end_date.isoformat() if txn.statement_end_date else None,
        "transaction_date": txn.transaction_date.isoformat(),
        "posted_date": txn.posted_date.isoformat() if txn.posted_date else None,
        "description_raw": txn.description_raw,
        "description_normalized": txn.description_normalized,
        "amount": float(txn.amount),
        "currency": txn.currency,
        "direction": txn.direction.value,
        "transaction_type": txn.transaction_type.value,
        "category_raw": txn.category_raw,
        "category_normalized": txn.category_normalized,
        "subcategory_normalized": txn.subcategory_normalized,
        "merchant_normalized": txn.merchant_normalized,
        "merchant_confidence": txn.merchant_confidence,
        "merchant_rule_id": txn.merchant_rule_id,
        "category_confidence": txn.category_confidence,
        "category_rule_id": txn.category_rule_id,
        "reference_number": txn.reference_number,
        "is_transfer_candidate": 1 if txn.is_transfer_candidate else 0,
        "is_internal_payment_candidate": 1 if txn.is_internal_payment_candidate else 0,
        "transfer_pair_id": txn.transfer_pair_id,
        "transfer_match_confidence": txn.transfer_match_confidence,
        "parser_name": txn.parser_name,
        "parser_version": txn.parser_version,
        "import_timestamp": txn.import_timestamp.isoformat(),
        "enriched_at": txn.enriched_at.isoformat() if txn.enriched_at else None,
    }


def _row_to_txn(row: sqlite3.Row) -> CanonicalTransaction:
    from datetime import date
    from ledgerlift.models import Direction, TransactionType

    def _parse_date(val: str | None):
        return date.fromisoformat(val) if val else None

    def _parse_dt(val: str | None):
        return datetime.fromisoformat(val) if val else None

    return CanonicalTransaction(
        transaction_id=row["transaction_id"],
        source_file_hash=row["source_file_hash"],
        source_file_path=row["source_file_hash"],
        account_id=row["account_id"],
        account_type=row["account_type"],
        statement_start_date=_parse_date(row["statement_start_date"]),
        statement_end_date=_parse_date(row["statement_end_date"]),
        transaction_date=date.fromisoformat(row["transaction_date"]),
        posted_date=_parse_date(row["posted_date"]),
        description_raw=row["description_raw"],
        description_normalized=row["description_normalized"],
        amount=Decimal(str(row["amount"])),
        currency=row["currency"],
        direction=Direction(row["direction"]),
        transaction_type=TransactionType(row["transaction_type"]),
        category_raw=row["category_raw"],
        category_normalized=row["category_normalized"],
        subcategory_normalized=row["subcategory_normalized"],
        merchant_normalized=row["merchant_normalized"],
        merchant_confidence=row["merchant_confidence"],
        merchant_rule_id=row["merchant_rule_id"],
        category_confidence=row["category_confidence"],
        category_rule_id=row["category_rule_id"],
        reference_number=row["reference_number"],
        is_transfer_candidate=bool(row["is_transfer_candidate"]),
        is_internal_payment_candidate=bool(row["is_internal_payment_candidate"]),
        transfer_pair_id=row["transfer_pair_id"],
        transfer_match_confidence=row["transfer_match_confidence"],
        parser_name=row["parser_name"],
        parser_version=row["parser_version"],
        import_timestamp=_parse_dt(row["import_timestamp"]) or datetime.now(timezone.utc),
        enriched_at=_parse_dt(row["enriched_at"]),
    )


def discover_source_files(
    paths: Paths,
    institution: str | None = None,
    account: tuple[str, str] | None = None,
    year: int | None = None,
) -> list[tuple[Path, str, str, int | None]]:
    """Discover source files (PDFs and CSVs) under the raw folder.

    `account` is an institution and short name. Returns list of (path, institution, short name, year).
    """
    files: list[tuple[Path, str, str, int | None]] = []

    raw_dir = paths.raw
    if institution:
        raw_dir = raw_dir / institution

    if not raw_dir.exists():
        logger.warning("Raw directory does not exist: %s", raw_dir)
        return files

    all_files = sorted(
        f for f in raw_dir.rglob("*") if f.suffix.lower() in SUPPORTED_EXTENSIONS
    )
    for file_path in all_files:
        try:
            rel = file_path.relative_to(paths.raw)
            parts = rel.parts
            if len(parts) < 3:
                logger.warning("Unexpected path structure: %s", file_path)
                continue
            inst = parts[0]
            acct = parts[1]
            yr = None
            if len(parts) >= 4:
                try:
                    yr = int(parts[2])
                except ValueError:
                    pass
        except ValueError:
            logger.warning("File not under raw dir: %s", file_path)
            continue

        if institution and inst != institution:
            continue
        if account and (inst, acct) != account:
            continue
        if year and yr != year:
            continue

        files.append((file_path, inst, acct, yr))

    return files


def _saved_account(conn: sqlite3.Connection, file_hash: str) -> Account | None:
    file = _store.get_source_file(conn, file_hash)
    return find_account(conn, file["account_id"]) if file and saved_statement(conn, file_hash) else None


def account_of_file(conn: sqlite3.Connection, file_hash: str, institution: str, short_name: str) -> Account | None:
    """The account of a file in raw/<institution>/<short name>.

    A saved file stays in its account, whichever folder it is in. There is none if several people
    use the ledger and nobody said whose the folder is.
    """
    saved = _saved_account(conn, file_hash)
    if saved is not None:
        return saved
    with conn:
        return account_of_folder(conn, institution, short_name)


def scan(
    conn: sqlite3.Connection,
    paths: Paths,
    institution: str | None = None,
    account: tuple[str, str] | None = None,
    year: int | None = None,
) -> dict[str, int]:
    """Scan for source files and register them in the store.

    Returns counts of new, existing, total files, and of those left out because their folder has
    no account.
    """
    paths.ensure_dirs()
    files = discover_source_files(paths, institution, account, year)
    counts = {"new": 0, "existing": 0, "total": len(files), "left_out": 0}

    for file_path, inst, acct, yr in files:
        file_hash = hash_file(file_path)
        relative_path = file_path.relative_to(paths.raw).as_posix()

        existing = _store.get_source_file(conn, file_hash)
        if existing is not None:
            counts["existing"] += 1
        elif (owned := account_of_file(conn, file_hash, inst, acct)) is not None:
            _store.upsert_source_file(conn, file_hash, relative_path, owned.id)
            counts["new"] += 1
        else:
            counts["left_out"] += 1

    logger.info(
        "Scan complete: %d total, %d new, %d existing",
        counts["total"],
        counts["new"],
        counts["existing"],
    )
    return counts


def folders_without_account(conn: sqlite3.Connection, paths: Paths) -> dict[str, int]:
    """The folders in raw/ whose files are left out, such as amex/credit-2, with how many those are."""
    left_out: Counter[str] = Counter()
    if only_person(conn) is None and paths.raw.is_dir():
        for path, institution, short_name, _ in discover_source_files(paths):
            if account_of_file(conn, hash_file(path), institution, short_name) is None:
                left_out[f"{institution}/{short_name}"] += 1
    return dict(left_out)


def _needs_parsing(conn: sqlite3.Connection, file_hash: str, parser, force: bool) -> bool:
    existing = _store.get_source_file(conn, file_hash)
    if force or existing is None or existing["parse_status"] != ParseStatus.PARSED.value:
        return True
    statement = saved_statement(conn, file_hash)
    return statement is None or (statement["parser_name"], statement["parser_version"]) != (parser.name, parser.version)


@dataclass(frozen=True)
class ReadStatement:
    """A file that was read completely."""

    parsed: ParsedStatement
    warnings: list[str]


# What parsers say when they can't start, and what it means to the person who added the file.
_PLAIN_REASONS = {
    "Failed to extract text": "This PDF can't be opened. It may be damaged or protected with a password.",
    "No text extracted": "This PDF has no text in it. It may be a scan or a photo.",
    "Failed to read": "This file can't be read as text.",
    "Missing expected columns": (
        "Some columns are missing. Download the file again with all transaction details included."
    ),
    "No data rows": "This file has no transactions.",
}


def _plain_reason(error: ParseError) -> str:
    text = str(error)
    return next((plain for start, plain in _PLAIN_REASONS.items() if text.startswith(start)), text)


def read_statement(path: Path, file_hash: str, statement_type: str) -> ReadStatement:
    """Read a file and check that nothing is missing. Raises ParseError."""
    try:
        parsed = get_parser(statement_type).parse(path, file_hash)
    except ParseError as exc:
        raise ParseError(_plain_reason(exc)) from exc
    except Exception as exc:
        raise ParseError(f"Something went wrong while reading this file: {exc}") from exc
    validation = check_parsed_statement(parsed)
    if validation.errors:
        raise ParseError("; ".join(validation.errors))
    if not is_understood(parsed):
        raise ParseError("Some transactions in this file couldn't be understood.")
    return ReadStatement(parsed, list(dict.fromkeys(parsed.warnings + validation.warnings)))


def save_file(
    conn: sqlite3.Connection,
    paths: Paths,
    file_path: Path,
    account: Account,
    answers: Mapping[str, str] | None = None,
) -> ReadStatement:
    """Read a file in the raw folder and save it as one of this account.

    Raises ParseError or NeedsAnswers if that isn't possible. The file then keeps what it had
    before, and its record says why.
    """
    file_hash = hash_file(file_path)
    _store.upsert_source_file(conn, file_hash, file_path.relative_to(paths.raw).as_posix(), account.id)
    try:
        statement_type = statement_type_of(account)
        if statement_type is None:
            raise ParseError(f"No parser available for {account.slug}")
        read = read_statement(file_path, file_hash, statement_type)
        with _store.transaction(conn):
            found = read.parsed.metadata.account_number_last4
            new = learn_numbers(
                conn, account.id, STATEMENT_TYPES[statement_type].numbers(file_path.name, found)
            )
            save_statement(conn, file_hash, read.parsed, account, _now_iso(), answers)
        if new:
            numbers = " and ".join(new)
            logger.info("%s: its account number ends in %s, new for %s", file_path.name, numbers, account.slug)
        return read
    except Exception as exc:
        known = isinstance(exc, (ParseError, NeedsAnswers))
        if not known:
            logger.debug("Saving %s failed", file_path.name, exc_info=True)
        message = str(exc) if known else f"Storage error: {exc}"
        with conn:
            conn.execute(
                "UPDATE source_files SET account_id = ? WHERE file_hash = ?", (account.id, file_hash)
            )
        _store.mark_source_file_failed(conn, file_hash, message, _now_iso())
        if known:
            raise
        raise ParseError(message) from exc


def parse_file(
    conn: sqlite3.Connection,
    paths: Paths,
    file_path: Path,
    institution: str,
    short_name: str,
    force: bool = False,
    warning_messages: list[str] | None = None,
) -> bool:
    """Parse a single source file. Returns True if parsing succeeded.

    `institution` and `short_name` say where a new file belongs.
    """
    file_hash = hash_file(file_path)
    account = account_of_file(conn, file_hash, institution, short_name)
    if account is None:
        logger.error("Not saved: %s: %s/%s isn't an account yet", file_path.name, institution, short_name)
        return False
    statement_type = statement_type_of(account)
    if statement_type and not _needs_parsing(conn, file_hash, get_parser(statement_type), force):
        logger.info("Skipping already parsed file: %s", file_path.name)
        return True
    try:
        read = save_file(conn, paths, file_path, account)
    except (ParseError, NeedsAnswers) as exc:
        logger.error("Not saved: %s: %s", file_path.name, exc)
        return False
    for warning in read.warnings:
        logger.warning("Validation: %s — %s", file_path.name, warning)
    if warning_messages is not None:
        warning_messages.extend(read.warnings)
    logger.info("Successfully parsed %s: %d transactions", file_path.name, len(read.parsed.raw_transactions))
    return True


def parse_all(
    conn: sqlite3.Connection,
    paths: Paths,
    institution: str | None = None,
    account: tuple[str, str] | None = None,
    year: int | None = None,
    force: bool = False,
) -> dict[str, int]:
    """Parse all source files that need parsing. A file that fails doesn't stop the others."""
    paths.ensure_dirs()
    files = []
    left_out = 0  # nobody said yet whose their folder is
    for path, inst, acct, _ in discover_source_files(paths, year=year):
        file_hash = hash_file(path)
        if saved := _saved_account(conn, file_hash):
            inst, acct = saved.institution, saved.short_name
        if institution in (None, inst) and account in (None, (inst, acct)):
            if account_of_file(conn, file_hash, inst, acct) is None:
                left_out += 1
            else:
                files.append((path, file_hash, inst, acct))
    counts = {
        "parsed": 0, "skipped": 0, "failed": 0, "warnings": 0, "total": len(files), "left_out": left_out,
    }

    for file_path, file_hash, inst, acct in files:
        statement_type = statement_type_of(account_of_file(conn, file_hash, inst, acct))
        if statement_type and not _needs_parsing(conn, file_hash, get_parser(statement_type), force):
            counts["skipped"] += 1
            continue

        warnings: list[str] = []
        success = parse_file(conn, paths, file_path, inst, acct, force=force, warning_messages=warnings)
        counts["warnings"] += len(warnings)
        if success:
            counts["parsed"] += 1
        else:
            counts["failed"] += 1

    logger.info(
        "Parse complete: %d parsed, %d skipped, %d failed out of %d total",
        counts["parsed"], counts["skipped"], counts["failed"], counts["total"],
    )
    return counts


def enrich_all(
    conn: sqlite3.Connection,
    paths: Paths,
    institution: str | None = None,
    account: tuple[str, str] | None = None,
    force: bool = False,
    enable_fuzzy: bool = True,
    before_file: Callable[[], None] = lambda: None,
) -> dict[str, int]:
    """Apply merchant and category rules to the saved transactions.

    Files that already have the current rules are skipped unless `force` is set. An
    exception from `before_file` stops the run, and the next one starts over.
    """
    from ledgerlift.enrich.engine import RuleEngine

    paths.ensure_dirs()
    rules_state = _store.read_rules_state(conn)
    every_file = force or _store.rules_pending(conn)
    engine = RuleEngine.from_db(conn, enable_fuzzy=enable_fuzzy)

    counts = {
        "files": 0, "skipped": 0, "total": 0,
        "resolved_merchants": 0, "unresolved_merchants": 0,
        "resolved_categories": 0, "unresolved_categories": 0,
    }

    for sf in _store.list_enrichable_files(conn):
        if institution and sf["institution"] != institution:
            continue
        if account and (sf["institution"], sf["short_name"]) != account:
            continue

        if not every_file and sf["enrich_status"] == "enriched":
            counts["skipped"] += 1
            continue

        before_file()
        file_hash = sf["file_hash"]
        txn_rows = _store.list_transactions(conn, source_file_hash=file_hash)

        enriched_txns = []
        resolved_merchants = 0
        unresolved_merchants = 0
        resolved_categories = 0
        unresolved_categories = 0

        for row in txn_rows:
            txn = _row_to_txn(row)
            enriched = engine.enrich(txn)
            enriched_txns.append(enriched)

            if enriched.merchant_rule_id:
                resolved_merchants += 1
            else:
                unresolved_merchants += 1

            if enriched.category_rule_id and enriched.category_normalized != "Uncategorized":
                resolved_categories += 1
            else:
                unresolved_categories += 1

        now = _now_iso()
        for etxn in enriched_txns:
            updates = {
                "merchant_normalized": etxn.merchant_normalized,
                "merchant_confidence": etxn.merchant_confidence,
                "merchant_rule_id": etxn.merchant_rule_id,
                "category_normalized": etxn.category_normalized,
                "category_confidence": etxn.category_confidence,
                "category_rule_id": etxn.category_rule_id,
                "subcategory_normalized": etxn.subcategory_normalized,
                "is_transfer_candidate": 1 if etxn.is_transfer_candidate else 0,
                "is_internal_payment_candidate": 1 if etxn.is_internal_payment_candidate else 0,
                "enriched_at": etxn.enriched_at.isoformat() if etxn.enriched_at else now,
            }
            _store.update_transaction_enrichment(conn, etxn.transaction_id, updates)
        _store.mark_transfers_pending(conn)
        conn.commit()

        _store.mark_source_file_enriched(
            conn, file_hash,
            len(enriched_txns), unresolved_merchants, unresolved_categories, now,
        )

        counts["files"] += 1
        counts["total"] += len(enriched_txns)
        counts["resolved_merchants"] += resolved_merchants
        counts["unresolved_merchants"] += unresolved_merchants
        counts["resolved_categories"] += resolved_categories
        counts["unresolved_categories"] += unresolved_categories

    if not (institution or account or counts["skipped"]):
        _store.record_enrichment(conn, rules_state, _now_iso())

    _store._auto_export_vault(conn, paths)

    logger.info(
        "Enrichment complete: %d files, %d transactions, %d unresolved merchants, "
        "%d unresolved categories",
        counts["files"], counts["total"],
        counts["unresolved_merchants"], counts["unresolved_categories"],
    )
    return counts


def transfer_household(conn: sqlite3.Connection) -> Household:
    """What transfers between people are matched by. With one person, only their own answers count."""
    from ledgerlift.enrich.transfers import Household

    answers = {
        (first, second): bool(is_transfer)
        for first, second, is_transfer in conn.execute("SELECT first_id, second_id, is_transfer FROM transfer_answers")
    }
    if only_person(conn) is not None:
        return Household(answers=answers)
    names: dict[int, tuple[str, ...]] = {}
    for person_id, name in conn.execute("SELECT person_id, name FROM person_statement_names ORDER BY rowid"):
        names[person_id] = (*names.get(person_id, ()), name)
    return Household(
        {account_id: account.owner_id for account_id, account in accounts_by_id(conn).items()}, names, answers
    )


def run_transfer_matching(conn: sqlite3.Connection) -> dict[str, int]:
    """Match transfer pairs across all transactions and write results back to DB."""
    from ledgerlift.enrich.transfers import match_transfer_pairs

    unpaired = {"transfer_pair_id": None, "transfer_match_confidence": None}
    all_txns = [_row_to_txn(row).model_copy(update=unpaired) for row in _store.list_transactions(conn)]
    matched = match_transfer_pairs(all_txns, household=transfer_household(conn))

    pair_updates: dict[str, tuple[str, float]] = {}
    for txn in matched:
        if txn.transfer_pair_id:
            pair_updates[txn.transaction_id] = (txn.transfer_pair_id, txn.transfer_match_confidence or 0.0)

    _store.replace_transfer_pairs(conn, pair_updates)

    pairs_found = len({v[0] for v in pair_updates.values()})
    logger.info("Transfer matching: %d pairs found", pairs_found)
    return {"pairs": pairs_found, "transactions_paired": len(pair_updates)}


def refresh(
    conn: sqlite3.Connection, paths: Paths, before_file: Callable[[], None] = lambda: None
) -> None:
    """Bring categories and transfer pairs up to date with the current rules."""
    enrich_all(conn, paths, before_file=before_file)
    run_transfer_matching(conn)


def refresh_people(conn: sqlite3.Connection, paths: Paths) -> None:
    """Bring what depends on people and owners up to date. Categories don't."""
    run_transfer_matching(conn)
    _store._auto_export_vault(conn, paths)


def export_content(
    conn: sqlite3.Connection, scope: tuple[int, ...] | None, kind: str, net: bool = False
) -> bytes:
    """The transactions of some accounts, or of all with None, as one "csv" or "json" file.

    For all accounts it has the same content as `export` writes.
    """
    from ledgerlift.enrich.transfers import filter_net_transactions

    known, people = accounts_by_id(conn), list_people(conn)
    txns = deduplicate_transactions([_row_to_txn(row) for row in _store.list_transactions(conn)])
    txns = sort_transactions(txns, known)
    household_pairs: set[str] = set()
    if scope is not None:
        household_pairs = {txn.transfer_pair_id for txn in txns if txn.account_id not in scope} - {None}
        txns = [txn for txn in txns if txn.account_id in scope]
    if net:  # leaves the household's transfers in, because only one side is here
        txns = filter_net_transactions(txns)
    write = export_json if kind == "json" else export_csv
    with tempfile.TemporaryDirectory(prefix="ledgerlift-") as folder:
        return write(txns, Path(folder) / f"transactions.{kind}", known, people, household_pairs).read_bytes()


def export(
    conn: sqlite3.Connection,
    paths: Paths,
    net: bool = False,
) -> dict[str, int]:
    """Export all transactions from the store to CSV and JSON.

    If net=True, also exports versions excluding both sides of matched transfer pairs.
    """
    from ledgerlift.enrich.transfers import filter_net_transactions

    known, people = accounts_by_id(conn), list_people(conn)
    all_rows = _store.list_transactions(conn)
    all_txns = [_row_to_txn(row) for row in all_rows]

    before_count = len(all_txns)
    all_txns = deduplicate_transactions(all_txns)
    deduped_count = before_count - len(all_txns)

    all_txns = sort_transactions(all_txns, known)

    csv_path = export_csv(all_txns, paths.exports / "canonical_transactions.csv", known, people)
    json_path = export_json(all_txns, paths.exports / "canonical_transactions.json", known, people)

    result = {
        "exported": len(all_txns),
        "deduplicated": deduped_count,
    }

    if net:
        net_txns = filter_net_transactions(all_txns)
        export_csv(net_txns, paths.exports / "canonical_transactions_net.csv", known, people)
        export_json(net_txns, paths.exports / "canonical_transactions_net.json", known, people)
        result["net_exported"] = len(net_txns)
        result["transfers_eliminated"] = len(all_txns) - len(net_txns)
        logger.info(
            "Net export: %d transactions (eliminated %d transfers)",
            len(net_txns), result["transfers_eliminated"],
        )

    logger.info(
        "Export complete: %d transactions (%d deduplicated), CSV: %s, JSON: %s",
        len(all_txns), deduped_count, csv_path, json_path,
    )
    return result
