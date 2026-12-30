"""Copy statement files from the drop folder into the raw folder, sorted by account.

This is how the CLI adds files. The app uses the same detection, but keeps files in its inbox
until they are imported. Files are copied, not moved, so the drop folder keeps an archive.
"""

from __future__ import annotations

import logging
import os
import shutil
import sqlite3
import sys
from collections import defaultdict
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path

from ledgerlift import store
from ledgerlift.accounts import (
    Account,
    AccountError,
    Owner,
    account_of_folder,
    add_named_account,
    create_account,
    learn_numbers,
    list_people,
    only_person,
    owner_name,
)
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


def _choose[T](question: str, choices: list[tuple[str, T]]) -> T | None:
    import click

    click.echo(f"\n  {question}")
    for position, (name, _) in enumerate(choices, 1):
        click.echo(f"    {position}. {name}")
    answer = click.prompt("    Number, or 0 to skip", type=click.IntRange(0, len(choices)), default=0)
    return choices[answer - 1][1] if answer else None


def _owners(conn: sqlite3.Connection) -> list[tuple[str, Owner]]:
    """Everyone who can own an account, with their names."""
    people = list_people(conn)
    shared = [] if len(people) == 1 else [None]
    return [(owner_name(people, owner_id), Owner(owner_id)) for owner_id in [*people, *shared]]


def _prompt_for_account(
    conn: sqlite3.Connection, filename: str, detected: Detected, possible: list[Account]
) -> Account | tuple[str, Owner] | None:
    """Ask which account a file belongs to. A statement type and an owner mean a new account."""
    owners = _owners(conn)
    number = "".join(f" ••{number}" for number in detected.numbers)
    if len(owners) == 1:
        [(_, person)] = owners
        return _choose(f"Which account is {filename}{number}?", [
            *((account.label, account) for account in possible),
            *((f"A new account ({kind})", (kind, person)) for kind in detected.reads),
        ])
    choices: list[tuple[str, Account | tuple[str, Owner]]] = []
    for name, owner in owners:
        choices += [(f"{name}: {account.label}", account) for account in possible if account.owner_id == owner.id]
        choices += [(f"{name}: A new account ({kind})", (kind, owner)) for kind in detected.reads]
    return _choose(f"Whose is {filename}{number}?", choices)


def _add_folder(conn: sqlite3.Connection, filename: str, institution: str, short_name: str, owner: Owner | None) -> bool:
    """Make sure that the folder of a file belongs to someone. Returns whether it does."""
    if account_of_folder(conn, institution, short_name) is not None:
        return True
    owner = owner or _choose(f"Whose is {filename}?", _owners(conn))
    if owner is None:
        return False
    try:
        add_named_account(conn, owner.id, f"{institution}/{short_name}")
    except AccountError as exc:
        logger.error("%s: %s", filename, exc)
        return False
    return True


def _plan(
    conn: sqlite3.Connection, paths: Paths, path: Path, interactive: bool, waiting: Waiting, owner: Owner | None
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
        if not _add_folder(conn, path.name, institution, name, owner):
            return IntakeResult(path, reason="Nobody has this account, skipped")
    else:
        found = find_accounts(conn, list(detected.reads), detected.numbers, owner)
        account, people = found.account, list_people(conn)
        if account is None and found.new_for is not None:
            account = create_account(conn, found.new_for.id, next(iter(detected.reads)), None, detected.numbers)
        elif account is None:
            choice = _prompt_for_account(conn, path.name, detected, found.possible) if interactive else None
            if choice is None:
                unclear = (
                    "It isn't clear which account this is. Add it in the app, or run `ledgerlift intake`"
                    if owner is not None or only_person(conn) is not None
                    else "It isn't clear whose this is. Add it in the app, or run `ledgerlift intake --person NAME`"
                )
                return IntakeResult(path, reason=unclear, unfinished=not interactive)
            if isinstance(choice, Account):
                account = choice
            else:
                kind, new_owner = choice
                account = create_account(conn, new_owner.id, kind, None, detected.numbers)
        elif found.by_number and owner is not None and owner.id != account.owner_id and len(people) > 1:
            note = f"its account number says that it belongs to {owner_name(people, account.owner_id)}, so it goes there"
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
            learned = f"its account number ends in {' and '.join(new)}, new for {account.label}"
            note = f"{note}. Also, {learned}" if note else learned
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
    owner: Owner | None = None,
) -> list[IntakeResult]:
    """Copy the files in the drop folder into the raw directory structure.

    `owner` is whose the files are, if the user said so. Without a terminal, nobody answers, so
    files that need it stay where they are.

    Each file is finished before the next, so stopping halfway leaves nothing behind that
    lacks its account.
    """
    import click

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
            try:
                with nullcontext() if dry_run else store.transaction(conn):
                    result = _plan(conn, paths, path, interactive, waiting, owner)
            except click.Abort:
                if sys.stdin.isatty():
                    raise
                interactive = False
                with nullcontext() if dry_run else store.transaction(conn):
                    result = _plan(conn, paths, path, interactive, waiting, owner)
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
