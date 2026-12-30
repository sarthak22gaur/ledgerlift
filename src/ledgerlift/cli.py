"""CLI entrypoint for LedgerLift."""

from __future__ import annotations

import logging
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

import click
import yaml
from dotenv import load_dotenv

from ledgerlift.paths import Paths, resolve_paths, running_checkout

# Only a checkout has a .env of its own. Searching for one from an installed copy could
# find an unrelated file and open the wrong ledger.
_checkout = running_checkout()
if _checkout is not None:
    load_dotenv(_checkout / ".env")

from ledgerlift import __version__
from ledgerlift.accounts import AccountError, Owner, accounts_by_id, split_slug
from ledgerlift.config import LOG_DATE_FORMAT, LOG_FORMAT, LOG_NAME
from ledgerlift.migrations import SchemaError, check_version, needs_upgrade
from ledgerlift.store import get_connection, init_db
from ledgerlift.writer_lock import LedgerInUseError, writer_lock

if TYPE_CHECKING:
    from ledgerlift.intake import IntakeResult


def setup_logging(paths: Paths, verbose: bool = False, quiet: bool = False) -> None:
    """Configure logging to both console and file."""
    paths.ensure_dirs()
    if verbose:
        level = logging.DEBUG
    elif quiet:
        level = logging.WARNING
    else:
        level = logging.INFO

    root_logger = logging.getLogger("ledgerlift")
    root_logger.setLevel(logging.DEBUG)

    console = logging.StreamHandler(sys.stderr)
    console.setLevel(level)
    console.setFormatter(logging.Formatter(LOG_FORMAT, LOG_DATE_FORMAT))
    root_logger.addHandler(console)

    log_file = paths.logs / LOG_NAME
    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(logging.Formatter(LOG_FORMAT, LOG_DATE_FORMAT))
    root_logger.addHandler(file_handler)


class _AccountName(click.ParamType):
    name = "bank/account"

    def convert(self, value: str, param: click.Parameter | None, ctx: click.Context | None) -> tuple[str, str]:
        try:
            return split_slug(value) if isinstance(value, str) else value
        except AccountError as exc:
            self.fail(str(exc), param, ctx)


_ACCOUNT_OPTION = click.option(
    "--account", "-a", type=_AccountName(), default=None, help="Filter by account, such as chase/checking"
)


def _owner_options(command):
    """Let a command take --person NAME or --shared. `_chosen_owner` understands them."""
    for option in (
        click.option("--shared", is_flag=True, help="They are shared by the household"),
        click.option("--person", default=None, metavar="NAME", help="Whose they are"),
    ):
        command = option(command)
    return command


def _chosen_owner(conn: sqlite3.Connection, person: str | None, shared: bool) -> Owner | None:
    from ledgerlift.services.people import find_person

    if person is not None and shared:
        raise click.UsageError("Use either --person or --shared.")
    if person is None:
        return Owner(None) if shared else None
    with _account_errors():
        return Owner(find_person(conn, person))


def _view_options(command):
    """Let a command take --person NAME, --shared or both. `_chosen_view` understands them."""
    for option in (
        click.option("--shared", is_flag=True, help="Only the shared accounts. With --person, those too"),
        click.option("--person", default=None, metavar="NAME", help="Only this person's accounts"),
    ):
        command = option(command)
    return command


def _chosen_view(
    conn: sqlite3.Connection, person: str | None, shared: bool
) -> tuple[tuple[int, ...] | None, str]:
    """The accounts to show, or None for all, and what to add to the names of files about them."""
    from ledgerlift.services.people import find_person
    from ledgerlift.services.views import Everyone, Person, Shared, UnknownPerson, accounts_in, file_label

    with _account_errors():
        view = Person(find_person(conn, person), shared) if person is not None else Shared() if shared else Everyone()
        try:
            return accounts_in(conn, view), file_label(conn, view)
        except UnknownPerson as exc:
            raise click.ClickException("There is only one person, so nothing is shared.") from exc


@contextmanager
def _account_errors() -> Iterator[None]:
    """Show why something can't be done with people and accounts, without a traceback."""
    from ledgerlift.services import NotPossible

    try:
        yield
    except (NotPossible, AccountError) as exc:
        raise click.ClickException(str(exc)) from exc


