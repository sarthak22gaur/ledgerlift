"""Convert a ledger with schema 4 to schema 5, in which accounts are known by their IDs. Runs once.

    python scripts/convert_ledger.py --check --ledger FILE --raw FOLDER [--vault FOLDER]
    python scripts/convert_ledger.py --try   --ledger FILE --raw FOLDER [--vault FOLDER]
    python scripts/convert_ledger.py --apply --ledger FILE --raw FOLDER [--vault FOLDER] --backups FOLDER

--check   Say what is in the way. Nothing is changed or created.
--try     Convert a private copy in the temporary folder, compare it with the original, and
          delete it again. Nothing is changed or created next to the ledger.
--apply   Do the same, save a safety copy, then convert the ledger itself.

It only uses the paths it is given, never the environment or a .env file, and prints counts and
results, never what is in the ledger. The comparison runs before the conversion is saved, so any
difference leaves the ledger as it was. To go back, close LedgerLift, put the files from the
safety copy back, and use the version of LedgerLift from before.
"""

from __future__ import annotations

import argparse
import math
import os
import shutil
import signal
import sqlite3
import sys
import tempfile
from collections import Counter, defaultdict
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager, nullcontext
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ledgerlift import store  # noqa: E402
from ledgerlift.accounts import first_person  # noqa: E402
from ledgerlift.hashing import hash_file  # noqa: E402
from ledgerlift.migrations import SchemaError, open_for_reading, read_version, snapshot  # noqa: E402
from ledgerlift.normalize import savings_short_name  # noqa: E402
from ledgerlift.parsers import STATEMENT_TYPES, default_statement_type  # noqa: E402
from ledgerlift.paths import read_resource  # noqa: E402
from ledgerlift.services import queries  # noqa: E402
from ledgerlift.writer_lock import LedgerInUseError, lock_path, writer_lock  # noqa: E402

OLD_VERSION, NEW_VERSION = 4, 5

# What the tables that differ had in place of the new columns.
_REPLACED = {
    "source_files": ({"account_id"}, {"institution", "account_name"}),
    "statements": (set(), {"institution", "account_name"}),
    "transactions": ({"account_id"}, {"institution", "account_name"}),
    "category_rules": ({"when_account_id"}, {"when_account_name"}),
    "accounts": ({"owner_id", "short_name", "savings_of"}, {"account_name"}),
}
_NEW_TABLES = {"people", "person_statement_names", "transfer_answers"}


class Stop(Exception):
    """The ledger can't be converted. Nothing was changed."""


# --- Schemas --------------------------------------------------------------------


def _new_schema() -> list[str]:
    """The statements of schema.sql one by one, because executescript() would commit."""
    statements, current = [], ""
    for line in read_resource("schema.sql").splitlines(keepends=True):
        current += line
        if sqlite3.complete_statement(current):
            statements.append(current)
            current = ""
    return statements


def _objects(conn: sqlite3.Connection) -> set[tuple]:
    return set(conn.execute("SELECT type, name, tbl_name, sql FROM main.sqlite_master WHERE name NOT LIKE 'sqlite\\_%' ESCAPE '\\'"))


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [row[1] for row in conn.execute(f"PRAGMA main.table_info({table})")]


def _new_tables() -> tuple[dict[str, list[str]], set[tuple]]:
    """The columns of each table in a new ledger, and everything its schema has."""
    with closing(sqlite3.connect(":memory:")) as conn:
        for statement in _new_schema():
            conn.execute(statement)
        objects = _objects(conn)
        return {name: _columns(conn, name) for kind, name, *_ in objects if kind == "table"}, objects


NEW_COLUMNS, NEW_OBJECTS = _new_tables()
OLD_COLUMNS = {
    table: (set(columns) - _REPLACED.get(table, (set(), set()))[0]) | _REPLACED.get(table, (set(), set()))[1]
    for table, columns in NEW_COLUMNS.items() if table not in _NEW_TABLES
}


# --- What can be in the way -----------------------------------------------------


def _count(conn: sqlite3.Connection, sql: str) -> int:
    return conn.execute(f"SELECT COUNT(*) FROM {sql}").fetchone()[0]


