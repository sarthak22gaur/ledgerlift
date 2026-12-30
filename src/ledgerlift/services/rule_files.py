"""Move rules, overrides and account mappings between the ledger and YAML files."""

from __future__ import annotations

import io
import logging
import re
import sqlite3
import tempfile
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from ledgerlift import accounts, store

logger = logging.getLogger(__name__)

_HEADER = (
    "# Exported from LedgerLift SQLite store.\n"
    "# Rows with _source: base are auto-seeded and do not need to be checked in.\n"
)


class RuleFileError(Exception):
    """A rule file could not be read or imported."""


class UnclearKind(RuleFileError):
    """Neither the name nor the content of a file says which of these kinds it is."""

    def __init__(self, kinds: tuple[str, ...]) -> None:
        super().__init__(f"This could be any of {', '.join(kinds)}. Give the file one of these names.")
        self.kinds = kinds


def _present(values: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in values.items() if v is not None}


def export_rules(conn: sqlite3.Connection, folder: Path) -> dict[str, int]:
    """Write one YAML file per kind of rule. Returns the entry count per file."""
    merchants = [
        {
            "id": r["id"],
            "priority": r["priority"],
            "match": {"type": r["match"]["type"], "pattern": r["match"]["pattern"]},
            "canonical_merchant": r["canonical_merchant"],
            **({"category": r["category"]} if r["category"] else {}),
            **({"subcategory": r["subcategory"]} if r["subcategory"] else {}),
            "_source": r["source"],
        }
        for r in store.list_merchant_rules(conn)
    ]
    slugs = {account.id: account.slug for account in accounts.list_accounts(conn)}
    categories = [
        {
            "id": r["id"],
            "priority": r["priority"],
            "when": _present({
                **{key: value for key, value in r["when"].items() if key != "account_id"},
                "account": slugs.get(r["when"]["account_id"]),
            }),
            "assign": _present(r["assign"]),
            "_source": r["source"],
        }
        for r in store.list_category_rules(conn)
    ]
    contents = {
        "merchants.yaml": (_HEADER, {"rules": merchants}),
        "categories.yaml": (_HEADER, {"rules": categories}),
        "merchant_overrides.yaml": ("", {"overrides": store.list_merchant_overrides(conn)}),
        "category_overrides.yaml": ("", {"overrides": store.list_category_overrides(conn)}),
        "accounts.yaml": ("", accounts.to_yaml(conn)),
        "internal_counterparties.yaml": ("", {"counterparties": store.list_internal_counterparties(conn)}),
    }
    folder.mkdir(parents=True, exist_ok=True)
    for filename, (header, data) in contents.items():
        text = yaml.dump(data, allow_unicode=True, sort_keys=False)
        (folder / filename).write_text(header + text, encoding="utf-8")
    return {filename: len(data[store.RULE_FILES[filename][0]]) for filename, (_, data) in contents.items()}


def _read(path: Path) -> Any:
    try:
        with open(path, encoding="utf-8") as fh:
            return yaml.safe_load(fh)
    except Exception as exc:
        raise RuleFileError(f"Failed to read {path}: {exc}") from exc


def _known_name(name: str) -> str | None:
    """The usual name of a rule file, also if a browser or Finder added to it, as in "accounts (1).yaml"."""
    match = re.fullmatch(r"([a-z_]+?)(?:[ _-]*(?:\(\d+\)|copy|\d+))*\.ya?ml", name.lower())
    known = f"{match[1]}.yaml" if match else None
    return known if known in store.RULE_FILES else None


def _detect_kind(path: Path, data: Any) -> str:
    # Exported override files of both kinds have the same keys, so the name decides first.
    known = _known_name(path.name)
    if known and store.RULE_FILES[known][0] in data:
        return known
    if "rules" in data:
        kinds = {"merchants.yaml" if "canonical_merchant" in str(r) else "categories.yaml" for r in data["rules"] or []}
        if len(kinds) == 1:
            return kinds.pop()
        raise UnclearKind(("merchants.yaml", "categories.yaml"))
    if "overrides" in data:
        raise UnclearKind(("merchant_overrides.yaml", "category_overrides.yaml"))
    if "accounts" in data:
        return "accounts.yaml"
    if "counterparties" in data:
        return "internal_counterparties.yaml"
    raise RuleFileError(
        f"Cannot detect kind from {path.name}. Expected top-level key: "
        "rules, overrides, accounts, or counterparties."
    )


def import_rule_file(conn: sqlite3.Connection, path: Path) -> tuple[str, int]:
    """Add the entries of one YAML file. Returns the kind of file and the entry count."""
    data = _read(path)
    if data is None:
        raise RuleFileError(f"Empty or unparseable file: {path}")
    kind = _detect_kind(path, data)
    with conn:
        table = _LISTS[kind][1].split()[0]
        last = conn.execute(f"SELECT COALESCE(MAX(rowid), 0) FROM {table}").fetchone()[0]
        try:
            count = store.RULE_FILES[kind][2](conn, path)
        except ValueError as exc:
            raise RuleFileError(str(exc)) from exc
        if table in _RULE_COLUMNS:
            count -= _drop_known_rules(conn, table, last)
        store.mark_rules_changed(conn)
    return kind, count


# The columns that make two rules the same. Other kinds of entries have a key of their own.
_RULE_COLUMNS = {
    "merchant_rules": "id, priority, match_type, match_pattern, canonical_merchant, category, subcategory",
    "category_rules": (
        "id, priority, when_merchant_normalized, when_description_regex, when_transaction_type, "
        "when_direction, when_institution, when_account_id, assign_category, assign_subcategory, assign_confidence"
    ),
}


