"""Rule edits, enrichment bookkeeping and the services behind CLI commands."""

from __future__ import annotations

import csv
from datetime import date
from pathlib import Path

import pytest

from ledgerlift import pipeline, store
from ledgerlift.demo import AMEX_CARD, CHASE_CARD, Entry, build_ledger
from ledgerlift.services import reads, rules
from ledgerlift.services.coverage import group_months
from ledgerlift.services.unresolved import unresolved_groups, write_unresolved_csv


@pytest.fixture
def ledger(tmp_path: Path):
    db = tmp_path / "ledger.sqlite"
    build_ledger(db, [
        Entry(CHASE_CARD, date(2025, 1, 3), -5.0, "SYNTHETIC SHOP"),
        Entry(CHASE_CARD, date(2025, 2, 3), -7.5, "SYNTHETIC SHOP"),
    ])
    return db, store.get_connection(db)


def _rule(category: str, rule_id: int | None = None) -> rules.MerchantRuleEntry:
    return rules.MerchantRuleEntry(
        id="shop", priority=10, match=rules.MerchantMatch(type="contains", pattern="synthetic"),
        canonical_merchant="Shop", category=category, **({"rule_id": rule_id} if rule_id else {}),
    )


def _meta(conn) -> dict[str, str]:
    return dict(conn.execute("SELECT key, value FROM pipeline_meta").fetchall())


def _edit_by_hand(conn) -> None:
    """Change a rule with SQL, without raising the revision."""
    with conn:
        conn.execute("UPDATE merchant_rules SET category = 'Second'")
    with conn:
        conn.execute("INSERT OR REPLACE INTO pipeline_meta(key, value) VALUES('enrichment_dirty', '1')")


def _service_edit(conn) -> None:
    rule_id = conn.execute("SELECT rule_id FROM merchant_rules").fetchone()[0]
    rules.save_merchant_rule(conn, _rule("Second", rule_id))


@pytest.mark.parametrize("edit", [_service_edit, _edit_by_hand])
@pytest.mark.parametrize("already_pending", [True, False])
def test_a_rule_edited_during_enrichment_is_not_lost(ledger, paths, monkeypatch, edit, already_pending) -> None:
    db, conn = ledger
    rules.save_merchant_rule(conn, _rule("First"))
    assert _meta(conn)["enrichment_dirty"] == "1"
    if not already_pending:
        pipeline.enrich_all(conn, paths, force=True)
        assert _meta(conn)["enrichment_dirty"] == "0"

    editor = store.get_connection(db)
    mark_enriched = store.mark_source_file_enriched
    edits = iter([edit])

    def mark_and_edit(*args) -> None:
        mark_enriched(*args)
        for change in edits:  # once, after the first file
            change(editor)

    monkeypatch.setattr(store, "mark_source_file_enriched", mark_and_edit)
    pipeline.enrich_all(conn, paths, force=True)
    meta = _meta(conn)
    assert meta["enrichment_dirty"] == "1"
    assert int(meta["rules_revision"]) > int(meta["enriched_revision"])
    assert {row["category_normalized"] for row in store.list_transactions(conn)} == {"First"}

    pipeline.enrich_all(conn, paths, force=True)
    meta = _meta(conn)
    assert meta["enrichment_dirty"] == "0" and meta["rules_revision"] == meta["enriched_revision"]
    assert {row["category_normalized"] for row in store.list_transactions(conn)} == {"Second"}


def test_a_failed_run_leaves_the_edit_pending(ledger, paths, monkeypatch) -> None:
    _, conn = ledger
    rules.save_merchant_rule(conn, _rule("First"))
    monkeypatch.setattr(store, "mark_source_file_enriched", lambda *args: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        pipeline.enrich_all(conn, paths, force=True)
    assert _meta(conn)["enrichment_dirty"] == "1" and "enriched_revision" not in _meta(conn)


def test_runs_that_leave_files_out_keep_the_edit_pending(tmp_path: Path, paths) -> None:
    db = tmp_path / "ledger.sqlite"
    build_ledger(db, [
        Entry(CHASE_CARD, date(2025, 1, 3), -5.0, "SYNTHETIC SHOP"),
        Entry(AMEX_CARD, date(2025, 1, 3), -7.5, "SYNTHETIC SHOP"),
    ])
    conn = store.get_connection(db)

    def categories() -> set[tuple[str, str]]:
        return {tuple(row) for row in conn.execute(
            "SELECT institution, category_normalized FROM transactions JOIN accounts ON accounts.id = account_id"
        )}

    pipeline.enrich_all(conn, paths)
    rules.save_merchant_rule(conn, _rule("First"))
    pipeline.enrich_all(conn, paths, institution="chase")
    assert categories() == {("chase", "First"), ("amex", "Uncategorized")}
    assert store.rules_pending(conn)

    counts = pipeline.enrich_all(conn, paths)  # without force
    assert counts["files"] == 2 and counts["skipped"] == 0
    assert categories() == {("chase", "First"), ("amex", "First")}
    assert not store.rules_pending(conn)
    assert pipeline.enrich_all(conn, paths)["skipped"] == 2


def test_rules_reach_a_file_whose_latest_read_failed(ledger, paths) -> None:
    _, conn = ledger
    with conn:
        conn.execute("UPDATE source_files SET parse_status = 'failed'")
    rules.save_merchant_rule(conn, _rule("First"))
    pipeline.enrich_all(conn, paths)
    assert {row["category_normalized"] for row in store.list_transactions(conn)} == {"First"}


def test_deleting_nothing_does_not_ask_for_a_rerun(ledger) -> None:
    _, conn = ledger
    assert rules.delete_merchant_rule(conn, 99) == {"deleted": False, "rules": []}
    assert "enrichment_dirty" not in _meta(conn)


def test_review_applies_override_patterns_as_the_rule_engine_does(tmp_path: Path) -> None:
    """JavaScript can't compile this pattern, so the dashboard ignores the override."""
    db = tmp_path / "ledger.sqlite"
    build_ledger(db, [Entry(CHASE_CARD, date(2025, 1, 3), -5.0, "SYNTHETIC SHOP", confidence=0.5, category="Fees")])
    conn = store.get_connection(db)
    assert reads.categorization_review(conn, None, {})["total"] == 1
    rules.save_category_override(
        conn, rules.OverrideEntry(id="python", pattern=r"\Asynthetic (?P<rest>shop)\Z", category="Shopping")
    )
    assert reads.categorization_review(conn, None, {})["total"] == 0


def test_months_are_grouped_into_ranges() -> None:
    months = [(2024, 2), (2024, 11), (2024, 12), (2025, 1), (2025, 3)]
    assert group_months(months) == [
        ((2024, 2), (2024, 2)), ((2024, 11), (2025, 1)), ((2025, 3), (2025, 3)),
    ]


def test_unresolved_descriptions_are_grouped(ledger, tmp_path: Path) -> None:
    _, conn = ledger
    groups = unresolved_groups(conn, None, "merchants")
    assert [(g.description, g.count, g.spend) for g in groups] == [("SYNTHETIC SHOP", 2, 12.5)]
    write_unresolved_csv(groups, tmp_path / "out" / "report.csv")
    rows = list(csv.reader((tmp_path / "out" / "report.csv").open(encoding="utf-8")))
    assert rows[1] == ["SYNTHETIC SHOP", "2", "12.50"]