def reasons_to_stop(conn: sqlite3.Connection, raw: Path) -> list[str]:
    version = read_version(conn)
    if version != OLD_VERSION:
        hint = " It is converted already." if version == NEW_VERSION else (
            " Open it once with the last LedgerLift that uses schema 4 (commit 8df3c0e)."
            if version is not None and version < OLD_VERSION else ""
        )
        return [f"This ledger has schema {version}, and only schema {OLD_VERSION} can be converted.{hint}"]
    if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        return ["The database is damaged: it failed the integrity check."]
    if broken := len(conn.execute("PRAGMA foreign_key_check").fetchall()):
        return [f"The database has {broken} broken references."]
    found = {name: set(_columns(conn, name)) for kind, name, *_ in _objects(conn) if kind == "table"}
    if found != OLD_COLUMNS or any(kind in ("view", "trigger") for kind, *_ in _objects(conn)):
        return ["The database has tables or columns that LedgerLift didn't make."]

    reasons = []

    def check(count: int, text: str) -> None:
        if count:
            reasons.append(f"{count} {text}")

    settle = "Settle that on the Statements page of the last LedgerLift that uses schema 4 (commit 8df3c0e)."
    read_again = "Read them again with the last LedgerLift that uses schema 4 (commit 8df3c0e): ledgerlift parse --force"
    check(_count(conn, "statements WHERE parser_version = ''"),
          f"statement(s) can have wrong dates. {read_again}")
    check(_count(conn, "pipeline_meta WHERE key = 'unchecked_accounts'"),
          f"check for files that cover the same days is not finished. {settle}")
    # From here on every row names its transaction, and the app relies on that.
    check(_count(conn, """
        source_files f WHERE
            (SELECT COUNT(*) FROM statements s WHERE s.source_file_hash = f.file_hash) > 1
            OR EXISTS (SELECT 1 FROM raw_transactions r JOIN statements s ON s.id = r.statement_id
                       WHERE s.source_file_hash = f.file_hash
                       AND NOT EXISTS (SELECT 1 FROM transactions t WHERE t.transaction_id = r.transaction_id))
            OR EXISTS (SELECT 1 FROM transactions t WHERE t.source_file_hash = f.file_hash AND NOT EXISTS (
                SELECT 1 FROM raw_transactions r JOIN statements s ON s.id = r.statement_id
                WHERE r.transaction_id = t.transaction_id AND s.source_file_hash = f.file_hash AND s.id = t.statement_id
            ))"""),
          f"statement file(s) have rows without a link to their transaction. {read_again}")
    for table in ("source_files", "statements", "transactions"):
        check(_count(conn, f"{table} t WHERE NOT EXISTS (SELECT 1 FROM accounts a "
                           "WHERE a.institution = t.institution AND a.account_name = t.account_name)"),
              f"row(s) of {table} name an account that isn't in the list of accounts.")
    check(_count(conn, "source_files f WHERE NOT EXISTS (SELECT 1 FROM accounts a "
                       "WHERE a.institution = f.institution AND a.account_name = f.account_name) "
                       "AND NOT EXISTS (SELECT 1 FROM statements s WHERE s.source_file_hash = f.file_hash)"),
          "of these files could never be read, which can be why the account is missing. Remove them on the "
          "Statements page of the last LedgerLift that uses schema 4 (commit 8df3c0e).")
    check(_count(conn, "statements s JOIN source_files f ON f.file_hash = s.source_file_hash "
                       "WHERE (s.institution, s.account_name) != (f.institution, f.account_name)"),
          "statement(s) name another account than their file.")
    check(sum(not matching for _, matching in _accounts_of_rules(conn) if matching is not None),
          "category rule(s) name an account that doesn't exist. Change or delete them first.")

    missing = changed = 0
    for file_hash, path in conn.execute("SELECT file_hash, relative_path FROM source_files"):
        if not (raw / path).is_file():
            missing += 1
        elif hash_file(raw / path) != file_hash:
            changed += 1
    check(missing, "statement file(s) are missing.")
    check(changed, "statement file(s) have changed since they were imported.")
    return reasons


def _accounts_of_rules(conn: sqlite3.Connection) -> Iterator[tuple[int, list[int] | None]]:
    """The accounts each old category rule is for, or None for a rule about any account."""
    accounts = conn.execute("SELECT id, institution, account_name FROM accounts ORDER BY id").fetchall()
    for rule_id, institution, name in conn.execute(
        "SELECT rule_id, when_institution, when_account_name FROM category_rules ORDER BY rule_id"
    ).fetchall():
        yield rule_id, [
            account_id for account_id, bank, short_name in accounts
            if short_name == name and institution in (None, "", bank)
        ] if name else None


# --- The conversion -------------------------------------------------------------


