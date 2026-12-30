"""Copy statement files from the drop folder into the raw folder, sorted by account.

This is how the CLI adds files. The app uses the same detection, but keeps files in its inbox
until they are imported. Files are copied, not moved, so the drop folder keeps an archive.
"""

from __future__ import annotations

import logging
import os
import shutil
import sqlite3
from collections import defaultdict
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path

from ledgerlift import store
from ledgerlift.accounts import Account, create_account, first_person, learn_numbers
from ledgerlift.config import SUPPORTED_SOURCES
from ledgerlift.detection import UNSUPPORTED, Covered, Detected, covered_by, detect, find_accounts, is_covered
from ledgerlift.hashing import hash_file
from ledgerlift.linking import is_export, saved_statement
from ledgerlift.paths import Paths, free_path
from ledgerlift.pipeline import discover_source_files

logger = logging.getLogger(__name__)


@dataclass
class IntakeResult:
    source: Path
    destination: Path | None = None  # set if the file was copied, or would be
    reason: str = ""  # why it wasn't
    unfinished: bool = False  # the ledger lacks it, and the user hasn't decided that
    note: str = ""  # something to tell the user about a file that was copied


# The statements copied by intake that no command has read into the ledger yet, by account.
Waiting = dict[tuple[str, str], list[Covered]]


def _waiting(conn: sqlite3.Connection, paths: Paths) -> Waiting:
    waiting: Waiting = defaultdict(list)
    if not paths.raw.is_dir():
        return waiting
    for path, institution, account, _ in discover_source_files(paths):
        if not is_export(path.name) and saved_statement(conn, file_hash := hash_file(path)) is None:
            detected = detect(path, file_hash)
            waiting[institution, account] += [covered_by(read, detected.numbers) for read in detected.reads.values()]
    return waiting


def _prompt_for_destination(filename: str) -> tuple[str, str, int] | None:
    """Interactively ask the user where a file should go. Returns None to skip."""
    import click

    click.echo(f"\n  Cannot auto-detect destination for: {filename}")

    institutions = list(SUPPORTED_SOURCES.keys())
    inst_display = ", ".join(institutions)
    institution = click.prompt(
        f"    Institution ({inst_display}, or new name)",
        default=institutions[0] if len(institutions) == 1 else None,
    ).strip().lower()

    if not institution:
        return None

    accounts = SUPPORTED_SOURCES.get(institution, [])
    if accounts:
        acct_display = ", ".join(accounts)
        account = click.prompt(
            f"    Account ({acct_display}, or new name)",
            default=accounts[0] if len(accounts) == 1 else None,
        ).strip().lower()
    else:
        account = click.prompt("    Account name").strip().lower()

    if not account:
        return None

    year_str = click.prompt("    Statement year (YYYY)")
    try:
        year = int(year_str)
    except ValueError:
        click.echo(f"    Invalid year: {year_str}, skipping")
        return None

    if not (2000 <= year <= 2099):
        click.echo(f"    Year out of range: {year}, skipping")
        return None

    return institution, account, year


def _prompt_for_account(filename: str, detected: Detected, possible: list[Account]) -> Account | str | None:
    """Ask which account a file belongs to. A statement type means a new account of that type."""
    import click

    choices: list[Account | str] = [*possible, *detected.reads]
    number = "".join(f" ••{number}" for number in detected.numbers)
    click.echo(f"\n  Which account is {filename}{number}?")
    for position, choice in enumerate(choices, 1):
        name = choice.label if isinstance(choice, Account) else f"A new account ({choice})"
        click.echo(f"    {position}. {name}")
    answer = click.prompt("    Number, or 0 to skip", type=click.IntRange(0, len(choices)), default=0)
    return choices[answer - 1] if answer else None