@click.group(invoke_without_command=True)
@click.version_option(version=__version__)
@click.option("-v", "--verbose", is_flag=True, help="Enable verbose logging")
@click.option("-q", "--quiet", is_flag=True, help="Only show warnings and errors")
@click.pass_context
def cli(ctx: click.Context, verbose: bool, quiet: bool) -> None:
    """LedgerLift: Parse personal financial statements into a canonical ledger.

    Without a command, this opens the app in your browser.
    """
    from ledgerlift.backup import recover_interrupted_swap

    if hasattr(sys.stdout, "reconfigure"):
        # On Windows, output sent to a file or another command can lack characters we print.
        sys.stdout.reconfigure(errors="replace")
    paths = resolve_paths()
    try:
        recover_interrupted_swap(paths)  # before setup_logging creates folders
        # These two put another ledger in its place, and keep this one.
        if paths.db.exists() and ctx.invoked_subcommand not in ("restore", "adopt"):
            check_version(paths.db)
    except (LedgerInUseError, SchemaError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc
    except sqlite3.Error:
        pass  # opening it properly says what is wrong
    setup_logging(paths, verbose, quiet or ctx.invoked_subcommand in (None, "app"))
    ctx.obj = paths
    if ctx.invoked_subcommand is None:
        ctx.invoke(app)


@cli.command()
@click.option(
    "--port", type=click.IntRange(0, 65535), default=None,
    help="Port to use. Defaults to 8437, or the next free one. 0 picks any free one.",
)
@click.option("--no-browser", is_flag=True, help="Only start the app, without opening it.")
@click.pass_obj
def app(paths: Paths, port: int | None, no_browser: bool) -> None:
    """Open the app in your browser. It runs until you press Ctrl+C."""
    from ledgerlift.server import launch
    from ledgerlift.server.ui import NOT_BUILT, is_built

    if not is_built():
        if not no_browser:
            raise click.ClickException(NOT_BUILT)
        click.echo(f"{NOT_BUILT}\n\nStarting without it.", err=True)
    try:
        launch(paths, port, browser=not no_browser)
    except KeyboardInterrupt:  # Ctrl+C is how the app is closed
        pass
    except (LedgerInUseError, SchemaError, AccountError, yaml.YAMLError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc


def _reserve_ledger(paths: Paths) -> None:
    """Keep other writers out until this command ends, or stop if one is already running."""
    try:
        click.get_current_context().with_resource(writer_lock(paths.db))
    except LedgerInUseError as exc:
        raise click.ClickException(str(exc)) from exc


def _open_ledger(paths: Paths, write: bool = False) -> sqlite3.Connection:
    """Create or upgrade the database if needed, and connect to it.

    Pass write=True in every command that changes the ledger's contents. An upgrade changes the
    whole ledger, so then every command needs it for itself.
    """
    try:
        if write or needs_upgrade(paths.db):
            _reserve_ledger(paths)
        return get_connection(init_db(paths=paths))
    except (SchemaError, AccountError, yaml.YAMLError) as exc:
        raise click.ClickException(str(exc)) from exc


@cli.group()
def rules() -> None:
    """Manage enrichment rules stored in the SQLite database."""
    pass


@rules.command("export-yaml")
@click.option(
    "--out",
    type=click.Path(file_okay=False, dir_okay=True, path_type=Path),
    default=None,
    help="Output directory. Defaults to rules-export/ in the exports folder.",
)
@click.pass_obj
def rules_export_yaml(paths: Paths, out: Path | None) -> None:
    """Export rules from SQLite back to YAML files (for version control / backup).

    Writes: merchants.yaml, categories.yaml, merchant_overrides.yaml,
    category_overrides.yaml, accounts.yaml, internal_counterparties.yaml.

    Base rules are included with a comment noting they are auto-seeded.
    """
    from ledgerlift.services.rule_files import export_rules

    conn = _open_ledger(paths)
    if out is None:
        out = paths.exports / "rules-export"
    counts = export_rules(conn, out)

    click.echo(f"Rules exported to {out}/")
    click.echo(f"  merchants.yaml          ({counts['merchants.yaml']} rules)")
    click.echo(f"  categories.yaml         ({counts['categories.yaml']} rules)")
    click.echo(f"  merchant_overrides.yaml ({counts['merchant_overrides.yaml']} overrides)")
    click.echo(f"  category_overrides.yaml ({counts['category_overrides.yaml']} overrides)")
    click.echo(f"  accounts.yaml           ({counts['accounts.yaml']} accounts)")
    click.echo(f"  internal_counterparties.yaml ({counts['internal_counterparties.yaml']} counterparties)")


@rules.command("import")
@click.argument(
    "path",
    default=None,
    required=False,
    type=click.Path(path_type=Path),
)
@click.option(
    "--all",
    "import_all",
    is_flag=True,
    help="Import all standard YAMLs from PATH (treated as a directory).",
)
@click.pass_obj
def rules_import(paths: Paths, path: Path | None, import_all: bool) -> None:
    """Import rules from a YAML file or directory into SQLite.

    ledgerlift rules import                 -- bulk import from $LEDGERLIFT_VAULT
    ledgerlift rules import DIR             -- bulk import from directory
    ledgerlift rules import FILE.yaml       -- import a single YAML
    """
    from ledgerlift.services.rule_files import RuleFileError, import_rule_file
    from ledgerlift.store import import_rules_dir

    conn = _open_ledger(paths, write=True)

    target_dir: Path | None = None
    if import_all:
        target_dir = path or paths.vault
    elif path is None:
        target_dir = paths.vault
    elif path.is_dir():
        target_dir = path

    if target_dir is not None:
        target_dir = target_dir.expanduser().resolve()
        if not target_dir.exists():
            raise click.ClickException(f"Directory not found: {target_dir}")

        try:
            counts = import_rules_dir(conn, target_dir)
        except Exception as exc:
            raise click.ClickException(
                f"Import failed, so your existing rules were not changed: {exc}"
            ) from exc
        for filename, count in counts.items():
            if count is None:
                click.echo(f"  SKIP {filename} (not found)")
            else:
                click.echo(f"  {filename}: {count} entries imported")
        return

    if path is None:
        raise click.ClickException("Set LEDGERLIFT_VAULT or pass a file/dir path.")

    single_path = path.expanduser().resolve()
    if not single_path.exists():
        raise click.ClickException(f"File not found: {single_path}")
    try:
        kind, count = import_rule_file(conn, single_path)
    except RuleFileError as exc:
        raise click.ClickException(str(exc)) from exc

    label = {
        "merchants.yaml": "merchant rules",
        "categories.yaml": "category rules",
        "internal_counterparties.yaml": "counterparties",
    }.get(kind, kind.removesuffix(".yaml").replace("_", " "))
    click.echo(f"Imported {count} {label} from {single_path.name}")


@cli.group()
def accounts() -> None:
    """Manage account mappings stored in the SQLite database."""
    pass


@accounts.command("import")
@click.argument(
    "path",
    default=None,
    required=False,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
)
@click.pass_obj
def accounts_import(paths: Paths, path: Path | None) -> None:
    """Import account mappings from a YAML file into the SQLite accounts table.

    Reads a YAML file with a top-level `accounts:` list. Each entry has an
    account, such as chase/checking, and optionally owner, statement_type,
    display_name, opened_date, closed_date, savings_of and numbers. A `people:`
    list names the owners. Accounts that exist only gain numbers.

    PATH defaults to accounts.yaml in the rules folder.
    """
    from ledgerlift.services.rule_files import RuleFileError, add_accounts

    if path is None:
        path = paths.rules / "accounts.yaml"
        if not path.exists():
            raise click.ClickException(
                f"Default accounts file not found: {path}\n"
                "Pass an explicit PATH or create that file first."
            )

    try:
        total, imported = add_accounts(_open_ledger(paths, write=True), path)
    except RuleFileError as exc:
        raise click.ClickException(str(exc)) from exc
    if not total:
        click.echo("No entries found in the YAML file.")
        return
    click.echo(f"Imported {imported} account(s), skipped {total - imported} (already present).")


@accounts.command("add")
@click.argument("account", metavar="BANK/ACCOUNT")
@_owner_options
@click.option("--name", default=None, help="What to call it in the app")
@click.option("--kind", default=None, help="The kind of its statements, if the account's name doesn't say it")
@click.pass_obj
def accounts_add(
    paths: Paths, account: str, person: str | None, shared: bool, name: str | None, kind: str | None
) -> None:
    """Add an account, such as chase/credit-2. Its statements can then be put into raw/chase/credit-2."""
    from ledgerlift.accounts import add_named_account
    from ledgerlift.parsers import STATEMENT_TYPES
    from ledgerlift.services.people import owner_of_new
    from ledgerlift.store import mark_rules_changed

    if kind is not None and kind not in STATEMENT_TYPES:
        raise click.UsageError(f"LedgerLift doesn't know this kind. It knows {', '.join(STATEMENT_TYPES)}.")
    conn = _open_ledger(paths, write=True)
    owner = _chosen_owner(conn, person, shared)
    with _account_errors(), conn:
        if owner is None and len(_people(conn)) > 1:
            raise click.UsageError("Say whose account this is with --person NAME or --shared.")
        added = add_named_account(conn, owner_of_new(conn, owner), account, kind, name)
        mark_rules_changed(conn)
    click.echo(f"Added {added.slug} for {_people(conn).get(added.owner_id, 'everyone')}.")


@accounts.command("set-owner")
@click.argument("account", metavar="BANK/ACCOUNT")
@_owner_options
@click.pass_obj
def accounts_set_owner(paths: Paths, account: str, person: str | None, shared: bool) -> None:
    """Give an account with all of its history to a person, or share it."""
    from ledgerlift.accounts import find_by_slug
    from ledgerlift.pipeline import refresh_people
    from ledgerlift.services.people import AccountOwner, set_owners

    conn = _open_ledger(paths, write=True)
    owner = _chosen_owner(conn, person, shared)
    if owner is None:
        raise click.UsageError("Say whose account this is with --person NAME or --shared.")
    with _account_errors():
        set_owners(conn, [AccountOwner(id=find_by_slug(conn, account).id, owner_id=owner.id)])
    refresh_people(conn, paths)
    click.echo(f"{account} belongs to {_people(conn).get(owner.id, 'everyone')} now.")


def _people(conn: sqlite3.Connection) -> dict[int, str]:
    from ledgerlift.accounts import list_people

    return list_people(conn)


@cli.group()
def people() -> None:
    """Manage the people whose accounts are in the ledger."""


@people.command("list")
@click.pass_obj
def people_list(paths: Paths) -> None:
    """Show everyone, with how many accounts they have."""
    from ledgerlift.services.people import list_people

    for person in list_people(_open_ledger(paths)):
        names = f"  (on statements: {', '.join(person['statement_names'])})" if person["statement_names"] else ""
        click.echo(f"{person['name']}: {person['accounts']} account(s){names}")


def _person_entry(model, **values):
    """Check what was typed the same way as the app does."""
    from pydantic import ValidationError

    try:
        return model(**values)
    except ValidationError as exc:
        raise click.ClickException(exc.errors()[0]["msg"].removeprefix("Value error, ")) from exc


@people.command("add")
@click.argument("name")
@click.pass_obj
def people_add(paths: Paths, name: str) -> None:
    """Add someone. Their accounts are given to them with `accounts set-owner`."""
    from ledgerlift.pipeline import refresh_people
    from ledgerlift.services.people import NewPerson, add_person

    conn = _open_ledger(paths, write=True)
    before = _people(conn)
    with _account_errors():
        added = add_person(conn, _person_entry(NewPerson, name=name))
    refresh_people(conn, paths)
    click.echo(f"Added {_people(conn)[added]}.")
    if len(before) == 1:
        [first] = before.values()
        click.echo(
            f"All accounts still belong to {first}. Change that with `ledgerlift accounts set-owner`, "
            "and names with `ledgerlift people rename`."
        )


@people.command("rename")
@click.argument("name")
@click.argument("new_name")
@click.pass_obj
def people_rename(paths: Paths, name: str, new_name: str) -> None:
    """Change what someone is called."""
    from ledgerlift.pipeline import refresh_people
    from ledgerlift.services.people import PersonChange, change_person, find_person

    conn = _open_ledger(paths, write=True)
    with _account_errors():
        person_id = find_person(conn, name)
        change_person(conn, person_id, _person_entry(PersonChange, name=new_name))
    refresh_people(conn, paths)
    click.echo(f"{name} is called {_people(conn)[person_id]} now.")


@people.command("remove")
@click.argument("name")
@click.option("--to", default=None, metavar="NAME", help="Who gets their accounts")
@click.option("--shared", is_flag=True, help="Share their accounts")
@click.pass_obj
def people_remove(paths: Paths, name: str, to: str | None, shared: bool) -> None:
    """Take someone out. Their accounts and statements stay, and go to somebody else.

    With one person left, everything belongs to them.
    """
    from ledgerlift.pipeline import refresh_people
    from ledgerlift.services.people import find_person, remove_person

    conn = _open_ledger(paths, write=True)
    if to is not None and shared:
        raise click.UsageError("Use either --to or --shared.")
    new_owner = _chosen_owner(conn, to, shared)
    with _account_errors():
        remove_person(conn, find_person(conn, name), new_owner)
    refresh_people(conn, paths)
    left = _people(conn)
    click.echo(f"Removed {name}." + (f" Everything belongs to {next(iter(left.values()))} now." if len(left) == 1 else ""))


@cli.command()
@click.option("--institution", "-i", default=None, help="Filter by institution")
@_ACCOUNT_OPTION
@click.option("--year", "-y", type=int, default=None, help="Filter by year")
@click.pass_obj
def scan(paths: Paths, institution: str | None, account: tuple[str, str] | None, year: int | None) -> None:
    """Discover and register source statement PDFs."""
    from ledgerlift.pipeline import scan as do_scan

    conn = _open_ledger(paths, write=True)
    counts = do_scan(conn, paths, institution, account, year)

    click.echo("Scan complete:")
    click.echo(f"  Total files found: {counts['total']}")
    click.echo(f"  New files:         {counts['new']}")
    click.echo(f"  Already known:     {counts['existing']}")
    _report_left_out(conn, paths)


def _report_left_out(conn: sqlite3.Connection, paths: Paths) -> None:
    """Say what to do about folders that belong to nobody yet."""
    from ledgerlift.pipeline import folders_without_account

    for folder, count in folders_without_account(conn, paths).items():
        click.echo(
            f"  Left out: {count} file(s) in raw/{folder}, because it isn't clear whose they are. First run "
            f"`ledgerlift accounts add {folder} --person NAME`, or use --shared.",
            err=True,
        )


def _report_failures(conn: sqlite3.Connection, counts: dict[str, int]) -> None:
    """Say which files could not be saved, and why."""
    if counts.get("warnings"):
        click.echo(f"  Advisory warnings: {counts['warnings']} (see validation messages above)")
    if counts["failed"]:
        from ledgerlift.store import list_source_files

        for source in list_source_files(conn, parse_status="failed"):
            click.echo(f"  Failed: {source['relative_path']} — {source['parse_error']}", err=True)


def _stop_if_unfinished(count: int) -> None:
    """End with an error if any file needs attention. The others are saved by now."""
    if count:
        raise click.ClickException(
            f"{count} statement(s) could not be imported. Anything saved from them earlier is unchanged, "
            "and all other files are up to date."
        )


@cli.command()
@click.option("--institution", "-i", default=None, help="Filter by institution")
@_ACCOUNT_OPTION
@click.option("--year", "-y", type=int, default=None, help="Filter by year")
@click.option("--force", "-f", is_flag=True, help="Force reparse of already parsed files")
@click.pass_obj
def parse(
    paths: Paths, institution: str | None, account: tuple[str, str] | None, year: int | None, force: bool
) -> None:
    """Parse source statements into structured data."""
    from ledgerlift.pipeline import parse_all, scan as do_scan

    conn = _open_ledger(paths, write=True)
    do_scan(conn, paths, institution, account, year)
    counts = parse_all(conn, paths, institution, account, year, force=force)

    click.echo("Parse complete:")
    click.echo(f"  Total files:  {counts['total']}")
    click.echo(f"  Parsed:       {counts['parsed']}")
    click.echo(f"  Skipped:      {counts['skipped']}")
    click.echo(f"  Failed:       {counts['failed']}")
    _report_failures(conn, counts)
    _report_left_out(conn, paths)
    _stop_if_unfinished(counts["failed"] + counts["left_out"])


@cli.command(name="export")
@click.option(
    "--net",
    is_flag=True,
    help="Also export net versions excluding both sides of all matched transfer pairs",
)
@_view_options
@click.pass_obj
def export_cmd(paths: Paths, net: bool, person: str | None, shared: bool) -> None:
    """Export canonical transactions to CSV and JSON.

    With --person or --shared, that part goes to files of its own. The others always have everyone.
    """
    from ledgerlift.pipeline import export as do_export, export_content

    conn = _open_ledger(paths)
    scope, label = _chosen_view(conn, person, shared)
    if scope is not None:
        paths.exports.mkdir(parents=True, exist_ok=True)
        for suffix, without_transfers in (("", False), ("_net", True)) if net else (("", False),):
            for kind in ("csv", "json"):
                path = paths.exports / f"canonical_transactions-{label}{suffix}.{kind}"
                path.write_bytes(export_content(conn, scope, kind, without_transfers))
                click.echo(f"Wrote {path}")
        return
    counts = do_export(conn, paths, net=net)

    click.echo("Export complete:")
    click.echo(f"  Transactions:     {counts['exported']}")
    click.echo(f"  Deduplicated:     {counts['deduplicated']}")
    if net and "net_exported" in counts:
        click.echo(f"  Net transactions: {counts['net_exported']}")
        click.echo(f"  Transfers elim:   {counts['transfers_eliminated']}")


@cli.command()
@click.pass_obj
def status(paths: Paths) -> None:
    """Show processing status summary."""
    from ledgerlift.services.statements import status_counts

    counts = status_counts(_open_ledger(paths))
    total = sum(counts.values())

    click.echo("LedgerLift Status")
    click.echo("=" * 40)
    click.echo(f"Total source files:  {total}")
    click.echo()
    click.echo("By status:")
    for s in ["pending", "parsed", "failed"]:
        click.echo(f"  {s:12s} {counts.get(s, 0)}")


@cli.command()
@click.argument("what", type=click.Choice(["merchants", "categories"]), default="merchants")
@click.option("--limit", "-n", type=int, default=30, help="Max items to show")
@_view_options
@click.pass_obj
def unresolved(paths: Paths, what: str, limit: int, person: str | None, shared: bool) -> None:
    """Show unresolved merchants or categories to help build rules."""
    from ledgerlift.services.unresolved import unresolved_groups, write_unresolved_csv

    conn = _open_ledger(paths)
    scope, label = _chosen_view(conn, person, shared)
    groups = unresolved_groups(conn, scope, what)
    if not groups:
        click.echo(f"No unresolved {what} found.")
        return

    click.echo(f"\nTop {limit} unresolved {what} (by frequency):\n")
    click.echo(f"{'Count':>6}  {'Spend':>10}  Description")
    click.echo(f"{'─' * 6}  {'─' * 10}  {'─' * 50}")
    for group in groups[: max(limit, 0)]:
        click.echo(f"{group.count:>6}  ${group.spend:>9,.2f}  {group.description[:60]}")
    click.echo(f"\nTotal unresolved: {sum(group.count for group in groups)} transactions")

    report_path = paths.exports / f"unresolved_{what}{f'-{label}' if label else ''}.csv"
    write_unresolved_csv(groups, report_path)
    click.echo(f"\nFull report: {report_path}")


@cli.command()
@_view_options
@click.pass_obj
def transfers(paths: Paths, person: str | None, shared: bool) -> None:
    """Show matched transfer pairs across accounts."""
    from ledgerlift.services.transfers import find_transfer_pairs

    conn = _open_ledger(paths)
    scope, _ = _chosen_view(conn, person, shared)
    pairs, known = find_transfer_pairs(conn, scope), accounts_by_id(conn)
    if not pairs:
        click.echo("No transfer pairs found.")
        return

    click.echo()
    click.echo(
        f"{'Pair ID':<14} {'Date1':<12} {'Date2':<12} {'Amount':>12} "
        f"{'Account1':<25} {'Account2':<25} {'Confidence':>10}"
    )
    click.echo("-" * 112)

    for pair_id, pair_txns in sorted(pairs.items()):
        if len(pair_txns) != 2:
            continue
        t1, t2 = sorted(pair_txns, key=lambda t: t.transaction_date)
        acct1 = known[t1.account_id].slug
        acct2 = known[t2.account_id].slug
        click.echo(
            f"{pair_id:<14} {t1.transaction_date!s:<12} {t2.transaction_date!s:<12} "
            f"${abs(t1.amount):>11,.2f} {acct1:<25} {acct2:<25} "
            f"{t1.transfer_match_confidence or 0:>10.1f}"
        )

    click.echo(f"\nTotal: {len(pairs)} transfer pairs")


@cli.command()
@click.pass_obj
def reconcile(paths: Paths) -> None:
    """Show balance reconciliation for all parsed statements."""
    from ledgerlift.services.reconciliation import reconcile_all

    results = list(reconcile_all(_open_ledger(paths)).values())
    if not results:
        click.echo("No statements with balance data found.")
        return

    click.echo()
    click.echo(
        f"{'Account':<25} {'Period':<25} {'Begin':>12} {'End':>12} {'Expected':>12} {'Diff':>10} {'Status':>8}"
    )
    click.echo("-" * 107)

    ok_count = 0
    fail_count = 0
    for account, r in sorted(
        results, key=lambda item: (item[0].institution, item[0].short_name, item[1].statement_period)
    ):
        label = account.slug
        status = "OK" if r.is_reconciled else "FAIL"
        if r.is_reconciled:
            ok_count += 1
        else:
            fail_count += 1
        click.echo(
            f"{label:<25} {r.statement_period:<25} "
            f"{r.beginning_balance:>12,.2f} {r.ending_balance:>12,.2f} "
            f"{r.expected_ending:>12,.2f} {r.discrepancy:>10,.2f} {status:>8}"
        )

    click.echo()
    click.echo(f"Total: {len(results)} statements — {ok_count} OK, {fail_count} FAIL")


@cli.command()
@click.option("--dry-run", "-n", is_flag=True, help="Show what would be copied without copying")
@click.option("--no-interactive", is_flag=True, help="Skip unrecognized files instead of prompting")
@_owner_options
@click.pass_obj
def intake(paths: Paths, dry_run: bool, no_interactive: bool, person: str | None, shared: bool) -> None:
    """Copy statements from the drop folder into the correct raw directory structure.

    With --person or --shared, that is whose the files are, unless their account number says otherwise.
    """
    from ledgerlift.intake import run_intake

    conn = _open_ledger(paths, write=not dry_run)

    if not paths.statements.exists():
        click.echo(f"No statements directory found at {paths.statements}")
        click.echo("Create it and drop your files there.")
        return

    owner = _chosen_owner(conn, person, shared)
    results = run_intake(conn, paths, dry_run=dry_run, interactive=not no_interactive, owner=owner)

    if not results:
        click.echo(f"No files found in {paths.statements}")
        return

    prefix = "[DRY RUN] " if dry_run else ""
    copied = _show_intake(paths, results, prefix)
    click.echo()
    click.echo(f"{prefix}Copied: {copied}, Skipped: {len(results) - copied}")
    _stop_if_unfinished(sum(r.unfinished for r in results))


def _show_note(result: IntakeResult) -> None:
    if result.note:
        click.echo(f"  {result.source.name}: {result.note}")


def _show_intake(paths: Paths, results: list[IntakeResult], prefix: str = "") -> int:
    """List what happened to each file. Returns how many were copied."""
    for r in results:
        if r.destination is not None:
            relative = r.destination.relative_to(paths.raw).as_posix()
            click.echo(f"  {prefix}{r.source.name} -> raw/{relative}")
            _show_note(r)
    for r in results:
        if r.destination is None:
            click.echo(f"  SKIP {r.source.name}: {r.reason}")
    return sum(r.destination is not None for r in results)


@cli.command()
@_view_options
@click.pass_obj
def coverage(paths: Paths, person: str | None, shared: bool) -> None:
    """Show statement coverage and missing months for each account."""
    from ledgerlift.coverage import analyze_coverage, format_month
    from ledgerlift.services.coverage import group_months

    conn = _open_ledger(paths)
    scope, _ = _chosen_view(conn, person, shared)
    results = [cov for cov in analyze_coverage(conn) if scope is None or cov.account.id in scope]

    if not results:
        click.echo("No processed statements found. Run `ledgerlift parse` first.")
        return

    all_complete = True
    for cov in results:
        total_expected = len(cov.covered_months) + len(cov.missing_months)
        covered_count = len(cov.covered_months)
        label = cov.account.slug

        status_tag = ""
        if cov.closed_date is not None:
            status_tag = f"  [closed {cov.closed_date}]"

        click.echo(f"\n{label}{status_tag}")
        click.echo(f"  Statements:  {cov.statement_count}")
        click.echo(f"  Range:       {cov.first_date} to {cov.last_date}")
        click.echo(f"  Coverage:    {covered_count}/{total_expected} months")

        if cov.missing_months:
            all_complete = False
            ranges = [
                format_month(*first) if first == last else f"{format_month(*first)} to {format_month(*last)}"
                for first, last in group_months(cov.missing_months)
            ]
            click.echo(f"  Missing:     {', '.join(ranges)}")
        else:
            click.echo("  Missing:     none")

    click.echo()
    if all_complete:
        click.echo("All accounts have complete coverage.")
    else:
        click.echo("Some accounts have gaps. Add the missing statements and re-run the pipeline.")


@cli.command()
@click.option("--institution", "-i", default=None)
@_ACCOUNT_OPTION
@click.option("--force", "-f", is_flag=True)
@click.option("--no-fuzzy", is_flag=True)
@click.pass_obj
def enrich(
    paths: Paths, institution: str | None, account: tuple[str, str] | None, force: bool, no_fuzzy: bool
) -> None:
    """Apply merchant and category rules to parsed transactions."""
    from ledgerlift.pipeline import enrich_all

    conn = _open_ledger(paths, write=True)
    counts = enrich_all(conn, paths, institution, account, force=force, enable_fuzzy=not no_fuzzy)

    click.echo("Enrichment complete:")
    click.echo(f"  Files processed:       {counts['files']} ({counts['skipped']} skipped)")
    click.echo(f"  Transactions:          {counts['total']}")
    click.echo(f"  Resolved merchants:    {counts['resolved_merchants']}")
    click.echo(f"  Unresolved merchants:  {counts['unresolved_merchants']}")
    click.echo(f"  Resolved categories:   {counts['resolved_categories']}")
    click.echo(f"  Unresolved categories: {counts['unresolved_categories']}")


@cli.command("backup-zip")
@click.option(
    "--out",
    type=click.Path(file_okay=True, dir_okay=True, path_type=Path),
    default=None,
)
@click.pass_obj
def backup_zip_cmd(paths: Paths, out: Path | None) -> None:
    """Zip the database and statement files with a date-stamped filename. Never replaces a file."""
    from datetime import date
    from ledgerlift.backup import create_backup

    out = (Path.home() / "Desktop" if out is None else out.expanduser()).resolve()
    if out.is_dir() or (not out.exists() and out.suffix == ""):
        folder, name = out, f"ledgerlift-backup-{date.today().isoformat()}"
        out = folder / f"{name}.zip"
        number = 2
        while out.exists():
            out = folder / f"{name}-{number}.zip"
            number += 1
    elif out.exists():
        raise click.ClickException(f"{out} already exists. Choose another name.")
    click.echo(f"Backing up {paths.db} and {paths.raw}")
    click.echo(f"  -> {out}")
    with _ledger_errors():
        counts = create_backup(paths, out)

    click.echo(f"  {counts['transactions']} transactions, {counts['raw files']} statement files")
    size_mb = out.stat().st_size / (1024 * 1024)
    click.echo(f"Done: {size_mb:,.1f} MB")


@contextmanager
def _ledger_errors() -> Iterator[None]:
    """Show expected backup, restore and bring-over failures without a traceback."""
    from ledgerlift.backup import BackupError

    try:
        yield
    except (BackupError, SchemaError, sqlite3.Error, OSError) as exc:
        raise click.ClickException(str(exc)) from exc


def _confirm_replacement(paths: Paths, new: dict[str, int], yes: bool) -> None:
    """Show what a prepared ledger holds, then swap it in or throw it away."""
    from ledgerlift.backup import activate, current_counts, discard

    current = current_counts(paths)
    try:
        click.echo(f"{'':<20} {'Current':>10} {'New':>10}")
        for name, count in new.items():
            click.echo(f"{name:<20} {current[name] if current else '-':>10} {count:>10}")
        if new["raw files"] < new["source files"]:
            click.echo(
                "Some statement files are missing. Their transactions are included, "
                "but they can't be reprocessed."
            )
        if not yes:
            click.confirm("Replace the current ledger with the new one?", abort=True)
        with _ledger_errors():
            previous = activate(paths)
    finally:
        discard(paths)
    click.echo(f"Done. Your ledger is in {paths.db.parent}")
    if previous is not None:
        click.echo(f"The previous ledger was kept in {previous}")


@cli.command()
@click.argument("archive", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--yes", "-y", is_flag=True, help="Replace the current ledger without asking")
@click.pass_obj
def restore(paths: Paths, archive: Path, yes: bool) -> None:
    """Replace the ledger with one from a backup zip. The current one is kept aside."""
    from ledgerlift.backup import prepare_restore, replace_blocker

    if replace_blocker(paths) is None:  # otherwise prepare_restore explains why
        _reserve_ledger(paths)
    with _ledger_errors():
        new = prepare_restore(paths, archive)
    _confirm_replacement(paths, new, yes)


@cli.command()
@click.option(
    "--from",
    "source",
    required=True,
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    help="A LedgerLift checkout, vault or data folder.",
)
@click.option("--yes", "-y", is_flag=True, help="Replace the current ledger without asking")
@click.pass_obj
def adopt(paths: Paths, source: Path, yes: bool) -> None:
    """Copy an existing ledger into LedgerLift's own folder. The original is not changed."""
    from ledgerlift.backup import prepare_adopt, replace_blocker

    if replace_blocker(paths) is None:  # otherwise prepare_adopt explains why
        _reserve_ledger(paths)
    with _ledger_errors():
        new = prepare_adopt(paths, source)
    _confirm_replacement(paths, new, yes)


def _process(conn: sqlite3.Connection, paths: Paths, force: bool = False) -> int:
    """Scan, parse, enrich, match transfers and export. Returns how many files weren't added.

    A file that fails keeps what it had before, and the others are still brought up to date.
    """
    from ledgerlift.pipeline import (
        enrich_all,
        export as do_export,
        parse_all,
        run_transfer_matching,
        scan as do_scan,
    )

    note = " (force)" if force else ""
    click.echo("Scanning...")
    scan_counts = do_scan(conn, paths)
    click.echo(f"  Found {scan_counts['total']} files ({scan_counts['new']} new)")

    click.echo(f"Parsing...{note}")
    parse_counts = parse_all(conn, paths, force=force)
    click.echo(
        f"  Parsed {parse_counts['parsed']}, "
        f"skipped {parse_counts['skipped']}, "
        f"failed {parse_counts['failed']}"
    )
    _report_failures(conn, parse_counts)
    _report_left_out(conn, paths)

    click.echo(f"Enriching...{note}")
    enrich_counts = enrich_all(conn, paths, force=force)
    click.echo(
        f"  Resolved {enrich_counts['resolved_merchants']}/{enrich_counts['total']} merchants, "
        f"{enrich_counts['resolved_categories']}/{enrich_counts['total']} categories"
    )

    click.echo("Matching transfers...")
    transfer_counts = run_transfer_matching(conn)
    click.echo(f"  {transfer_counts['pairs']} transfer pairs matched")

    click.echo("Exporting...")
    export_counts = do_export(conn, paths)
    click.echo(f"  Exported {export_counts['exported']} transactions")
    return parse_counts["failed"] + parse_counts["left_out"]


@cli.command()
@click.pass_obj
def run(paths: Paths) -> None:
    """Run the full pipeline: scan -> parse -> enrich -> transfers -> export."""
    failed = _process(_open_ledger(paths, write=True), paths)
    _stop_if_unfinished(failed)
    click.echo("Done.")


@cli.command()
@click.option(
    "--force",
    "-f",
    is_flag=True,
    help="Force reparse and re-enrichment of every file.",
)
@_owner_options
@click.pass_obj
def e2e(paths: Paths, force: bool, person: str | None, shared: bool) -> None:
    """Run the full end-to-end pipeline: intake -> scan -> parse -> enrich -> transfers -> export.

    --person and --shared say whose the files in the drop folder are.
    """
    from ledgerlift.intake import run_intake
    from ledgerlift.pipeline import discover_source_files

    conn = _open_ledger(paths, write=True)
    owner = _chosen_owner(conn, person, shared)

    if force:
        click.echo("Force reprocess: validating each replacement before saving...")

    click.echo("Intake...")
    unfinished = 0
    if paths.statements.exists():
        results = run_intake(conn, paths, interactive=False, owner=owner)
        for result in results:
            _show_note(result)
            if result.unfinished:
                click.echo(f"  Not added: {result.source.name} — {result.reason}", err=True)
        copied = sum(r.destination is not None for r in results)
        unfinished = sum(r.unfinished for r in results)
        click.echo(f"  Copied {copied}, skipped {len(results) - copied}")
    else:
        click.echo("  No statements directory, skipping")

    if discover_source_files(paths):
        unfinished += _process(conn, paths, force)
    else:
        click.echo(f"No source files found. Add PDFs/CSVs to {paths.raw} and re-run.")
        _stop_if_unfinished(unfinished)
        return
    _stop_if_unfinished(unfinished)
    click.echo("Done.")