def convert(conn: sqlite3.Connection) -> None:
    """Rebuild every table as in a new ledger, inside the caller's transaction."""
    sequences = dict(conn.execute("SELECT name, seq FROM main.sqlite_sequence").fetchall())
    for table in OLD_COLUMNS:
        # The order of the rows says which was imported first, so they keep their numbers.
        conn.execute(f"CREATE TEMP TABLE old_{table} AS SELECT rowid AS old_rowid, * FROM main.{table}")
    rules = list(_accounts_of_rules(conn))
    for table in OLD_COLUMNS:
        conn.execute(f"DROP TABLE main.{table}")
    for statement in _new_schema():
        conn.execute(statement)

    conn.execute("INSERT INTO people (name) VALUES ('Me')")
    account_id = (
        "(SELECT a.id FROM temp.old_accounts a WHERE a.institution = old.institution AND a.account_name = old.account_name)"
    )
    changed = {
        "accounts": {"short_name": "account_name", "owner_id": str(first_person(conn)), "savings_of": "NULL"},
        "source_files": {"account_id": account_id},
        "transactions": {"account_id": account_id},
    }
    for table in OLD_COLUMNS:
        if table != "category_rules":
            columns = NEW_COLUMNS[table]
            values = [changed.get(table, {}).get(column, column) for column in columns]
            conn.execute(
                f"INSERT INTO main.{table} (rowid, {', '.join(columns)}) "
                f"SELECT old_rowid, {', '.join(values)} FROM temp.old_{table} old ORDER BY old_rowid"
            )
    _convert_rules(conn, rules)
    _link_savings(conn)
    conn.execute("UPDATE schema_versions SET version = ?", (NEW_VERSION,))
    for table, last in sequences.items():  # so that the ID of a deleted row isn't used again
        if conn.execute("UPDATE main.sqlite_sequence SET seq = MAX(seq, ?) WHERE name = ?", (last, table)).rowcount == 0:
            conn.execute("INSERT INTO main.sqlite_sequence (name, seq) VALUES (?, ?)", (table, last))
    for table in OLD_COLUMNS:
        conn.execute(f"DROP TABLE temp.old_{table}")


def _convert_rules(conn: sqlite3.Connection, rules: list[tuple[int, list[int] | None]]) -> None:
    """A rule that only has the account's name becomes one rule for each account with that name.

    Among equal priorities the older rule wins. So the new ones stand where the old one did, and
    the IDs of all rules after it move up.
    """
    columns = [column for column in NEW_COLUMNS["category_rules"] if column != "rule_id"]
    moved = 0
    for rule_id, accounts in rules:
        values = {
            "when_account_id": "?1",
            # The account says which bank it is.
            "when_institution": "when_institution" if accounts is None else "NULL",
        }
        for number, account_id in enumerate([None] if accounts is None else accounts):
            moved += number > 0
            conn.execute(
                f"INSERT INTO main.category_rules (rule_id, {', '.join(columns)}) "
                f"SELECT ?2, {', '.join(values.get(column, column) for column in columns)} "
                "FROM temp.old_category_rules WHERE rule_id = ?3",
                (account_id, rule_id + moved, rule_id),
            )


def _link_savings(conn: sqlite3.Connection) -> None:
    """SoFi statements also have the rows of a savings account, which is found by its name."""
    accounts = {row[1]: row for row in conn.execute(
        "SELECT id, short_name, statement_type FROM accounts WHERE institution = 'sofi' ORDER BY id"
    )}
    for account_id, name, kind in accounts.values():
        part = accounts.get(savings_short_name(name))
        if _type(kind, name) == "sofi_bank" and part and _type(part[2], part[1]) is None:
            conn.execute("UPDATE accounts SET savings_of = ? WHERE id = ?", (account_id, part[0]))


def _type(statement_type: str | None, short_name: str) -> str | None:
    return statement_type if statement_type in STATEMENT_TYPES else default_statement_type("sofi", short_name)


# --- The comparison -------------------------------------------------------------

Facts = dict[str, list[tuple]]