def _drop_known_rules(conn: sqlite3.Connection, table: str, last: int) -> int:
    """Take out the rules added after row `last` that were there already."""
    columns = _RULE_COLUMNS[table].split(", ")
    same = " AND ".join(f"old.{column} IS {table}.{column}" for column in columns)
    return conn.execute(
        f"DELETE FROM {table} WHERE rule_id > ? AND source = 'user' AND EXISTS "
        f"(SELECT 1 FROM {table} old WHERE old.rule_id <= ? AND old.source = 'user' AND {same})",
        (last, last),
    ).rowcount


# --- Files sent from the app ----------------------------------------------------

# File name -> (what to call its entries, the table and condition that hold the user's own).
_LISTS = {
    "merchants.yaml": ("Merchant rules", "merchant_rules WHERE source = 'user'"),
    "categories.yaml": ("Category rules", "category_rules WHERE source = 'user'"),
    "merchant_overrides.yaml": ("Merchant corrections", "merchant_overrides"),
    "category_overrides.yaml": ("Category corrections", "category_overrides"),
    "accounts.yaml": ("Accounts", "accounts"),
    "internal_counterparties.yaml": ("Your accounts elsewhere", "internal_counterparties"),
}
KINDS = {kind: label for kind, (label, _) in _LISTS.items()}
_MAX_CONTENT = 50 * 2**20


def export_zip(conn: sqlite3.Connection) -> bytes:
    """The files of export_rules in one zip."""
    content = io.BytesIO()
    with tempfile.TemporaryDirectory(prefix="ledgerlift-") as tmp, zipfile.ZipFile(content, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in export_rules(conn, Path(tmp)):
            zf.write(Path(tmp) / name, name)
    return content.getvalue()


def _unpack(name: str, content: bytes, folder: Path, kind: str | None) -> None:
    """Put the rule files of an upload into a folder, under their usual names."""
    if len(content) > _MAX_CONTENT:
        raise RuleFileError("This file is too large to be a rules file.")
    if not zipfile.is_zipfile(io.BytesIO(content)):
        path = folder / (PurePosixPath(name).name or "rules.yaml")
        path.write_bytes(content)
        try:
            data = _read(path)
            data = data if isinstance(data, dict) else {}
            if kind is None or store.RULE_FILES[kind][0] not in data:
                kind = _detect_kind(path, data)
        except UnclearKind:
            raise
        except RuleFileError as exc:
            raise RuleFileError("This isn't a LedgerLift rules file.") from exc
        if path.name != kind:
            path.rename(folder / kind)
        return
    with zipfile.ZipFile(io.BytesIO(content)) as zf:
        for entry in zf.infolist():
            path = PurePosixPath(entry.filename)
            known = _known_name(path.name)
            if known is None or "__MACOSX" in path.parts:
                continue
            if (folder / known).exists() or entry.file_size > _MAX_CONTENT:
                raise RuleFileError(f"This zip has more than one {known}, or it is too large.")
            (folder / known).write_bytes(zf.read(entry))
    if not any(folder.iterdir()):
        raise RuleFileError("There are no LedgerLift rules in this zip.")


def import_upload(
    conn: sqlite3.Connection, name: str, content: bytes, keep: bool, kind: str | None = None
) -> list[dict[str, Any]]:
    """Replace each kind of rule that a YAML file or an exported zip has. Other kinds stay.

    Returns how many entries of the user's own each kind had and has. With keep=False
    everything is undone, so that this can be shown first. `kind` is what the user said the
    file is, after UnclearKind.
    """
    def counts() -> dict[str, int]:
        return {kind: conn.execute(f"SELECT COUNT(*) FROM {rows}").fetchone()[0] for kind, (_, rows) in _LISTS.items()}

    with tempfile.TemporaryDirectory(prefix="ledgerlift-") as tmp:
        try:
            _unpack(name, content, Path(tmp), kind)
            with store.transaction(conn, keep):
                before = counts()
                found = store.replace_rules(conn, Path(tmp))
                after = counts()
        except RuleFileError as exc:
            logger.info("A rules file was refused: %s", exc)
            raise
        except accounts.AccountError as exc:
            logger.info("A rules file was refused: %s", exc)
            raise RuleFileError(f"{exc} Nothing was changed.") from exc
        except Exception as exc:
            logger.info("A rules file was refused", exc_info=True)
            raise RuleFileError("This file couldn't be read as LedgerLift rules. Nothing was changed.") from exc
    return [
        {"label": _LISTS[kind][0], "current": before[kind], "new": after[kind]}
        for kind, count in found.items() if count is not None
    ]


def add_accounts(conn: sqlite3.Connection, path: Path) -> tuple[int, int]:
    """Add the people, accounts and numbers of an accounts.yaml that aren't there yet.

    Returns how many accounts the file has, and how many of those added something.
    """
    data = _read(path)
    if not data or "accounts" not in data:
        raise RuleFileError(f"No 'accounts:' key found in {path}")
    try:
        people, entries = accounts.read_yaml(data)
        with conn:
            names = {name.lower() for name in accounts.list_people(conn).values()}
            accounts.save_people(conn, [person for person in people if str(person["name"]).strip().lower() not in names])
            known = {account.slug: account for account in accounts.list_accounts(conn)}
            if not known:  # a new ledger, whose one person is only a stand-in
                accounts.forget_other_people(conn, people)
            new = [entry for entry in entries if entry["account"] not in known]
            accounts.save_entries(conn, new)
            changed = len(new)
            for entry in entries:
                if account := known.get(entry["account"]):
                    numbers = [number for number in entry.get("numbers") or [] if number.get("last4") is not None]
                    changed += accounts.add_entry_numbers(conn, account.id, {"numbers": numbers}) > 0
            if changed:
                store.mark_rules_changed(conn)
    except accounts.AccountError as exc:
        raise RuleFileError(str(exc)) from exc
    return len(entries), changed
