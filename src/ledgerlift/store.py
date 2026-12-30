from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml

from ledgerlift import migrations
from ledgerlift.migrations import CURRENT_SCHEMA_VERSION
from ledgerlift.paths import DB_ENV_VAR, Paths, read_resource, resolve_paths

logger = logging.getLogger(__name__)


def resolve_db_path(db_path: Path | None = None) -> Path:
    """Return the resolved path: explicit arg > $LEDGERLIFT_DB > $LEDGERLIFT_VAULT/ledgerlift.sqlite > home folder."""
    if db_path is not None:
        return Path(db_path).expanduser().resolve()
    return resolve_paths().db


_connection_cache: dict[Path, sqlite3.Connection] = {}


def get_connection(db_path: Path | None = None) -> sqlite3.Connection:
    """Return a cached sqlite3.Connection. Explicit db_path bypasses the cache (test isolation)."""
    resolved = resolve_db_path(db_path)

    if db_path is not None:
        conn = _open_connection(resolved)
        return conn

    if resolved not in _connection_cache:
        _connection_cache[resolved] = _open_connection(resolved)
    return _connection_cache[resolved]


def _open_connection(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def close_connections() -> None:
    """Close every cached connection so the database file can be moved."""
    while _connection_cache:
        _connection_cache.popitem()[1].close()


_PIPELINE_META_DEFAULTS: dict[str, str] = {
    "enrichment_dirty": "0",
    "schema_initialized_at": "",  # filled in at init time
    "last_enriched_at": "",
}


def _init_pipeline_meta(conn: sqlite3.Connection) -> None:
    now = datetime.now(timezone.utc).isoformat()
    rows: list[tuple[str, str]] = [
        ("enrichment_dirty", "0"),
        ("schema_initialized_at", now),
        ("last_enriched_at", ""),
    ]
    conn.executemany(
        "INSERT OR IGNORE INTO pipeline_meta(key, value) VALUES (?, ?)",
        rows,
    )
    conn.commit()


def _load_yaml(path: Path) -> Any:
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _seed_base_rules(conn: sqlite3.Connection) -> None:
    existing = conn.execute(
        "SELECT COUNT(*) FROM merchant_rules WHERE source='base'"
    ).fetchone()[0]
    if existing == 0:
        data = yaml.safe_load(read_resource("resources/merchants.base.yaml"))
        raw_rules: list[dict[str, Any]] = data.get("rules", []) if data else []

        deduped: dict[str, dict[str, Any]] = {}
        for rule in raw_rules:
            deduped[rule["id"]] = rule

        rows = []
        for rule in deduped.values():
            match = rule.get("match", {})
            rows.append(
                (
                    rule["id"],
                    rule.get("priority", 0),
                    match.get("type", ""),
                    match.get("pattern", ""),
                    rule.get("canonical_merchant", ""),
                    rule.get("category"),
                    rule.get("subcategory"),
                    "base",
                )
            )

        conn.executemany(
            """
            INSERT INTO merchant_rules
                (id, priority, match_type, match_pattern, canonical_merchant,
                 category, subcategory, source)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        conn.commit()

    existing_cat = conn.execute(
        "SELECT COUNT(*) FROM category_rules WHERE source='base'"
    ).fetchone()[0]
    if existing_cat == 0:
        data = yaml.safe_load(read_resource("resources/categories.base.yaml"))
        raw_rules = data.get("rules", []) if data else []

        deduped = {}
        for rule in raw_rules:
            deduped[rule["id"]] = rule

        rows_cat = []
        for rule in deduped.values():
            when = rule.get("when", {})
            assign = rule.get("assign", {})
            merchant_normalized = when.get("merchant_normalized")
            if isinstance(merchant_normalized, list):
                merchant_normalized = json.dumps(merchant_normalized)

            txn_type = when.get("transaction_type")
            if isinstance(txn_type, list):
                txn_type = json.dumps(txn_type)
            elif isinstance(txn_type, str):
                txn_type = json.dumps([txn_type])

            rows_cat.append(
                (
                    rule["id"],
                    rule.get("priority", 0),
                    merchant_normalized,
                    when.get("description_regex"),
                    txn_type,
                    when.get("direction"),
                    when.get("institution"),
                    when.get("account_name"),
                    assign.get("category", ""),
                    assign.get("subcategory"),
                    assign.get("confidence"),
                    "base",
                )
            )

        conn.executemany(
            """
            INSERT INTO category_rules
                (id, priority, when_merchant_normalized, when_description_regex,
                 when_transaction_type, when_direction, when_institution,
                 when_account_name, assign_category, assign_subcategory,
                 assign_confidence, source)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows_cat,
        )
        conn.commit()


def _seed_counterparties(conn: sqlite3.Connection, rules_dir: Path) -> None:
    counterparties_path = rules_dir / "internal_counterparties.yaml"
    if counterparties_path.exists():
        data = _load_yaml(counterparties_path)
        names: list[str] = data.get("counterparties", []) if data else []
        if names:
            conn.executemany(
                "INSERT OR IGNORE INTO internal_counterparties(name) VALUES (?)",
                [(n,) for n in names],
            )
            conn.commit()
    else:
        logger.info("internal_counterparties.yaml not found at %s — skipping seed", counterparties_path)


def _migrate_accounts_yaml(conn: sqlite3.Connection, rules_dir: Path) -> None:
    """One-shot migration: import accounts.yaml into the accounts table.

    Called from init_db() when a ledger is first set up.
    No-ops if:
      - accounts.yaml does not exist in the rules folder, OR
      - the accounts table already has rows (SQLite is already authoritative).
    """
    accounts_yaml_path = rules_dir / "accounts.yaml"

    if not accounts_yaml_path.exists():
        return

    count = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
    if count > 0:
        return

    try:
        data = _load_yaml(accounts_yaml_path)
    except Exception:
        logger.exception(
            "Failed to load %s. Fix it and run `ledgerlift accounts import`", accounts_yaml_path
        )
        return

    if not data or "accounts" not in data:
        return

    entries: list[dict[str, Any]] = list(data["accounts"])
    if not entries:
        return

    rows = []
    for entry in entries:
        rows.append((
            str(entry["last4"]) if entry.get("last4") is not None else None,
            entry.get("institution", ""),
            entry.get("account_name") or entry.get("account", ""),
            str(entry["opened_date"]) if entry.get("opened_date") is not None else None,
            str(entry["closed_date"]) if entry.get("closed_date") is not None else None,
        ))

    conn.executemany(
        """
        INSERT OR IGNORE INTO accounts (last4, institution, account_name, opened_date, closed_date)
        VALUES (?, ?, ?, ?, ?)
        """,
        rows,
    )
    conn.commit()

    migrated = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
    logger.info(
        "Migrated %d account(s) from %s into the SQLite accounts table. "
        "accounts.yaml is no longer read at runtime — edit accounts in the app or "
        "`ledgerlift accounts import`.",
        migrated,
        accounts_yaml_path,
    )


# The importers below leave the commit to their caller, so several files can share one transaction.


def _import_merchants_yaml(conn: sqlite3.Connection, path: Path) -> int:
    data = _load_yaml(path)
    if not data:
        return 0
    raw_rules: list[dict[str, Any]] = data.get("rules", [])
    rows = []
    for rule in raw_rules:
        source = rule.get("_source", "user")
        if source != "user":
            continue
        match = rule.get("match", {})
        rows.append((
            rule["id"],
            rule.get("priority", 0),
            match.get("type", ""),
            match.get("pattern", ""),
            rule.get("canonical_merchant", ""),
            rule.get("category"),
            rule.get("subcategory"),
            "user",
        ))
    if not rows:
        return 0
    conn.executemany(
        """
        INSERT INTO merchant_rules
            (id, priority, match_type, match_pattern, canonical_merchant,
             category, subcategory, source)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    return len(rows)


def _import_categories_yaml(conn: sqlite3.Connection, path: Path) -> int:
    data = _load_yaml(path)
    if not data:
        return 0
    raw_rules: list[dict[str, Any]] = data.get("rules", [])
    rows = []
    for rule in raw_rules:
        source = rule.get("_source", "user")
        if source != "user":
            continue
        when = rule.get("when", {})
        assign = rule.get("assign", {})
        merchant_normalized = when.get("merchant_normalized")
        if isinstance(merchant_normalized, list):
            merchant_normalized = json.dumps(merchant_normalized)
        txn_type = when.get("transaction_type")
        if isinstance(txn_type, list):
            txn_type = json.dumps(txn_type)
        elif isinstance(txn_type, str):
            txn_type = json.dumps([txn_type])
        rows.append((
            rule["id"],
            rule.get("priority", 0),
            merchant_normalized,
            when.get("description_regex"),
            txn_type,
            when.get("direction"),
            when.get("institution"),
            when.get("account_name"),
            assign.get("category", ""),
            assign.get("subcategory"),
            assign.get("confidence"),
            "user",
        ))
    if not rows:
        return 0
    conn.executemany(
        """
        INSERT INTO category_rules
            (id, priority, when_merchant_normalized, when_description_regex,
             when_transaction_type, when_direction, when_institution,
             when_account_name, assign_category, assign_subcategory,
             assign_confidence, source)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    return len(rows)


def _derived_override_id(fields: tuple) -> str:
    return "import:" + hashlib.sha256(json.dumps(fields, default=str).encode()).hexdigest()[:16]


def _import_overrides_yaml(conn: sqlite3.Connection, table: str, path: Path) -> int:
    data = _load_yaml(path)
    entries: list[dict[str, Any]] = (data.get("overrides") if data else None) or []
    by_id: dict[str, tuple] = {}
    for e in entries:
        fields = (
            e.get("pattern"),
            e.get("transaction_id"),
            e.get("merchant") or e.get("canonical_merchant"),  # older files use the second key
            e.get("category"),
            e.get("subcategory"),
        )
        # Older files have no id. Derive a stable one so the override can be edited and
        # importing the file again doesn't add it twice. The same goes for an id already
        # used in this file by a different override.
        override_id = str(e["id"]) if e.get("id") else _derived_override_id(fields)
        if by_id.get(override_id, fields) != fields:
            override_id = _derived_override_id(fields)
        while by_id.get(override_id, fields) != fields:
            override_id = _derived_override_id((override_id, *fields))
        by_id[override_id] = fields
    conn.executemany(
        f"INSERT INTO {table} (id, pattern, transaction_id, merchant, category, subcategory) "
        "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET pattern=excluded.pattern, "
        "transaction_id=excluded.transaction_id, merchant=excluded.merchant, "
        "category=excluded.category, subcategory=excluded.subcategory",
        [(override_id, *fields) for override_id, fields in by_id.items()],
    )
    return len(by_id)


def _import_merchant_overrides_yaml(conn: sqlite3.Connection, path: Path) -> int:
    return _import_overrides_yaml(conn, "merchant_overrides", path)


def _import_category_overrides_yaml(conn: sqlite3.Connection, path: Path) -> int:
    return _import_overrides_yaml(conn, "category_overrides", path)


def _import_accounts_yaml_from_path(conn: sqlite3.Connection, path: Path) -> int:
    data = _load_yaml(path)
    if not data or "accounts" not in data:
        return 0
    rows = []
    seen = set()
    for entry in data["accounts"] or []:
        last4 = str(entry["last4"]) if entry.get("last4") is not None else None
        key = (last4, entry.get("institution", ""), entry.get("account_name") or entry.get("account", ""))
        if last4 is not None and key in seen:
            logger.warning("%s lists %s/%s more than once; the last entry is used", path.name, *key[1:])
        seen.add(key)
        rows.append((
            *key,
            str(entry["opened_date"]) if entry.get("opened_date") is not None else None,
            str(entry["closed_date"]) if entry.get("closed_date") is not None else None,
        ))
    # Accounts without a last4 never conflict, so each entry adds a row.
    conn.executemany(
        "INSERT INTO accounts (last4, institution, account_name, opened_date, closed_date) VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(institution, account_name, last4) DO UPDATE SET "
        "opened_date=excluded.opened_date, closed_date=excluded.closed_date",
        rows,
    )
    return sum(1 for row in rows if row[0] is None) + sum(1 for key in seen if key[0] is not None)


def _import_counterparties_yaml(conn: sqlite3.Connection, path: Path) -> int:
    data = _load_yaml(path)
    if not data:
        return 0
    names: list[str] = data.get("counterparties", [])
    if not names:
        return 0
    cursor = conn.executemany(
        "INSERT OR IGNORE INTO internal_counterparties(name) VALUES (?)",
        [(n,) for n in names],
    )
    return cursor.rowcount  # names already present are not counted


# File name -> (top-level key, statement clearing what the file replaces, importer).
RULE_FILES = {
    "merchants.yaml": ("rules", "DELETE FROM merchant_rules WHERE source='user'", _import_merchants_yaml),
    "categories.yaml": ("rules", "DELETE FROM category_rules WHERE source='user'", _import_categories_yaml),
    "merchant_overrides.yaml": ("overrides", "DELETE FROM merchant_overrides", _import_merchant_overrides_yaml),
    "category_overrides.yaml": ("overrides", "DELETE FROM category_overrides", _import_category_overrides_yaml),
    "accounts.yaml": ("accounts", "DELETE FROM accounts", _import_accounts_yaml_from_path),
    "internal_counterparties.yaml": (
        "counterparties", "DELETE FROM internal_counterparties", _import_counterparties_yaml,
    ),
}


def import_rules_dir(conn: sqlite3.Connection, folder: Path) -> dict[str, int | None]:
    """Replace rules with the YAML files in a folder, all or nothing.

    Returns the entry count per file, or None for a file that isn't there.
    """
    counts: dict[str, int | None] = {}
    with conn:
        for filename, (key, clear_sql, importer) in RULE_FILES.items():
            path = folder / filename
            if not path.exists():
                counts[filename] = None
                continue
            data = _load_yaml(path)
            if not isinstance(data, dict) or key not in data:
                raise ValueError(f"{filename} has no top-level '{key}:' list")
            conn.execute(clear_sql)
            counts[filename] = importer(conn, path)
        if any(count is not None for count in counts.values()):
            mark_rules_changed(conn)
    return counts


def _import_vault_yamls(conn: sqlite3.Connection, vault: Path) -> None:
    mr_count = 0
    cr_count = 0
    mo_count = 0
    co_count = 0
    acc_count = 0
    ic_count = 0

    merchants_path = vault / "merchants.yaml"
    if merchants_path.exists():
        existing = conn.execute("SELECT COUNT(*) FROM merchant_rules WHERE source='user'").fetchone()[0]
        if existing == 0:
            mr_count = _import_merchants_yaml(conn, merchants_path)

    categories_path = vault / "categories.yaml"
    if categories_path.exists():
        existing = conn.execute("SELECT COUNT(*) FROM category_rules WHERE source='user'").fetchone()[0]
        if existing == 0:
            cr_count = _import_categories_yaml(conn, categories_path)

    mo_path = vault / "merchant_overrides.yaml"
    if mo_path.exists():
        existing = conn.execute("SELECT COUNT(*) FROM merchant_overrides").fetchone()[0]
        if existing == 0:
            mo_count = _import_merchant_overrides_yaml(conn, mo_path)

    co_path = vault / "category_overrides.yaml"
    if co_path.exists():
        existing = conn.execute("SELECT COUNT(*) FROM category_overrides").fetchone()[0]
        if existing == 0:
            co_count = _import_category_overrides_yaml(conn, co_path)

    acc_path = vault / "accounts.yaml"
    if acc_path.exists():
        existing = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
        if existing == 0:
            acc_count = _import_accounts_yaml_from_path(conn, acc_path)

    ic_path = vault / "internal_counterparties.yaml"
    if ic_path.exists():
        existing = conn.execute("SELECT COUNT(*) FROM internal_counterparties").fetchone()[0]
        if existing == 0:
            ic_count = _import_counterparties_yaml(conn, ic_path)

    if any([mr_count, cr_count, mo_count, co_count, acc_count, ic_count]):
        logger.info(
            "Auto-imported from vault: %d merchant rules, %d category rules, "
            "%d merchant overrides, %d category overrides, %d accounts, %d counterparties",
            mr_count, cr_count, mo_count, co_count, acc_count, ic_count,
        )


def _auto_export_vault(conn: sqlite3.Connection, paths: Paths) -> None:
    vault = paths.vault
    if vault is None or paths.db_env_var == DB_ENV_VAR:
        return

    try:
        _write_vault_yamls(conn, vault)
        logger.info("Vault YAMLs synced to %s", vault)
    except Exception:
        logger.warning("Vault YAML export failed — enrichment results are still saved", exc_info=True)


def _write_yaml(path: Path, data: dict[str, Any]) -> None:
    """Replace a file in one step, so that it is never half-written. Leave it alone if unchanged."""
    path = path.resolve()  # a link stays a link
    content = yaml.dump(data, allow_unicode=True, sort_keys=False).encode()
    if path.exists() and path.read_bytes() == content:
        return
    partial = path.with_name(path.name + ".partial")
    partial.write_bytes(content)
    if path.exists():
        shutil.copymode(path, partial)
    os.replace(partial, path)


def _write_vault_yamls(conn: sqlite3.Connection, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)

    mr_rows = conn.execute(
        """
        SELECT u.* FROM merchant_rules u
        WHERE u.source='user' AND NOT EXISTS (
            SELECT 1 FROM merchant_rules b
            WHERE b.source='base'
              AND b.id = u.id
              AND b.priority = u.priority
              AND b.match_type = u.match_type
              AND b.match_pattern = u.match_pattern
              AND b.canonical_merchant = u.canonical_merchant
              AND IFNULL(b.category,'') = IFNULL(u.category,'')
              AND IFNULL(b.subcategory,'') = IFNULL(u.subcategory,'')
        )
        """
    ).fetchall()
    mr_data: dict[str, Any] = {
        "rules": [
            {
                "id": r["id"],
                "priority": r["priority"],
                "match": {"type": r["match_type"], "pattern": r["match_pattern"]},
                "canonical_merchant": r["canonical_merchant"],
                **({"category": r["category"]} if r["category"] else {}),
                **({"subcategory": r["subcategory"]} if r["subcategory"] else {}),
            }
            for r in mr_rows
        ]
    }
    _write_yaml(out / "merchants.yaml", mr_data)

    cr_rows = conn.execute(
        """
        SELECT u.* FROM category_rules u
        WHERE u.source='user' AND NOT EXISTS (
            SELECT 1 FROM category_rules b
            WHERE b.source='base'
              AND b.id = u.id
              AND b.priority = u.priority
              AND IFNULL(b.when_merchant_normalized,'') = IFNULL(u.when_merchant_normalized,'')
              AND IFNULL(b.when_description_regex,'') = IFNULL(u.when_description_regex,'')
              AND IFNULL(b.when_transaction_type,'') = IFNULL(u.when_transaction_type,'')
              AND IFNULL(b.when_direction,'') = IFNULL(u.when_direction,'')
              AND IFNULL(b.when_institution,'') = IFNULL(u.when_institution,'')
              AND IFNULL(b.when_account_name,'') = IFNULL(u.when_account_name,'')
              AND b.assign_category = u.assign_category
              AND IFNULL(b.assign_subcategory,'') = IFNULL(u.assign_subcategory,'')
              AND IFNULL(b.assign_confidence,0) = IFNULL(u.assign_confidence,0)
        )
        """
    ).fetchall()
    cr_list = []
    for r in cr_rows:
        merchant_norm = r["when_merchant_normalized"]
        if merchant_norm:
            try:
                merchant_norm = json.loads(merchant_norm)
            except (json.JSONDecodeError, TypeError):
                merchant_norm = [merchant_norm]
        txn_type = r["when_transaction_type"]
        if txn_type:
            try:
                txn_type = json.loads(txn_type)
            except (json.JSONDecodeError, TypeError):
                txn_type = [txn_type]
        when = {k: v for k, v in {
            "merchant_normalized": merchant_norm,
            "description_regex": r["when_description_regex"],
            "transaction_type": txn_type,
            "direction": r["when_direction"],
            "institution": r["when_institution"],
            "account_name": r["when_account_name"],
        }.items() if v is not None}
        assign = {k: v for k, v in {
            "category": r["assign_category"],
            "subcategory": r["assign_subcategory"],
            "confidence": r["assign_confidence"],
        }.items() if v is not None}
        cr_list.append({"id": r["id"], "priority": r["priority"], "when": when, "assign": assign})
    cr_data: dict[str, Any] = {"rules": cr_list}
    _write_yaml(out / "categories.yaml", cr_data)

    mo_rows = conn.execute("SELECT * FROM merchant_overrides").fetchall()
    mo_data: dict[str, Any] = {"overrides": [dict(r) for r in mo_rows]}
    _write_yaml(out / "merchant_overrides.yaml", mo_data)

    co_rows = conn.execute("SELECT * FROM category_overrides").fetchall()
    co_data: dict[str, Any] = {"overrides": [dict(r) for r in co_rows]}
    _write_yaml(out / "category_overrides.yaml", co_data)

    acc_rows = conn.execute(
        "SELECT last4, institution, account_name, opened_date, closed_date FROM accounts"
    ).fetchall()
    acc_data: dict[str, Any] = {
        "accounts": [{k: v for k, v in dict(r).items() if v is not None} for r in acc_rows]
    }
    _write_yaml(out / "accounts.yaml", acc_data)

    ic_names = [r[0] for r in conn.execute("SELECT name FROM internal_counterparties").fetchall()]
    ic_data: dict[str, Any] = {"counterparties": ic_names}
    _write_yaml(out / "internal_counterparties.yaml", ic_data)


def init_db(db_path: Path | None = None, paths: Paths | None = None) -> Path:
    """Create, upgrade and seed the database. Raises SchemaError if it can't be used."""
    paths = paths or resolve_paths()
    resolved = resolve_db_path(db_path) if db_path is not None else paths.db

    if resolved.exists():
        # Checked before opening normally, which would switch the file to WAL mode.
        migrations.upgrade(resolved, paths.backups)

    with closing(_open_connection(resolved)) as conn:
        migrations.create_schema(conn)
        first_time = get_meta(conn, "schema_initialized_at") is None
        _seed_base_rules(conn)
        # Later runs must not import: an entry can be missing because it was deleted.
        if first_time:
            _seed_counterparties(conn, paths.rules)
            _migrate_accounts_yaml(conn, paths.rules)
            if paths.vault is not None:
                with conn:
                    _import_vault_yamls(conn, paths.vault)
        _init_pipeline_meta(conn)  # last, so that a failed first import is tried again

    return resolved


def reset_derived_state(conn: sqlite3.Connection) -> None:
    """Delete all derived pipeline state while preserving config and seeded rules."""
    conn.execute("DELETE FROM transactions")
    conn.execute("DELETE FROM raw_transactions")
    conn.execute("DELETE FROM statements")
    conn.execute("DELETE FROM source_files")
    conn.execute(
        "INSERT OR REPLACE INTO pipeline_meta (key, value) VALUES ('enrichment_dirty', '0')"
    )
    conn.execute(
        "INSERT OR REPLACE INTO pipeline_meta (key, value) VALUES ('last_enriched_at', '')"
    )
    conn.commit()


def reset_db(db_path: Path | None = None) -> Path:
    """Delete the database file and re-initialise from scratch."""
    resolved = resolve_db_path(db_path)

    if resolved in _connection_cache:
        try:
            _connection_cache.pop(resolved).close()
        except Exception:
            pass

    if resolved.exists():
        resolved.unlink()

    return init_db(db_path)


def upsert_source_file(
    conn: sqlite3.Connection,
    file_hash: str,
    relative_path: str,
    institution: str,
    account_name: str,
) -> None:
    conn.execute(
        """
        INSERT INTO source_files (file_hash, relative_path, institution, account_name,
                                  parse_status, enrich_status)
        VALUES (?, ?, ?, ?, 'pending', 'pending')
        ON CONFLICT(file_hash) DO UPDATE SET
            relative_path = excluded.relative_path
        """,
        (file_hash, relative_path, institution, account_name),
    )
    conn.commit()


def mark_source_file_parsed(
    conn: sqlite3.Connection,
    file_hash: str,
    now_iso: str,
) -> None:
    conn.execute(
        """
        UPDATE source_files
        SET parse_status = 'parsed', parsed_at = ?, parse_error = NULL, enrich_status = 'pending'
        WHERE file_hash = ?
        """,
        (now_iso, file_hash),
    )
    conn.commit()


def mark_source_file_failed(
    conn: sqlite3.Connection,
    file_hash: str,
    error: str,
    now_iso: str,
) -> None:
    conn.execute(
        """
        UPDATE source_files
        SET parse_status = 'failed', parsed_at = ?, parse_error = ?
        WHERE file_hash = ?
        """,
        (now_iso, error, file_hash),
    )
    conn.commit()


def mark_source_file_enriched(
    conn: sqlite3.Connection,
    file_hash: str,
    enriched_count: int,
    unresolved_merchant_count: int,
    unresolved_category_count: int,
    now_iso: str,
) -> None:
    conn.execute(
        """
        UPDATE source_files
        SET enrich_status = 'enriched', enriched_at = ?,
            enriched_transaction_count = ?,
            unresolved_merchant_count = ?,
            unresolved_category_count = ?
        WHERE file_hash = ?
        """,
        (now_iso, enriched_count, unresolved_merchant_count, unresolved_category_count, file_hash),
    )
    conn.commit()


def get_source_file(
    conn: sqlite3.Connection, file_hash: str
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM source_files WHERE file_hash = ?", (file_hash,)
    ).fetchone()


def list_source_files(
    conn: sqlite3.Connection,
    parse_status: str | None = None,
    institution: str | None = None,
    account_name: str | None = None,
) -> list[sqlite3.Row]:
    """Return source_files rows, optionally filtered."""
    clauses = []
    params: list[Any] = []
    if parse_status:
        clauses.append("parse_status = ?")
        params.append(parse_status)
    if institution:
        clauses.append("institution = ?")
        params.append(institution)
    if account_name:
        clauses.append("account_name = ?")
        params.append(account_name)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    return conn.execute(f"SELECT * FROM source_files {where}", params).fetchall()


# A failed new read keeps the file's earlier transactions, and rules still apply to those.
_ENRICHABLE = (
    "(parse_status = 'parsed' OR file_hash IN (SELECT source_file_hash FROM transactions))"
)


def list_enrichable_files(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute(f"SELECT * FROM source_files WHERE {_ENRICHABLE}").fetchall()


def upsert_transactions(
    conn: sqlite3.Connection,
    rows: list[dict[str, Any]],
) -> None:
    if not rows:
        return
    placeholders = ", ".join(["?"] * len(rows[0]))
    columns = ", ".join(rows[0].keys())
    conn.executemany(
        f"INSERT OR REPLACE INTO transactions ({columns}) VALUES ({placeholders})",
        [list(r.values()) for r in rows],
    )
    conn.commit()


def delete_transactions_for_file(
    conn: sqlite3.Connection, file_hash: str
) -> None:
    conn.execute(
        "DELETE FROM transactions WHERE source_file_hash = ?", (file_hash,)
    )
    conn.commit()


def list_transactions(
    conn: sqlite3.Connection,
    source_file_hash: str | None = None,
    enrich_status_filter: str | None = None,
) -> list[sqlite3.Row]:
    clauses = []
    params: list[Any] = []
    if source_file_hash:
        clauses.append("source_file_hash = ?")
        params.append(source_file_hash)
    if enrich_status_filter:
        clauses.append(
            "source_file_hash IN (SELECT file_hash FROM source_files WHERE enrich_status = ?)"
        )
        params.append(enrich_status_filter)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    return conn.execute(f"SELECT * FROM transactions {where}", params).fetchall()


def update_transaction_enrichment(
    conn: sqlite3.Connection,
    transaction_id: str,
    updates: dict[str, Any],
) -> None:
    if not updates:
        return
    set_clause = ", ".join(f"{k} = ?" for k in updates)
    params = list(updates.values()) + [transaction_id]
    conn.execute(
        f"UPDATE transactions SET {set_clause} WHERE transaction_id = ?",
        params,
    )


def replace_transfer_pairs(
    conn: sqlite3.Connection,
    pairs: dict[str, tuple[str, float]],
) -> None:
    """Set the pair ID and confidence of these transactions and clear all others.

    This is one transaction, because totals count both sides of a transfer without a pair.
    """
    with conn:
        conn.execute(
            "UPDATE transactions SET transfer_pair_id = NULL, transfer_match_confidence = NULL "
            "WHERE transfer_pair_id IS NOT NULL OR transfer_match_confidence IS NOT NULL"
        )
        conn.executemany(
            "UPDATE transactions SET transfer_pair_id = ?, transfer_match_confidence = ? "
            "WHERE transaction_id = ?",
            [(pair_id, confidence, txn_id) for txn_id, (pair_id, confidence) in pairs.items()],
        )
        conn.execute("DELETE FROM pipeline_meta WHERE key = 'transfers_pending'")


def upsert_statement(
    conn: sqlite3.Connection,
    stmt: dict[str, Any],
) -> None:
    columns = ", ".join(stmt.keys())
    placeholders = ", ".join(["?"] * len(stmt))
    conn.execute(
        f"INSERT OR REPLACE INTO statements ({columns}) VALUES ({placeholders})",
        list(stmt.values()),
    )
    conn.commit()


def replace_parsed_statement(
    conn: sqlite3.Connection,
    statement: dict[str, Any],
    raw_rows: list[dict[str, Any]],
    transaction_rows: list[dict[str, Any]],
    now_iso: str,
) -> None:
    """Commit a validated statement and its derived records as one replacement."""
    columns = list(statement)
    placeholders = ", ".join("?" for _ in columns)
    updates = ", ".join(f"{c} = excluded.{c}" for c in columns if c != "id")
    with conn:
        conn.execute(
            f"INSERT INTO statements ({', '.join(columns)}) VALUES ({placeholders}) "
            f"ON CONFLICT(id) DO UPDATE SET {updates}",
            [statement[c] for c in columns],
        )
        conn.execute("DELETE FROM raw_transactions WHERE statement_id = ?", (statement["id"],))
        conn.execute("DELETE FROM transactions WHERE source_file_hash = ?", (statement["source_file_hash"],))
        for table, rows in (("raw_transactions", raw_rows), ("transactions", transaction_rows)):
            if rows:
                cols = list(rows[0])
                conn.executemany(
                    f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})",
                    [[row[c] for c in cols] for row in rows],
                )
        conn.execute(
            "UPDATE source_files SET parse_status = 'parsed', parsed_at = ?, "
            "parse_error = NULL, enrich_status = 'pending' WHERE file_hash = ?",
            (now_iso, statement["source_file_hash"]),
        )


def insert_raw_transactions(
    conn: sqlite3.Connection,
    rows: list[dict[str, Any]],
) -> None:
    if not rows:
        return
    if rows:
        stmt_id = rows[0].get("statement_id")
        if stmt_id:
            conn.execute(
                "DELETE FROM raw_transactions WHERE statement_id = ?", (stmt_id,)
            )
    placeholders = ", ".join(["?"] * len(rows[0]))
    columns = ", ".join(rows[0].keys())
    conn.executemany(
        f"INSERT INTO raw_transactions ({columns}) VALUES ({placeholders})",
        [list(r.values()) for r in rows],
    )
    conn.commit()


def get_meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute(
        "SELECT value FROM pipeline_meta WHERE key = ?", (key,)
    ).fetchone()
    return row[0] if row else None


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO pipeline_meta (key, value) VALUES (?, ?)",
        (key, value),
    )
    conn.commit()