def read_facts(conn: sqlite3.Connection) -> Facts:
    """Everything that has to be the same before and after, with accounts written as bank/name."""
    old = read_version(conn) == OLD_VERSION
    name = "account_name" if old else "short_name"
    slugs = {row[0]: f"{row[1]}/{row[2]}" for row in conn.execute(f"SELECT id, institution, {name} FROM accounts ORDER BY id")}

    def rows(table: str, *leave_out: str) -> list[tuple]:
        columns = [column for column in NEW_COLUMNS[table] if column not in leave_out]
        return [tuple(row) for row in conn.execute(f"SELECT rowid, {', '.join(columns)} FROM {table} ORDER BY rowid")]

    def accounts_of(table: str, key: str) -> list[tuple]:
        if old:
            return [tuple(r) for r in conn.execute(f"SELECT {key}, institution || '/' || account_name FROM {table} ORDER BY 1")]
        if table == "statements":
            return [(r[0], slugs[r[1]]) for r in conn.execute(
                "SELECT s.id, f.account_id FROM statements s JOIN source_files f ON f.file_hash = s.source_file_hash ORDER BY 1"
            )]
        return [(r[0], slugs[r[1]]) for r in conn.execute(f"SELECT {key}, account_id FROM {table} ORDER BY 1")]

    facts = {
        "transactions": rows("transactions", "account_id"),
        "accounts of transactions": accounts_of("transactions", "transaction_id"),
        "statement files": rows("source_files", "account_id"),
        "accounts of statement files": accounts_of("source_files", "file_hash"),
        "statements": rows("statements"),
        "accounts of statements": accounts_of("statements", "id"),
        "source rows": rows("raw_transactions"),
        "accounts": [tuple(r) for r in conn.execute(
            f"SELECT id, institution, {name}, statement_type, display_name, opened_date, closed_date FROM accounts ORDER BY id"
        )],
        "account numbers": rows("account_numbers"),
        "merchant rules": rows("merchant_rules"),
        "category rules": _read_rules(conn, old, slugs),
        "merchant corrections": rows("merchant_overrides"),
        "category corrections": rows("category_overrides"),
        "answers about different purchases": rows("different_transactions"),
        "removed files": rows("removed_files"),
        "accounts elsewhere": rows("internal_counterparties"),
        "state of the rules": rows("pipeline_meta"),
    }
    return facts | _read_totals(conn, dict(facts["accounts of transactions"]))


def _read_rules(conn: sqlite3.Connection, old: bool, slugs: dict[int, str]) -> list[tuple]:
    """The category rules in the order in which they apply, one for each account they name."""
    columns = [
        column for column in NEW_COLUMNS["category_rules"]
        if column not in ("rule_id", "when_institution", "when_account_id")
    ]
    result = []
    for row in conn.execute(
        f"SELECT when_institution, {'when_account_name' if old else 'when_account_id'}, {', '.join(columns)} "
        f"FROM category_rules ORDER BY {store.RULE_ORDER}"
    ):
        bank, account, *rest = row
        if not account:
            places = [(bank, None)]
        elif old:
            places = [
                (None, slug) for slug in slugs.values()
                if slug.partition("/")[2] == account and (not bank or slug.partition("/")[0] == bank)
            ]
        else:
            places = [(bank, slugs[account])]
        result += [(*place, *rest) for place in places]
    return result


def _read_totals(conn: sqlite3.Connection, accounts: dict[str, str]) -> Facts:
    """Income, expenses and spending by category, for all time, each month and each account."""
    sums: dict[tuple, list[float]] = defaultdict(list)
    for transaction_id, month, category, amount, flow, counted, card, paid_back in conn.execute(
        f"SELECT transaction_id, substr(transaction_date, 1, 7), COALESCE(category_normalized, ''), amount, "
        f"{queries.NOT_INTERNAL_FLOW}, {queries.NOT_DOUBLE_COUNTED}, {queries.NOT_UNPAIRED_CC_PAYMENT_CREDIT}, "
        f"{queries.REIMBURSEMENT_IN_AMOUNT} FROM transactions"
    ):
        for scope in (("all",), ("month", month), ("account", accounts[transaction_id])):
            if flow and amount > 0 and not paid_back and card:
                sums["income", *scope].append(amount)
            if flow and (amount < 0 or paid_back):
                sums["expenses", *scope].append(-amount)
            if counted and (amount < 0 or paid_back):
                sums["category", category, *scope].append(-amount)
    totals: Facts = {"income and expenses": [], "category totals": []}
    for key, amounts in sorted(sums.items()):
        totals["category totals" if key[0] == "category" else "income and expenses"].append((*key, math.fsum(amounts)))
    return totals


