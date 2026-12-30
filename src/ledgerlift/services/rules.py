"""List, validate and change enrichment rules, overrides and account mappings.

Each change is committed together with the note that enrichment has to run again.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import uuid
from datetime import date
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    model_validator,
)

from ledgerlift import accounts
from ledgerlift.enrich.engine import category_choice_id
from ledgerlift.parsers import STATEMENT_TYPES
from ledgerlift.services import NotPossible
from ledgerlift.services.people import owner_of_new
from ledgerlift.store import RULE_ORDER, mark_rules_changed

Row = dict[str, Any]

logger = logging.getLogger(__name__)

_MAX_INTEGER = 2**53 - 1  # the largest a browser can represent exactly


def _whole_number(value: Any) -> Any:
    return int(value) if isinstance(value, float) and value.is_integer() else value


def _regex(pattern: str) -> str:
    """Reject what the rule engine could not use. It would skip the rule or fail."""
    try:
        re.compile(pattern, re.IGNORECASE)
    except (re.error, OverflowError, RecursionError) as exc:
        raise ValueError(f"This is not a valid regular expression: {exc}") from exc
    return pattern


Text = Annotated[str, Field(min_length=1)]
Regex = Annotated[str, AfterValidator(_regex)]
Integer = Annotated[int, BeforeValidator(_whole_number), Field(ge=-_MAX_INTEGER, le=_MAX_INTEGER)]


class _Entry(BaseModel):
    """Optional fields may be left out, but an explicit null is rejected."""

    model_config = ConfigDict(strict=True)


class MerchantMatch(_Entry):
    type: Literal["regex", "contains", "prefix", "exact"]
    pattern: Text

    @model_validator(mode="after")
    def _has_a_usable_pattern(self) -> MerchantMatch:
        if self.type == "regex":
            _regex(self.pattern)
        return self


class MerchantRuleEntry(_Entry):
    rule_id: Integer = None
    id: Text
    priority: Integer
    match: MerchantMatch
    canonical_merchant: Text
    category: str = None
    subcategory: str = None


class CategoryWhen(_Entry):
    merchant_normalized: list[str] = None
    description_regex: Regex = None
    transaction_type: list[str] = None
    direction: Literal["debit", "credit"] = None
    institution: str = None
    account_id: int = None


class CategoryAssign(_Entry):
    category: Text
    subcategory: str = None
    confidence: Annotated[float, Field(ge=0, le=1)] = None


class CategoryRuleEntry(_Entry):
    rule_id: Integer = None
    id: Text
    priority: Integer
    when: CategoryWhen
    assign: CategoryAssign


class OverrideEntry(_Entry):
    id: Text
    pattern: Regex = None
    transaction_id: str = None
    merchant: str = None
    category: str = None
    subcategory: str = None

    @model_validator(mode="after")
    def _has_a_target_and_a_change(self) -> OverrideEntry:
        if self.pattern is None and self.transaction_id is None:
            raise ValueError("Override requires at least one of: pattern, transaction_id")
        if self.merchant is None and self.category is None and self.subcategory is None:
            raise ValueError("Override requires at least one of: merchant, category, subcategory")
        return self


def _iso_date(value: str) -> str:
    try:
        return date.fromisoformat(value).isoformat()
    except ValueError:
        raise ValueError("Dates look like 2025-01-31") from None


IsoDate = Annotated[str, AfterValidator(_iso_date)]
AccountNumber = Annotated[str, Field(pattern=r"^[0-9A-Za-z-]{1,8}$")]


class AccountEntry(_Entry):
    """An account as it should be from now on. Without `id`, a new one is added."""

    id: int = None
    owner_id: int | None = None  # of a new account. Null: shared. With one person, it isn't needed
    statement_type: str = None
    display_name: str = None
    numbers: list[AccountNumber] = []
    opened_date: IsoDate = None
    closed_date: IsoDate = None

    @model_validator(mode="after")
    def _names_an_account_or_a_type(self) -> AccountEntry:
        if self.statement_type is not None and self.statement_type not in STATEMENT_TYPES:
            raise ValueError("LedgerLift doesn't know this kind of statement")
        if self.id is None and self.statement_type is None:
            raise ValueError("Choose the bank and kind of account")
        if self.id is not None and "owner_id" in self.model_fields_set:
            raise ValueError("The owner of an account is changed separately")
        return self


class CounterpartyEntry(_Entry):
    name: Text


def _present(row: Row) -> Row:
    return {key: value for key, value in row.items() if value is not None}


def _change(conn: sqlite3.Connection, sql: str, params: tuple) -> None:
    with conn:
        conn.execute(sql, params)
        mark_rules_changed(conn)


def _delete_rule(conn: sqlite3.Connection, table: str, rule_id: int) -> bool:
    """Delete a user rule. Built-in rules stay, and nothing is noted if none matched."""
    with conn:
        deleted = conn.execute(
            f"DELETE FROM {table} WHERE rule_id = ? AND source = 'user'", (rule_id,)
        ).rowcount
        if deleted:
            mark_rules_changed(conn)
    return bool(deleted)


# --- Merchant rules -------------------------------------------------------------


def list_merchant_rules(conn: sqlite3.Connection) -> list[Row]:
    rows = conn.execute(
        f"""
        SELECT rule_id, id, priority, match_type, match_pattern, canonical_merchant,
               category, subcategory, source
        FROM merchant_rules
        ORDER BY {RULE_ORDER}
        """
    )
    return [
        _present({
            "rule_id": row["rule_id"],
            "id": row["id"],
            "priority": row["priority"],
            "match": {"type": row["match_type"], "pattern": row["match_pattern"]},
            "canonical_merchant": row["canonical_merchant"],
            "category": row["category"],
            "subcategory": row["subcategory"],
            "source": row["source"],
        })
        for row in rows
    ]


def save_merchant_rule(conn: sqlite3.Connection, entry: MerchantRuleEntry) -> list[Row]:
    """Update the user rule named by rule_id, or add a new one without it."""
    values = (
        entry.id,
        entry.priority,
        entry.match.type,
        entry.match.pattern,
        entry.canonical_merchant,
        entry.category,
        entry.subcategory,
    )
    if entry.rule_id is None:
        _change(
            conn,
            "INSERT INTO merchant_rules (id, priority, match_type, match_pattern, "
            "canonical_merchant, category, subcategory, source) VALUES (?, ?, ?, ?, ?, ?, ?, 'user')",
            values,
        )
    else:
        _change(
            conn,
            "UPDATE merchant_rules SET id = ?, priority = ?, match_type = ?, match_pattern = ?, "
            "canonical_merchant = ?, category = ?, subcategory = ? "
            "WHERE rule_id = ? AND source = 'user'",
            (*values, entry.rule_id),
        )
    return list_merchant_rules(conn)


def delete_merchant_rule(conn: sqlite3.Connection, rule_id: int) -> Row:
    deleted = _delete_rule(conn, "merchant_rules", rule_id)
    return {"deleted": deleted, "rules": list_merchant_rules(conn)}


# --- Category rules -------------------------------------------------------------


def _json_list(value: str | None) -> list | None:
    if value is None:
        return None
    try:
        parsed = json.loads(value)
    except ValueError:
        logger.warning("Ignoring a category rule condition that is not a JSON list: %r", value)
        return None
    return parsed if isinstance(parsed, list) else None


def _to_json(value: list[str] | None) -> str | None:
    if value is None:
        return None
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def list_category_rules(conn: sqlite3.Connection) -> list[Row]:
    rows = conn.execute(
        f"""
        SELECT rule_id, id, priority, when_merchant_normalized, when_description_regex,
               when_transaction_type, when_direction, when_institution, when_account_id,
               assign_category, assign_subcategory, assign_confidence, source
        FROM category_rules
        ORDER BY {RULE_ORDER}
        """
    )
    return [
        {
            "rule_id": row["rule_id"],
            "id": row["id"],
            "priority": row["priority"],
            "when": _present({
                "merchant_normalized": _json_list(row["when_merchant_normalized"]),
                "description_regex": row["when_description_regex"],
                "transaction_type": _json_list(row["when_transaction_type"]),
                "direction": row["when_direction"],
                "institution": row["when_institution"],
                "account_id": row["when_account_id"],
            }),
            "assign": _present({
                "category": row["assign_category"],
                "subcategory": row["assign_subcategory"],
                "confidence": row["assign_confidence"],
            }),
            "source": row["source"],
        }
        for row in rows
    ]


def save_category_rule(conn: sqlite3.Connection, entry: CategoryRuleEntry) -> list[Row]:
    """Update the user rule named by rule_id, or add a new one without it."""
    when, assign = entry.when, entry.assign
    if when.account_id is not None and accounts.find_account(conn, when.account_id) is None:
        raise NotPossible("The account of this rule is no longer in your ledger.")
    values = (
        entry.id,
        entry.priority,
        _to_json(when.merchant_normalized),
        when.description_regex,
        _to_json(when.transaction_type),
        when.direction,
        when.institution,
        when.account_id,
        assign.category,
        assign.subcategory,
        assign.confidence,
    )
    if entry.rule_id is None:
        _change(
            conn,
            "INSERT INTO category_rules (id, priority, when_merchant_normalized, "
            "when_description_regex, when_transaction_type, when_direction, when_institution, "
            "when_account_id, assign_category, assign_subcategory, assign_confidence, source) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'user')",
            values,
        )
    else:
        _change(
            conn,
            "UPDATE category_rules SET id = ?, priority = ?, when_merchant_normalized = ?, "
            "when_description_regex = ?, when_transaction_type = ?, when_direction = ?, "
            "when_institution = ?, when_account_id = ?, assign_category = ?, "
            "assign_subcategory = ?, assign_confidence = ? WHERE rule_id = ? AND source = 'user'",
            (*values, entry.rule_id),
        )
    return list_category_rules(conn)


def delete_category_rule(conn: sqlite3.Connection, rule_id: int) -> Row:
    deleted = _delete_rule(conn, "category_rules", rule_id)
    return {"deleted": deleted, "rules": list_category_rules(conn)}


# --- Overrides ------------------------------------------------------------------


def _list_overrides(conn: sqlite3.Connection, table: str) -> list[Row]:
    rows = conn.execute(
        f"SELECT id, pattern, transaction_id, merchant, category, subcategory FROM {table} ORDER BY id ASC"
    )
    # A missing id is still listed, so that the row stays visible.
    return [{"id": row["id"], **_present(dict(row))} for row in rows]


def _write_override(conn: sqlite3.Connection, table: str, entry: OverrideEntry) -> None:
    conn.execute(
        f"INSERT INTO {table} (id, pattern, transaction_id, merchant, category, subcategory) "
        "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET pattern = excluded.pattern, "
        "transaction_id = excluded.transaction_id, merchant = excluded.merchant, "
        "category = excluded.category, subcategory = excluded.subcategory",
        (entry.id, entry.pattern, entry.transaction_id, entry.merchant, entry.category, entry.subcategory),
    )


def _write_category_override(conn: sqlite3.Connection, entry: OverrideEntry) -> None:
    """Save a category. One for a single transaction gets an ID that makes it the latest choice."""
    new_id = entry.id
    if entry.transaction_id and entry.category:
        new_id = category_choice_id(entry.transaction_id)
    elif entry.id.startswith(category_choice_id("")):
        new_id = f"correction-{uuid.uuid4().hex}"  # it isn't such a choice any more
    if new_id != entry.id:
        # The entry that was edited moves to the new ID. Others for the transaction stay.
        conn.execute("DELETE FROM category_overrides WHERE id = ?", (entry.id,))
    _write_override(conn, "category_overrides", entry.model_copy(update={"id": new_id}))


def _delete_override(conn: sqlite3.Connection, table: str, override_id: str) -> list[Row]:
    _change(conn, f"DELETE FROM {table} WHERE id = ?", (override_id,))
    return _list_overrides(conn, table)


def list_merchant_overrides(conn: sqlite3.Connection) -> list[Row]:
    return _list_overrides(conn, "merchant_overrides")


def save_merchant_override(conn: sqlite3.Connection, entry: OverrideEntry) -> list[Row]:
    with conn:
        before = conn.execute(
            "SELECT transaction_id, category, subcategory FROM merchant_overrides WHERE id = ?", (entry.id,)
        ).fetchone()
        _write_override(conn, "merchant_overrides", entry)
        chosen = (entry.transaction_id, entry.category, entry.subcategory)
        if entry.transaction_id and entry.category and (before is None or tuple(before) != chosen):
            # Its category is the latest choice, so an earlier one for the transaction mustn't win.
            others = conn.execute(
                "SELECT 1 FROM category_overrides WHERE transaction_id = ? AND category IS NOT NULL UNION ALL "
                "SELECT 1 FROM merchant_overrides WHERE transaction_id = ? AND category IS NOT NULL AND id != ?",
                (entry.transaction_id, entry.transaction_id, entry.id),
            ).fetchone()
            if others:
                _write_category_override(conn, OverrideEntry(
                    id=category_choice_id(entry.transaction_id), transaction_id=entry.transaction_id,
                    category=entry.category, **({"subcategory": entry.subcategory} if entry.subcategory else {}),
                ))
        mark_rules_changed(conn)
    return list_merchant_overrides(conn)


def delete_merchant_override(conn: sqlite3.Connection, override_id: str) -> list[Row]:
    return _delete_override(conn, "merchant_overrides", override_id)


def list_category_overrides(conn: sqlite3.Connection) -> list[Row]:
    return _list_overrides(conn, "category_overrides")


def save_category_override(conn: sqlite3.Connection, entry: OverrideEntry) -> list[Row]:
    with conn:
        _write_category_override(conn, entry)
        mark_rules_changed(conn)
    return list_category_overrides(conn)


def delete_category_override(conn: sqlite3.Connection, override_id: str) -> list[Row]:
    return _delete_override(conn, "category_overrides", override_id)


# --- Accounts and counterparties ------------------------------------------------


def list_accounts(conn: sqlite3.Connection) -> list[Row]:
    files = dict(conn.execute("SELECT account_id, COUNT(*) FROM source_files GROUP BY account_id").fetchall())
    return [
        {
            **account.describe(),
            **_present({
                "statement_type": account.statement_type,
                "display_name": account.display_name,
                "opened_date": account.opened_date,
                "closed_date": account.closed_date,
                "savings_of": account.savings_of,
            }),
            "numbers": list(account.numbers),
            "statements": files.get(account.id, 0),
        }
        for account in accounts.list_accounts(conn)
    ]


def save_account(conn: sqlite3.Connection, entry: AccountEntry) -> list[Row]:
    numbers = tuple(dict.fromkeys(entry.numbers))
    with conn:
        if entry.id is None:
            owner = accounts.Owner(entry.owner_id) if "owner_id" in entry.model_fields_set else None
            account = accounts.create_account(
                conn, owner_of_new(conn, owner), entry.statement_type, entry.display_name, numbers
            )
        else:
            account = accounts.find_account(conn, entry.id)
            if account is None:
                raise NotPossible("This account is no longer in your ledger.")
            if entry.statement_type not in (None, account.statement_type):
                raise NotPossible("The kind of an account can't be changed. Add another account instead.")
        accounts.save_details(
            conn, account.id,
            (entry.display_name or "").strip() or (account.display_name if entry.id is None else None),
            entry.opened_date, entry.closed_date, numbers,
        )
        mark_rules_changed(conn)
    return list_accounts(conn)


def delete_account(conn: sqlite3.Connection, account_id: int) -> list[Row]:
    """Delete an account without statements, together with its savings part."""
    def used_by(rows: str) -> bool:
        both = "(SELECT id FROM accounts WHERE ? IN (id, savings_of))"
        return conn.execute(f"SELECT 1 FROM {rows} IN {both} LIMIT 1", (account_id,)).fetchone() is not None

    if used_by("source_files WHERE account_id") or used_by("transactions WHERE account_id"):
        raise NotPossible("This account has statements. Move them to another account or remove them first.")
    if used_by("category_rules WHERE when_account_id"):
        raise NotPossible("A category rule is only for this account. Change or delete that rule first.")
    with conn:
        accounts.delete_unused(conn, account_id)
        mark_rules_changed(conn)
    return list_accounts(conn)


def list_counterparties(conn: sqlite3.Connection) -> list[str]:
    return [row[0] for row in conn.execute("SELECT name FROM internal_counterparties ORDER BY name ASC")]


def save_counterparty(conn: sqlite3.Connection, entry: CounterpartyEntry) -> list[str]:
    _change(conn, "INSERT OR IGNORE INTO internal_counterparties (name) VALUES (?)", (entry.name,))
    return list_counterparties(conn)


def delete_counterparty(conn: sqlite3.Connection, name: str) -> list[str]:
    _change(conn, "DELETE FROM internal_counterparties WHERE name = ?", (name,))
    return list_counterparties(conn)