# Everything a user can edit that feeds enrichment, plus accounts, which also count as a
# rule change.
_RULE_TABLES = (
    "merchant_rules",
    "category_rules",
    "merchant_overrides",
    "category_overrides",
    "internal_counterparties",
    "accounts",
)


@dataclass(frozen=True)
class RulesState:
    revision: int
    digest: str


def mark_rules_changed(conn: sqlite3.Connection) -> None:
    """Record a rule edit. The caller commits it together with the edit."""
    conn.execute(
        "INSERT INTO pipeline_meta (key, value) VALUES ('rules_revision', '1') "
        "ON CONFLICT(key) DO UPDATE SET value = CAST(value AS INTEGER) + 1"
    )
    conn.execute("INSERT OR REPLACE INTO pipeline_meta (key, value) VALUES ('enrichment_dirty', '1')")


def read_rules_state(conn: sqlite3.Connection) -> RulesState:
    """Identify the current rules. Read this before loading them for an enrichment run.

    SQL run by hand doesn't raise the revision, so the content is compared too.
    """
    digest = hashlib.sha256()
    for table in _RULE_TABLES:
        for row in conn.execute(f"SELECT * FROM {table}"):
            digest.update(repr((table, *row)).encode())
    return RulesState(int(get_meta(conn, "rules_revision") or 0), digest.hexdigest())