def _plan(
    conn: sqlite3.Connection, paths: Paths, path: Path, interactive: bool, waiting: Waiting
) -> IntakeResult:
    import click

    file_hash, note = hash_file(path), ""
    if store.get_source_file(conn, file_hash) is not None:
        return IntakeResult(path, reason="Already in your ledger")
    if store.was_removed(conn, file_hash):
        if not (interactive and click.confirm(f"\n  You removed {path.name} from your ledger. Add it again?")):
            return IntakeResult(path, reason="You removed this statement. To add it again, use the app")

    detected = detect(path, file_hash)
    if not detected.reads:
        if not interactive:
            return IntakeResult(path, reason=detected.reason or UNSUPPORTED, unfinished=True)
        if detected.supported:
            click.echo(f"\n  {path.name}: {detected.reason}")
        manual = _prompt_for_destination(path.name)
        if manual is None:
            return IntakeResult(path, reason="Unrecognized file, skipped")
        institution, name, year = manual
    else:
        account, possible = find_accounts(conn, list(detected.reads), detected.numbers)
        if account is None and (possible or len(detected.reads) > 1):
            choice = _prompt_for_account(path.name, detected, possible) if interactive else None
            if choice is None:
                return IntakeResult(
                    path,
                    reason="It isn't clear which account this is. Add it in the app, or run `ledgerlift intake`",
                    unfinished=not interactive,
                )
            account = choice if isinstance(choice, Account) else create_account(
                conn, first_person(conn), choice, None, detected.numbers
            )
        elif account is None:
            account = create_account(
                conn, first_person(conn), next(iter(detected.reads)), None, detected.numbers
            )
        read = detected.reads[account.statement_type]
        days = covered_by(read, detected.numbers)
        if not is_export(path.name) and (
            is_covered(conn, file_hash, account.id, days)
            or any(days.overlaps(other) for other in waiting[account.institution, account.short_name])
        ):
            anyway = False
            if interactive:
                click.echo(f"\n  {path.name}: you already have a statement covering these dates.")
                anyway = click.confirm("    Import it anyway?", default=False)
            if not anyway:
                return IntakeResult(
                    path,
                    reason="You already have a statement covering these dates. To add it too, use the app",
                    unfinished=not interactive,
                )
        waiting[account.institution, account.short_name].append(days)
        if new := learn_numbers(conn, account.id, detected.numbers):
            note = f"its account number ends in {' and '.join(new)}, new for {account.label}"
        institution, name = account.institution, account.short_name
        year = read.parsed.metadata.statement_end_date.year

    destination = paths.raw / institution / name / str(year) / path.name
    if destination.exists() and hash_file(destination) == file_hash:
        return IntakeResult(path, reason="Already exists at destination")
    return IntakeResult(path, free_path(destination.parent, destination.name), note=note)


def run_intake(
    conn: sqlite3.Connection,
    paths: Paths,
    dry_run: bool = False,
    interactive: bool = True,
) -> list[IntakeResult]:
    """Copy the files in the drop folder into the raw directory structure.

    Each file is finished before the next, so stopping halfway leaves nothing behind that
    lacks its account.
    """
    if not paths.statements.exists():
        logger.warning("Statements directory does not exist: %s", paths.statements)
        return []
    files = sorted(
        path for path in paths.statements.iterdir()
        if path.is_file() and path.suffix.lower() in (".pdf", ".csv")
    )
    results = []
    waiting = _waiting(conn, paths) if files else defaultdict(list)
    with store.transaction(conn, keep=False) if dry_run else nullcontext():
        for path in files:
            with nullcontext() if dry_run else store.transaction(conn):
                result = _plan(conn, paths, path, interactive, waiting)
            results.append(result)
            if result.destination is None:
                continue
            if dry_run:
                logger.info("Would copy: %s -> %s", path, result.destination)
                continue
            result.destination.parent.mkdir(parents=True, exist_ok=True)
            partial = result.destination.with_name(result.destination.name + ".partial")
            shutil.copy2(path, partial)
            os.replace(partial, result.destination)
            logger.info("Copied: %s -> %s", path.name, result.destination)
    return results
