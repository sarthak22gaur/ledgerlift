"""List, validate and change enrichment rules, overrides and account mappings.

Each change is committed together with the note that enrichment has to run again.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    model_validator,
)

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
    account_name: str = None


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


class AccountEntry(_Entry):
    last4: str = None
    institution: Text
    account: Text
    opened_date: str = None
    closed_date: str = None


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
               when_transaction_type, when_direction, when_institution, when_account_name,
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
                "account_name": row["when_account_name"],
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
    values = (
        entry.id,
        entry.priority,
        _to_json(when.merchant_normalized),
        when.description_regex,
        _to_json(when.transaction_type),
        when.direction,
        when.institution,
        when.account_name,
        assign.category,
        assign.subcategory,
        assign.confidence,
    )
    if entry.rule_id is None:
        _change(
            conn,
            "INSERT INTO category_rules (id, priority, when_merchant_normalized, "
            "when_description_regex, when_transaction_type, when_direction, when_institution, "
            "when_account_name, assign_category, assign_subcategory, assign_confidence, source) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'user')",
            values,
        )
    else:
        _change(
            conn,
            "UPDATE category_rules SET id = ?, priority = ?, when_merchant_normalized = ?, "
            "when_description_regex = ?, when_transaction_type = ?, when_direction = ?, "
            "when_institution = ?, when_account_name = ?, assign_category = ?, "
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


def _save_override(conn: sqlite3.Connection, table: str, entry: OverrideEntry) -> list[Row]:
    _change(
        conn,
        f"INSERT INTO {table} (id, pattern, transaction_id, merchant, category, subcategory) "
        "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET pattern = excluded.pattern, "
        "transaction_id = excluded.transaction_id, merchant = excluded.merchant, "
        "category = excluded.category, subcategory = excluded.subcategory",
        (entry.id, entry.pattern, entry.transaction_id, entry.merchant, entry.category, entry.subcategory),
    )
    return _list_overrides(conn, table)


def _delete_override(conn: sqlite3.Connection, table: str, override_id: str) -> list[Row]:
    _change(conn, f"DELETE FROM {table} WHERE id = ?", (override_id,))
    return _list_overrides(conn, table)


def list_merchant_overrides(conn: sqlite3.Connection) -> list[Row]:
    return _list_overrides(conn, "merchant_overrides")


def save_merchant_override(conn: sqlite3.Connection, entry: OverrideEntry) -> list[Row]:
    return _save_override(conn, "merchant_overrides", entry)


def delete_merchant_override(conn: sqlite3.Connection, override_id: str) -> list[Row]:
    return _delete_override(conn, "merchant_overrides", override_id)


def list_category_overrides(conn: sqlite3.Connection) -> list[Row]:
    return _list_overrides(conn, "category_overrides")


def save_category_override(conn: sqlite3.Connection, entry: OverrideEntry) -> list[Row]:
    return _save_override(conn, "category_overrides", entry)


def delete_category_override(conn: sqlite3.Connection, override_id: str) -> list[Row]:
    return _delete_override(conn, "category_overrides", override_id)


# --- Accounts and counterparties ------------------------------------------------


def list_accounts(conn: sqlite3.Connection) -> list[Row]:
    rows = conn.execute(
        "SELECT last4, institution, account_name AS account, opened_date, closed_date "
        "FROM accounts ORDER BY institution ASC, account_name ASC"
    )
    return [_present(dict(row)) for row in rows]


def save_account(conn: sqlite3.Connection, entry: AccountEntry) -> list[Row]:
    _change(
        conn,
        "INSERT INTO accounts (last4, institution, account_name, opened_date, closed_date) "
        "VALUES (?, ?, ?, ?, ?) ON CONFLICT(institution, account_name, last4) DO UPDATE SET "
        "opened_date = excluded.opened_date, closed_date = excluded.closed_date",
        (entry.last4, entry.institution, entry.account, entry.opened_date, entry.closed_date),
    )
    return list_accounts(conn)


def delete_account(
    conn: sqlite3.Connection, institution: str, account: str, last4: str | None = None
) -> list[Row]:
    _change(
        conn,
        "DELETE FROM accounts WHERE institution = ? AND account_name = ? AND last4 IS ?",
        (institution, account, last4),
    )
    return list_accounts(conn)


def list_counterparties(conn: sqlite3.Connection) -> list[str]:
    return [row[0] for row in conn.execute("SELECT name FROM internal_counterparties ORDER BY name ASC")]


def save_counterparty(conn: sqlite3.Connection, entry: CounterpartyEntry) -> list[str]:
    _change(conn, "INSERT OR IGNORE INTO internal_counterparties (name) VALUES (?)", (entry.name,))
    return list_counterparties(conn)


def delete_counterparty(conn: sqlite3.Connection, name: str) -> list[str]:
    _change(conn, "DELETE FROM internal_counterparties WHERE name = ?", (name,))
    return list_counterparties(conn)