def rules_pending(conn: sqlite3.Connection) -> bool:
    """Say whether rules were edited after the last run that applied them to every file."""
    return get_meta(conn, "enrichment_dirty") == "1" or (
        int(get_meta(conn, "rules_revision") or 0) != int(get_meta(conn, "enriched_revision") or 0)
    )


def mark_transfers_pending(conn: sqlite3.Connection) -> None:
    """Note that pairs have to be matched again. The caller commits it with the new flags."""
    conn.execute("INSERT OR REPLACE INTO pipeline_meta (key, value) VALUES ('transfers_pending', '1')")


def refresh_pending(conn: sqlite3.Connection) -> bool:
    """Say whether any transaction still lacks the current rules or transfer pairs."""
    return (
        rules_pending(conn)
        or get_meta(conn, "transfers_pending") == "1"
        or conn.execute(
            f"SELECT 1 FROM source_files WHERE enrich_status != 'enriched' AND {_ENRICHABLE} LIMIT 1"
        ).fetchone() is not None
    )


def record_enrichment(conn: sqlite3.Connection, started: RulesState, now_iso: str) -> None:
    """Record a run that covered every file. Rules edited since it started stay pending."""
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        current = read_rules_state(conn)
        dirty = "0"
        if current != started:
            dirty = "1"
            if current.revision == started.revision:
                mark_rules_changed(conn)
        conn.executemany(
            "INSERT OR REPLACE INTO pipeline_meta (key, value) VALUES (?, ?)",
            [
                ("enriched_revision", str(started.revision)),
                ("enrichment_dirty", dirty),
                ("last_enriched_at", now_iso),
            ],
        )