def _problems(conn: sqlite3.Connection, before: Facts) -> Iterator[tuple[str, int, bool]]:
    """Each check with a count and whether it passed."""
    after = read_facts(conn)
    for name, expected in before.items():
        yield name, len(expected), list(map(repr, after[name])) == list(map(repr, expected))
    savings = {row[0] for row in conn.execute("SELECT id FROM accounts WHERE savings_of IS NOT NULL")}
    apart = conn.execute(
        "SELECT DISTINCT t.account_id FROM transactions t JOIN source_files f ON f.file_hash = t.source_file_hash "
        "WHERE t.account_type = 'savings' AND t.account_id != f.account_id"
    ).fetchall()
    yield "savings accounts linked", len(savings), {row[0] for row in apart} <= savings
    owners = conn.execute("SELECT DISTINCT owner_id FROM accounts").fetchall()
    people = conn.execute("SELECT id, name FROM people").fetchall()
    yield "people", len(people), len(people) == 1 and owners in ([], [(people[0][0],)])
    yield "tables as in a new ledger", len(NEW_OBJECTS), _objects(conn) == NEW_OBJECTS and read_version(conn) == NEW_VERSION
    yield "broken references", *_none(conn.execute("PRAGMA foreign_key_check").fetchall())
    yield "integrity check", 1, conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]


def _none(rows: list) -> tuple[int, bool]:
    return len(rows), not rows


def convert_and_compare(db: Path, say: Callable[[str], Any]) -> None:
    """Convert a database if everything is the same afterwards. If not, it stays as it was."""
    with closing(sqlite3.connect(db, timeout=0, isolation_level=None)) as conn:
        conn.execute("PRAGMA temp_store=MEMORY")  # no copies of the rows in other files
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute("BEGIN IMMEDIATE")
        try:
            before = read_facts(conn)
            rules = _count(conn, "category_rules")
            convert(conn)
            failed = 0
            for name, count, passed in _problems(conn, before):
                say(f"  {'pass' if passed else 'FAIL'}  {name}: {count}")
                failed += not passed
            if added := _count(conn, "category_rules") - rules:
                say(f"  note  {added} category rule(s) were added, because a rule named accounts at several banks")
            if failed:
                raise Stop(f"{failed} check(s) failed.")
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise


# --- The three modes ------------------------------------------------------------


_PRIVATE, _COPY = "ledgerlift-try-", "copy.sqlite"


@contextmanager
def _private_folder() -> Iterator[Path]:
    """A folder that only this user can open. It is locked while it is in use."""
    folder = Path(tempfile.mkdtemp(prefix=_PRIVATE))
    try:
        with writer_lock(folder / _COPY):
            try:
                yield folder
            finally:
                _empty(folder)
    finally:
        shutil.rmtree(folder)


def _empty(folder: Path) -> None:
    """The lock goes last, because it is what makes the folder known as ours."""
    for path in folder.iterdir():
        if path != lock_path(folder / _COPY):
            shutil.rmtree(path) if path.is_dir() else path.unlink()


def delete_leftovers(say: Callable[[str], Any]) -> None:
    """Delete the private copies of earlier runs that were killed."""
    for folder in Path(tempfile.gettempdir()).glob(f"{_PRIVATE}*"):
        try:
            if folder.is_symlink() or not lock_path(folder / _COPY).is_file():
                continue  # not made by this script
            if hasattr(os, "getuid") and folder.stat().st_uid != os.getuid():
                continue
            with writer_lock(folder / _COPY):
                _empty(folder)
            shutil.rmtree(folder)
            say(f"Deleted a private copy that an interrupted run had left: {folder}")
        except LedgerInUseError:
            say(f"Another run is using its private copy: {folder}")
        except OSError as exc:
            say(f"A private copy of an earlier run couldn't be deleted ({type(exc).__name__}). Delete it yourself: {folder}")


def try_conversion(ledger: Path, say: Callable[[str], Any]) -> None:
    with _private_folder() as folder:
        say(f"Private copy:    {folder} (deleted at the end, or by the next run if this one is killed)")
        snapshot(ledger, folder / _COPY)
        say("Converting the private copy:")
        convert_and_compare(folder / _COPY, say)
        _write_vault(folder / _COPY, folder / "vault")


def _write_vault(db: Path, vault: Path) -> None:
    with closing(store.get_connection(db)) as conn:
        store._write_vault_yamls(conn, vault)


