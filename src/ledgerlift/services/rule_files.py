"""Move rules, overrides and account mappings between the ledger and YAML files."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import yaml

from ledgerlift import store

_HEADER = (
    "# Exported from LedgerLift SQLite store.\n"
    "# Rows with _source: base are auto-seeded and do not need to be checked in.\n"
)


class RuleFileError(Exception):
    """A rule file could not be read or imported."""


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
    categories = [
        {
            "id": r["id"],
            "priority": r["priority"],
            "when": _present(r["when"]),
            "assign": _present(r["assign"]),
            "_source": r["source"],
        }
        for r in store.list_category_rules(conn)
    ]
    accounts = [_present(dict(row)) for row in conn.execute("SELECT * FROM accounts")]
    contents = {
        "merchants.yaml": (_HEADER, "rules", merchants),
        "categories.yaml": (_HEADER, "rules", categories),
        "merchant_overrides.yaml": ("", "overrides", store.list_merchant_overrides(conn)),
        "category_overrides.yaml": ("", "overrides", store.list_category_overrides(conn)),
        "accounts.yaml": ("", "accounts", accounts),
        "internal_counterparties.yaml": (
            "", "counterparties", store.list_internal_counterparties(conn),
        ),
    }
    folder.mkdir(parents=True, exist_ok=True)
    for filename, (header, key, entries) in contents.items():
        text = yaml.dump({key: entries}, allow_unicode=True, sort_keys=False)
        (folder / filename).write_text(header + text, encoding="utf-8")
    return {filename: len(entries) for filename, (_, _, entries) in contents.items()}


def _read(path: Path) -> Any:
    try:
        with open(path, encoding="utf-8") as fh:
            return yaml.safe_load(fh)
    except Exception as exc:
        raise RuleFileError(f"Failed to read {path}: {exc}") from exc


def _detect_kind(path: Path, data: Any) -> str:
    # Exported override files of both kinds have the same keys, so the name decides first.
    if path.name in store.RULE_FILES and store.RULE_FILES[path.name][0] in data:
        return path.name
    if "rules" in data:
        is_merchant = any("canonical_merchant" in str(r) for r in data["rules"] or [])
        return "merchants.yaml" if is_merchant else "categories.yaml"
    if "overrides" in data:
        is_merchant = any(e.get("merchant") or e.get("canonical_merchant") for e in data["overrides"] or [])
        return "merchant_overrides.yaml" if is_merchant else "category_overrides.yaml"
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
        count = store.RULE_FILES[kind][2](conn, path)
        store.mark_rules_changed(conn)
    return kind, count


def read_accounts(path: Path) -> list[dict[str, Any]]:
    data = _read(path)
    if not data or "accounts" not in data:
        raise RuleFileError(f"No 'accounts:' key found in {path}")
    return list(data["accounts"])


def add_accounts(conn: sqlite3.Connection, entries: list[dict[str, Any]]) -> int:
    """Add account mappings that aren't there yet. Returns how many were added."""

    def text(entry: dict[str, Any], key: str) -> str | None:
        return str(entry[key]) if entry.get(key) is not None else None

    with conn:
        added = conn.executemany(
            "INSERT OR IGNORE INTO accounts (last4, institution, account_name, opened_date, closed_date) "
            "VALUES (?, ?, ?, ?, ?)",
            [
                (
                    text(entry, "last4"),
                    entry.get("institution", ""),
                    entry.get("account_name") or entry.get("account", ""),
                    text(entry, "opened_date"),
                    text(entry, "closed_date"),
                )
                for entry in entries
            ],
        ).rowcount
        if added:
            store.mark_rules_changed(conn)
    return added