# How rules apply: the first match wins, and your own copy of a built-in rule goes before it.
RULE_ORDER = "priority DESC, source = 'user' DESC, rule_id ASC"


def list_merchant_rules(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        f"""
        SELECT rule_id, id, priority, match_type, match_pattern,
               canonical_merchant, category, subcategory, source
        FROM merchant_rules
        ORDER BY {RULE_ORDER}
        """
    ).fetchall()
    return [
        {
            "rule_id": row["rule_id"],
            "id": row["id"],
            "priority": row["priority"],
            "match": {
                "type": row["match_type"],
                "pattern": row["match_pattern"],
            },
            "canonical_merchant": row["canonical_merchant"],
            "category": row["category"],
            "subcategory": row["subcategory"],
            "source": row["source"],
        }
        for row in rows
    ]


def list_category_rules(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        f"""
        SELECT rule_id, id, priority, when_merchant_normalized, when_description_regex,
               when_transaction_type, when_direction, when_institution, when_account_name,
               assign_category, assign_subcategory, assign_confidence, source
        FROM category_rules
        ORDER BY {RULE_ORDER}
        """
    ).fetchall()
    result = []
    for row in rows:
        merchant_norm = row["when_merchant_normalized"]
        if merchant_norm:
            try:
                merchant_norm = json.loads(merchant_norm)
            except (json.JSONDecodeError, TypeError):
                merchant_norm = [merchant_norm]

        txn_type = row["when_transaction_type"]
        if txn_type:
            try:
                txn_type = json.loads(txn_type)
            except (json.JSONDecodeError, TypeError):
                txn_type = [txn_type]

        result.append({
            "rule_id": row["rule_id"],
            "id": row["id"],
            "priority": row["priority"],
            "when": {
                "merchant_normalized": merchant_norm,
                "description_regex": row["when_description_regex"],
                "transaction_type": txn_type,
                "direction": row["when_direction"],
                "institution": row["when_institution"],
                "account_name": row["when_account_name"],
            },
            "assign": {
                "category": row["assign_category"],
                "subcategory": row["assign_subcategory"],
                "confidence": row["assign_confidence"],
            },
            "source": row["source"],
        })
    return result


def list_merchant_overrides(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM merchant_overrides").fetchall()
    return [dict(row) for row in rows]


def list_category_overrides(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM category_overrides").fetchall()
    return [dict(row) for row in rows]


def list_internal_counterparties(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute("SELECT name FROM internal_counterparties").fetchall()
    return [row[0] for row in rows]