def save_copy(ledger: Path, vault: Path | None, backups: Path) -> Path:
    """Keep the ledger and the YAML files as they are now, with a list of the statement files."""
    complete = backups / f"before-household-{datetime.now():%Y%m%d-%H%M%S-%f}"
    folder = complete.with_name(complete.name + "-incomplete")
    folder.mkdir(parents=True, mode=0o700)
    snapshot(ledger, folder / ledger.name)
    with closing(open_for_reading(ledger)) as live, closing(open_for_reading(folder / ledger.name)) as copy:
        if read_facts(live) != read_facts(copy):
            raise Stop("The safety copy isn't the same as the ledger.")
        files = live.execute("SELECT file_hash, relative_path FROM source_files ORDER BY relative_path").fetchall()
    (folder / "statement-files.txt").write_text("".join(f"{h}  {path}\n" for h, path in files), encoding="utf-8")
    for path in sorted([*vault.glob("*.yaml"), *vault.glob("*.yml")]) if vault else []:
        shutil.copy2(path, folder / path.name)
        if (folder / path.name).read_bytes() != path.read_bytes():
            raise Stop("The safety copy of the rule files isn't the same.")
    return folder.rename(complete)


def run(mode: str, ledger: Path, raw: Path, vault: Path | None, backups: Path | None, say: Callable[[str], Any]) -> None:
    delete_leftovers(say)
    say(f"Ledger:          {ledger}")
    say(f"Statement files: {raw}")
    say(f"Rule files:      {vault or 'none'}")
    if not ledger.is_file():
        raise Stop("There is no ledger at this path.")
    for folder in filter(None, (raw, vault)):
        if not folder.is_dir():
            raise Stop(f"There is no folder {folder}.")
    if vault is None and any((ledger.parent / name).exists() for name in store.RULE_FILES):
        raise Stop("There are rule files next to this ledger. Name their folder with --vault.")

    # An open app has its lock file here. Without one there is nothing to wait for, and reading
    # needs no lock of its own, so only --apply makes the file.
    with writer_lock(ledger) if mode == "apply" or lock_path(ledger).exists() else nullcontext():
        with closing(open_for_reading(ledger)) as conn:
            if reasons := reasons_to_stop(conn, raw):
                raise Stop("This is in the way:\n" + "\n".join(f"  - {reason}" for reason in reasons))
        if mode == "check":
            say("Nothing is in the way.")
            return
        try_conversion(ledger, say)
        if mode == "try":
            say("The copy was converted and deleted. Nothing was changed.")
            return
        folder = save_copy(ledger, vault, backups)
        say(f"Safety copy:     {folder}")
        say("Converting the ledger:")
        convert_and_compare(ledger, say)
        say("The ledger is converted.")
        if vault is not None:
            try:
                _write_vault(ledger, vault)
                say("The rule files were written again.")
            except Exception as exc:  # the ledger is right, so this isn't a failure of the conversion
                say(f"The rule files couldn't be written ({type(exc).__name__}). LedgerLift writes them at its next refresh.")


def _state(ledger: Path) -> str:
    try:
        with closing(open_for_reading(ledger)) as conn:
            if read_version(conn) == NEW_VERSION:
                return "The ledger has the new schema."
    except Exception:
        pass
    return "The ledger was not changed."


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    modes = parser.add_mutually_exclusive_group(required=True)
    for mode in ("check", "try", "apply"):
        modes.add_argument(f"--{mode}", action="store_const", const=mode, dest="mode")
    parser.add_argument("--ledger", type=Path, required=True, help="the database, usually ledgerlift.sqlite")
    parser.add_argument("--raw", type=Path, required=True, help="the folder with the imported statement files")
    parser.add_argument("--vault", type=Path, help="the folder with the YAML rule files, if there is one")
    parser.add_argument("--backups", type=Path, help="where to put the safety copy (for --apply)")
    options = parser.parse_args(arguments)
    if options.mode == "apply" and options.backups is None:
        parser.error("--apply needs --backups")
    paths = [path and path.expanduser().resolve() for path in (options.ledger, options.raw, options.vault, options.backups)]

    def stop(*_: object) -> None:
        raise SystemExit(143)

    for name in ("SIGTERM", "SIGHUP"):  # so that the private copy is deleted
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), stop)
    try:
        run(options.mode, *paths, say=lambda text: print(text, flush=True))
    except Exception as exc:
        # Other messages could have something from the ledger in them.
        expected = isinstance(exc, (Stop, LedgerInUseError, SchemaError))
        print(exc if expected else f"This didn't work ({type(exc).__name__}).", file=sys.stderr)
        print(_state(paths[0]), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    os.umask(0o077)  # nothing this writes is for other users
    sys.exit(main())
