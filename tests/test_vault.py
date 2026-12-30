"""Tests for LEDGERLIFT_VAULT integration in store.py and CLI."""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest
import yaml

from ledgerlift.paths import resolve_paths


_SAMPLE_MERCHANTS_YAML = """\
rules:
  - id: test_merchant_a
    priority: 100
    match:
      type: contains
      pattern: coffeeshop
    canonical_merchant: CoffeeShop
    category: Food & Drink
    _source: user
  - id: test_merchant_base
    priority: 50
    match:
      type: contains
      pattern: somebase
    canonical_merchant: SomeBase
    _source: base
"""

_SAMPLE_CATEGORIES_YAML = """\
rules:
  - id: test_cat_a
    priority: 80
    when:
      merchant_normalized: CoffeeShop
    assign:
      category: Food & Drink
    _source: user
  - id: test_cat_base
    priority: 40
    when:
      description_regex: groceries
    assign:
      category: Groceries
    _source: base
"""

_SAMPLE_ACCOUNTS_YAML = """\
accounts:
  - account: vault_bank/checking
    numbers: [{last4: "0001"}]
  - account: vault_bank/savings
    numbers: [{last4: "0002"}]
"""

_SAMPLE_COUNTERPARTIES_YAML = """\
counterparties:
  - vault_transfer
  - vault_autopay
"""

_SAMPLE_MERCHANT_OVERRIDES_YAML = """\
overrides:
  - transaction_id: txn-override-1
    canonical_merchant: Override Merchant
    category: Shopping
"""

_SAMPLE_CATEGORY_OVERRIDES_YAML = """\
overrides:
  - transaction_id: txn-override-2
    category: Travel
"""


def _write_vault(vault: Path, **kwargs: str) -> None:
    for filename, content in kwargs.items():
        (vault / filename).write_text(content)


# ---------------------------------------------------------------------------
# resolve_db_path with LEDGERLIFT_VAULT
# ---------------------------------------------------------------------------


def test_vault_env_resolves_db_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import ledgerlift.store as store_module

    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setenv("LEDGERLIFT_VAULT", str(vault))
    monkeypatch.delenv("LEDGERLIFT_DB", raising=False)
    importlib.reload(store_module)

    try:
        resolved = store_module.resolve_db_path()
        assert resolved == vault / "ledgerlift.sqlite"
    finally:
        monkeypatch.delenv("LEDGERLIFT_VAULT", raising=False)
        importlib.reload(store_module)


def test_ledgerlift_db_overrides_vault(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import ledgerlift.store as store_module

    vault = tmp_path / "vault"
    vault.mkdir()
    explicit_db = tmp_path / "explicit.sqlite"
    monkeypatch.setenv("LEDGERLIFT_VAULT", str(vault))
    monkeypatch.setenv("LEDGERLIFT_DB", str(explicit_db))
    importlib.reload(store_module)

    try:
        resolved = store_module.resolve_db_path()
        assert resolved == explicit_db.resolve()
    finally:
        monkeypatch.delenv("LEDGERLIFT_VAULT", raising=False)
        monkeypatch.delenv("LEDGERLIFT_DB", raising=False)
        importlib.reload(store_module)



# ---------------------------------------------------------------------------
# Auto-import on init_db
# ---------------------------------------------------------------------------


def test_vault_yaml_import_on_init_db(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import ledgerlift.store as store_module

    vault = tmp_path / "vault"
    vault.mkdir()
    _write_vault(
        vault,
        **{
            "merchants.yaml": _SAMPLE_MERCHANTS_YAML,
            "categories.yaml": _SAMPLE_CATEGORIES_YAML,
            "accounts.yaml": _SAMPLE_ACCOUNTS_YAML,
            "internal_counterparties.yaml": _SAMPLE_COUNTERPARTIES_YAML,
        },
    )

    db_file = tmp_path / "test.sqlite"
    monkeypatch.setenv("LEDGERLIFT_VAULT", str(vault))
    monkeypatch.delenv("LEDGERLIFT_DB", raising=False)
    importlib.reload(store_module)

    try:
        store_module.init_db(db_file)
        conn = store_module.get_connection(db_file)

        mr_count = conn.execute(
            "SELECT COUNT(*) FROM merchant_rules WHERE source='user'"
        ).fetchone()[0]
        assert mr_count == 1, f"Expected 1 user merchant rule, got {mr_count}"

        cr_count = conn.execute(
            "SELECT COUNT(*) FROM category_rules WHERE source='user'"
        ).fetchone()[0]
        assert cr_count == 1, f"Expected 1 user category rule, got {cr_count}"

        acc_count = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
        assert acc_count == 2, f"Expected 2 accounts, got {acc_count}"

        ic_count = conn.execute("SELECT COUNT(*) FROM internal_counterparties WHERE name='vault_transfer'").fetchone()[0]
        assert ic_count == 1
    finally:
        monkeypatch.delenv("LEDGERLIFT_VAULT", raising=False)
        importlib.reload(store_module)


def test_vault_import_idempotent(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import ledgerlift.store as store_module

    vault = tmp_path / "vault"
    vault.mkdir()
    _write_vault(
        vault,
        **{
            "merchants.yaml": _SAMPLE_MERCHANTS_YAML,
            "accounts.yaml": _SAMPLE_ACCOUNTS_YAML,
        },
    )

    db_file = tmp_path / "test.sqlite"
    monkeypatch.setenv("LEDGERLIFT_VAULT", str(vault))
    monkeypatch.delenv("LEDGERLIFT_DB", raising=False)
    importlib.reload(store_module)

    try:
        store_module.init_db(db_file)
        store_module.init_db(db_file)

        conn = store_module.get_connection(db_file)
        mr_count = conn.execute(
            "SELECT COUNT(*) FROM merchant_rules WHERE source='user'"
        ).fetchone()[0]
        assert mr_count == 1, f"Expected 1 after two init_db calls, got {mr_count}"

        acc_count = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
        assert acc_count == 2, f"Expected 2 accounts after two init_db calls, got {acc_count}"
    finally:
        monkeypatch.delenv("LEDGERLIFT_VAULT", raising=False)
        importlib.reload(store_module)


def test_vault_import_skips_base_source_rows(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import ledgerlift.store as store_module

    vault = tmp_path / "vault"
    vault.mkdir()
    _write_vault(vault, **{"merchants.yaml": _SAMPLE_MERCHANTS_YAML})

    db_file = tmp_path / "test.sqlite"
    monkeypatch.setenv("LEDGERLIFT_VAULT", str(vault))
    monkeypatch.delenv("LEDGERLIFT_DB", raising=False)
    importlib.reload(store_module)

    try:
        store_module.init_db(db_file)
        conn = store_module.get_connection(db_file)
        user_only = conn.execute(
            "SELECT id FROM merchant_rules WHERE source='user'"
        ).fetchall()
        ids = [r[0] for r in user_only]
        assert "test_merchant_base" not in ids, "_source:base rows must not be imported as user"
        assert "test_merchant_a" in ids
    finally:
        monkeypatch.delenv("LEDGERLIFT_VAULT", raising=False)
        importlib.reload(store_module)


# ---------------------------------------------------------------------------
# Auto-export: _auto_export_vault
# ---------------------------------------------------------------------------


def test_auto_export_writes_vault_yamls(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import ledgerlift.store as store_module

    vault = tmp_path / "export_vault"
    vault.mkdir()
    db_file = tmp_path / "test.sqlite"

    monkeypatch.setenv("LEDGERLIFT_VAULT", str(vault))
    monkeypatch.delenv("LEDGERLIFT_DB", raising=False)
    importlib.reload(store_module)

    try:
        store_module.init_db(db_file)
        conn = store_module.get_connection(db_file)

        conn.execute(
            """
            INSERT INTO merchant_rules (id, priority, match_type, match_pattern, canonical_merchant, source)
            VALUES ('export_test', 100, 'contains', 'exporttest', 'ExportTest', 'user')
            """
        )
        conn.execute(
            "INSERT OR IGNORE INTO internal_counterparties(name) VALUES ('export_cp')"
        )
        conn.commit()

        store_module._auto_export_vault(conn, resolve_paths())

        merchants_path = vault / "merchants.yaml"
        assert merchants_path.exists(), "merchants.yaml should be written by export"
        data = yaml.safe_load(merchants_path.read_text())
        ids = [r["id"] for r in data.get("rules", [])]
        assert "export_test" in ids

        ic_path = vault / "internal_counterparties.yaml"
        assert ic_path.exists()
        ic_data = yaml.safe_load(ic_path.read_text())
        assert "export_cp" in ic_data.get("counterparties", [])
    finally:
        monkeypatch.delenv("LEDGERLIFT_VAULT", raising=False)
        importlib.reload(store_module)


def test_auto_export_skipped_when_ledgerlift_db_set(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import ledgerlift.store as store_module

    vault = tmp_path / "vault"
    vault.mkdir()
    db_file = tmp_path / "test.sqlite"

    monkeypatch.setenv("LEDGERLIFT_VAULT", str(vault))
    monkeypatch.setenv("LEDGERLIFT_DB", str(db_file))
    importlib.reload(store_module)

    try:
        store_module.init_db(db_file)
        conn = store_module.get_connection(db_file)
        store_module._auto_export_vault(conn, resolve_paths())
        assert not (vault / "merchants.yaml").exists(), "Export must be skipped when LEDGERLIFT_DB is set"
    finally:
        monkeypatch.delenv("LEDGERLIFT_VAULT", raising=False)
        monkeypatch.delenv("LEDGERLIFT_DB", raising=False)
        importlib.reload(store_module)


# ---------------------------------------------------------------------------
# CLI: rules import
# ---------------------------------------------------------------------------


def _clean_env(db_file: Path, vault: Path | None = None) -> dict[str, str | None]:
    env: dict[str, str | None] = {"LEDGERLIFT_DB": str(db_file), "LEDGERLIFT_VAULT": None}
    if vault is not None:
        env["LEDGERLIFT_VAULT"] = str(vault)
    return env


def test_rules_import_single_merchants_file(tmp_path: Path) -> None:
    from click.testing import CliRunner
    from ledgerlift.cli import cli
    import ledgerlift.store as store_module

    db_file = tmp_path / "test.sqlite"
    yaml_file = tmp_path / "merchants.yaml"
    yaml_file.write_text(_SAMPLE_MERCHANTS_YAML)

    runner = CliRunner()
    result = runner.invoke(cli, ["rules", "import", str(yaml_file)], env=_clean_env(db_file))
    assert result.exit_code == 0, result.output
    assert "1 merchant rules" in result.output

    conn = store_module.get_connection(db_file)
    count = conn.execute("SELECT COUNT(*) FROM merchant_rules WHERE source='user'").fetchone()[0]
    assert count == 1


def test_rules_import_all_from_dir(tmp_path: Path) -> None:
    from click.testing import CliRunner
    from ledgerlift.cli import cli
    import ledgerlift.store as store_module

    db_file = tmp_path / "test.sqlite"
    vault = tmp_path / "vault"
    vault.mkdir()
    _write_vault(
        vault,
        **{
            "merchants.yaml": _SAMPLE_MERCHANTS_YAML,
            "accounts.yaml": _SAMPLE_ACCOUNTS_YAML,
            "internal_counterparties.yaml": _SAMPLE_COUNTERPARTIES_YAML,
        },
    )

    runner = CliRunner()
    result = runner.invoke(
        cli,
        ["rules", "import", "--all", str(vault)],
        env=_clean_env(db_file),
    )
    assert result.exit_code == 0, result.output

    conn = store_module.get_connection(db_file)
    mr = conn.execute("SELECT COUNT(*) FROM merchant_rules WHERE source='user'").fetchone()[0]
    assert mr == 1
    acc = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
    assert acc == 2


def test_rules_import_all_defaults_to_vault_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    import ledgerlift.store as store_module

    vault = tmp_path / "vault"
    vault.mkdir()
    _write_vault(vault, **{"accounts.yaml": _SAMPLE_ACCOUNTS_YAML})

    db_file = tmp_path / "test.sqlite"
    monkeypatch.setenv("LEDGERLIFT_VAULT", str(vault))
    monkeypatch.setenv("LEDGERLIFT_DB", str(db_file))
    importlib.reload(store_module)

    try:
        from click.testing import CliRunner
        from ledgerlift.cli import cli

        runner = CliRunner()
        result = runner.invoke(
            cli,
            ["rules", "import", "--all"],
            env={"LEDGERLIFT_VAULT": str(vault), "LEDGERLIFT_DB": str(db_file)},
        )
        assert result.exit_code == 0, result.output
        conn = store_module.get_connection(db_file)
        acc = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
        assert acc >= 2
    finally:
        monkeypatch.delenv("LEDGERLIFT_VAULT", raising=False)
        monkeypatch.delenv("LEDGERLIFT_DB", raising=False)
        importlib.reload(store_module)


def test_rules_import_all_errors_without_dir_or_vault(tmp_path: Path) -> None:
    from click.testing import CliRunner
    from ledgerlift.cli import cli

    db_file = tmp_path / "test.sqlite"
    runner = CliRunner()
    result = runner.invoke(
        cli,
        ["rules", "import", "--all"],
        env={"LEDGERLIFT_DB": str(db_file), "LEDGERLIFT_VAULT": None},
    )
    assert result.exit_code != 0
    assert "LEDGERLIFT_VAULT" in result.output or "Specify" in result.output


def test_rules_import_missing_file_errors(tmp_path: Path) -> None:
    from click.testing import CliRunner
    from ledgerlift.cli import cli

    db_file = tmp_path / "test.sqlite"
    runner = CliRunner()
    result = runner.invoke(
        cli,
        ["rules", "import", str(tmp_path / "nonexistent.yaml")],
        env=_clean_env(db_file),
    )
    assert result.exit_code != 0


def test_duplicate_ids_preserved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_file = tmp_path / "test.sqlite"
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "merchants.yaml").write_text(
        "rules:\n"
        "  - id: dup_id\n"
        "    priority: 100\n"
        "    match:\n"
        "      type: regex\n"
        "      pattern: first_pattern\n"
        "    canonical_merchant: FirstEntry\n"
        "  - id: dup_id\n"
        "    priority: 200\n"
        "    match:\n"
        "      type: contains\n"
        "      pattern: second_pattern\n"
        "    canonical_merchant: SecondEntry\n"
    )

    monkeypatch.setenv("LEDGERLIFT_DB", str(db_file))
    monkeypatch.setenv("LEDGERLIFT_VAULT", str(vault))
    import ledgerlift.store as store_module
    importlib.reload(store_module)
    store_module.init_db()

    conn = store_module.get_connection(db_file)
    rows = conn.execute(
        "SELECT rule_id, canonical_merchant, match_pattern FROM merchant_rules WHERE id='dup_id' AND source='user'"
    ).fetchall()
    conn.close()

    assert len(rows) == 2, f"Both dup_id rows must coexist; got {len(rows)}"
    merchants = {r["canonical_merchant"] for r in rows}
    assert merchants == {"FirstEntry", "SecondEntry"}
    rule_ids = {r["rule_id"] for r in rows}
    assert len(rule_ids) == 2, "Each row must have a distinct rule_id"


def test_duplicate_category_ids_preserved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db_file = tmp_path / "test.sqlite"
    vault = tmp_path / "vault"
    vault.mkdir()
    (vault / "categories.yaml").write_text(
        "rules:\n"
        "  - id: dup_cat\n"
        "    priority: 50\n"
        "    when:\n"
        "      description_regex: first\n"
        "    assign:\n"
        "      category: FirstCategory\n"
        "  - id: dup_cat\n"
        "    priority: 99\n"
        "    when:\n"
        "      description_regex: second\n"
        "    assign:\n"
        "      category: SecondCategory\n"
    )

    monkeypatch.setenv("LEDGERLIFT_DB", str(db_file))
    monkeypatch.setenv("LEDGERLIFT_VAULT", str(vault))
    import ledgerlift.store as store_module
    importlib.reload(store_module)
    store_module.init_db()

    conn = store_module.get_connection(db_file)
    rows = conn.execute(
        "SELECT rule_id, assign_category, when_description_regex FROM category_rules WHERE id='dup_cat' AND source='user'"
    ).fetchall()
    conn.close()

    assert len(rows) == 2, f"Both dup_cat rows must coexist; got {len(rows)}"
    categories = {r["assign_category"] for r in rows}
    assert categories == {"FirstCategory", "SecondCategory"}
    rule_ids = {r["rule_id"] for r in rows}
    assert len(rule_ids) == 2, "Each row must have a distinct rule_id"


# ---------------------------------------------------------------------------
# Overrides and all-or-nothing imports
# ---------------------------------------------------------------------------


_OVERRIDES = [
    ("by-pattern", "café .*", None, "Café Example", "Dining", "Coffee"),
    ("by-transaction", None, "txn-1", "Shop", None, None),
]


def _overrides(conn, table: str) -> list[tuple]:
    return [
        tuple(r)
        for r in conn.execute(
            f"SELECT id, pattern, transaction_id, merchant, category, subcategory FROM {table} ORDER BY id"
        )
    ]


def test_overrides_round_trip_through_yaml(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from click.testing import CliRunner
    from ledgerlift.cli import cli
    from ledgerlift.store import get_connection

    tables = ("merchant_overrides", "category_overrides")
    first, vault, second = tmp_path / "first.sqlite", tmp_path / "vault", tmp_path / "second.sqlite"
    runner = CliRunner()
    assert runner.invoke(cli, ["status"], env=_clean_env(first)).exit_code == 0
    conn = get_connection(first)
    for table in tables:
        conn.executemany(f"INSERT INTO {table} VALUES (?, ?, ?, ?, ?, ?)", _OVERRIDES)
    conn.commit()
    exported = runner.invoke(cli, ["rules", "export-yaml", "--out", str(vault)], env=_clean_env(first))
    assert exported.exit_code == 0, exported.output

    # One file at a time: both kinds have the same keys, so each must reach its own table.
    result = runner.invoke(
        cli, ["rules", "import", str(vault / "category_overrides.yaml")], env=_clean_env(second)
    )
    assert result.exit_code == 0, result.output
    conn = get_connection(second)
    assert _overrides(conn, "category_overrides") == _OVERRIDES
    assert _overrides(conn, "merchant_overrides") == []

    result = runner.invoke(cli, ["rules", "import", str(vault)], env=_clean_env(second))
    assert result.exit_code == 0, result.output
    for table in tables:
        assert _overrides(conn, table) == _OVERRIDES

    # A new database in the vault loads the same files by itself.
    monkeypatch.setenv("LEDGERLIFT_VAULT", str(vault))
    assert runner.invoke(cli, ["status"]).exit_code == 0
    conn = get_connection(vault / "ledgerlift.sqlite")
    for table in tables:
        assert _overrides(conn, table) == _OVERRIDES


def test_older_override_files_import_once(tmp_db, tmp_path: Path) -> None:
    from ledgerlift.store import import_rules_dir, RULE_FILES

    _, conn = tmp_db
    _write_vault(
        tmp_path,
        **{
            "merchant_overrides.yaml": _SAMPLE_MERCHANT_OVERRIDES_YAML,
            "category_overrides.yaml": _SAMPLE_CATEGORY_OVERRIDES_YAML,
        },
    )
    import_rules_dir(conn, tmp_path)
    RULE_FILES["merchant_overrides.yaml"][2](conn, tmp_path / "merchant_overrides.yaml")
    [merchant] = _overrides(conn, "merchant_overrides")
    [category] = _overrides(conn, "category_overrides")
    assert merchant[0] and merchant[1:] == (None, "txn-override-1", "Override Merchant", "Shopping", None)
    assert category[0] and category[1:] == (None, "txn-override-2", None, "Travel", None)


@pytest.mark.parametrize(
    "bad",
    ["", "overrides: [not, a, mapping]\n", "overrides: [unclosed\n"],
    ids=["empty", "wrong-shape", "invalid-yaml"],
)
def test_failed_rules_import_keeps_existing_rules(tmp_path: Path, bad: str) -> None:
    from click.testing import CliRunner
    from ledgerlift.cli import cli
    from ledgerlift.store import get_connection

    db_file, folder = tmp_path / "test.sqlite", tmp_path / "rules"
    folder.mkdir()
    _write_vault(folder, **{"merchants.yaml": _SAMPLE_MERCHANTS_YAML, "accounts.yaml": _SAMPLE_ACCOUNTS_YAML})
    runner = CliRunner()
    assert runner.invoke(cli, ["rules", "import", str(folder)], env=_clean_env(db_file)).exit_code == 0
    conn = get_connection(db_file)
    before = list(conn.iterdump())

    # merchants.yaml is replaced before the bad file is reached.
    _write_vault(folder, **{"merchants.yaml": "rules: []\n", "category_overrides.yaml": bad})
    result = runner.invoke(cli, ["rules", "import", str(folder)], env=_clean_env(db_file))
    assert result.exit_code == 1
    assert "existing rules were not changed" in result.output
    assert list(conn.iterdump()) == before


def test_unreadable_accounts_file_keeps_existing_accounts(tmp_db, tmp_path: Path) -> None:
    from ledgerlift.store import import_rules_dir

    _, conn = tmp_db
    _write_vault(tmp_path, **{"accounts.yaml": _SAMPLE_ACCOUNTS_YAML})
    import_rules_dir(conn, tmp_path)
    _write_vault(tmp_path, **{"accounts.yaml": "accounts: [unclosed\n"})
    with pytest.raises(yaml.YAMLError):
        import_rules_dir(conn, tmp_path)
    assert conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0] == 2


def test_coverage_works_on_a_new_ledger() -> None:
    from click.testing import CliRunner
    from ledgerlift.cli import cli

    result = CliRunner().invoke(cli, ["coverage"])
    assert result.exit_code == 0, result.output
    assert "No processed statements found" in result.output


@pytest.fixture
def vault(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """A vault holding one of every kind of rule file, and no database yet."""
    folder = tmp_path / "vault"
    folder.mkdir()
    _write_vault(
        folder,
        **{
            "merchants.yaml": _SAMPLE_MERCHANTS_YAML,
            "categories.yaml": _SAMPLE_CATEGORIES_YAML,
            "merchant_overrides.yaml": _SAMPLE_MERCHANT_OVERRIDES_YAML,
            "category_overrides.yaml": _SAMPLE_CATEGORY_OVERRIDES_YAML,
            "accounts.yaml": _SAMPLE_ACCOUNTS_YAML,
            "internal_counterparties.yaml": _SAMPLE_COUNTERPARTIES_YAML,
        },
    )
    monkeypatch.setenv("LEDGERLIFT_VAULT", str(folder))
    return folder


def _user_row_counts(conn) -> list[int]:
    return [
        conn.execute(f"SELECT COUNT(*) FROM {source}").fetchone()[0]
        for source in (
            "merchant_rules WHERE source='user'", "category_rules WHERE source='user'",
            "merchant_overrides", "category_overrides", "accounts", "internal_counterparties",
        )
    ]


def test_deleted_overrides_stay_deleted(vault: Path) -> None:
    from click.testing import CliRunner
    from ledgerlift.cli import cli
    from ledgerlift.store import get_connection

    runner = CliRunner()
    assert runner.invoke(cli, ["enrich"]).exit_code == 0
    conn = get_connection(vault / "ledgerlift.sqlite")
    assert _user_row_counts(conn) == [1, 1, 1, 1, 2, 2]

    conn.execute("DELETE FROM merchant_overrides")
    conn.execute("DELETE FROM category_overrides")
    conn.commit()
    assert runner.invoke(cli, ["enrich"]).exit_code == 0
    assert _user_row_counts(conn) == [1, 1, 0, 0, 2, 2]
    for name in ("merchant_overrides.yaml", "category_overrides.yaml"):
        assert yaml.safe_load((vault / name).read_text()) == {"overrides": []}


def test_an_interrupted_vault_export_leaves_complete_files(vault: Path, monkeypatch) -> None:
    from ledgerlift import store

    conn = store.get_connection(store.init_db())
    store._write_vault_yamls(conn, vault)
    files = sorted(vault.glob("*.yaml"))
    assert len(files) == 6
    former = {file: (file.read_bytes(), file.stat().st_mtime_ns, file.stat().st_ino) for file in files}
    merchants, categories = vault / "merchants.yaml", vault / "categories.yaml"
    merchants.chmod(0o600)
    mode = merchants.stat().st_mode  # Windows only knows read-only or not

    def current() -> dict:
        return {file: (file.read_bytes(), file.stat().st_mtime_ns, file.stat().st_ino) for file in files}

    store._write_vault_yamls(conn, vault)
    assert current() == former  # unchanged content is not written again

    conn.execute("UPDATE merchant_rules SET canonical_merchant = 'Renamed' WHERE source = 'user'")
    conn.execute("UPDATE category_rules SET assign_category = 'Renamed' WHERE source = 'user'")
    replace = store.os.replace

    def stop_at_categories(source: Path, target: Path) -> None:
        if Path(target).name == categories.name:
            raise KeyboardInterrupt
        replace(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(store.os, "replace", stop_at_categories)
        with pytest.raises(KeyboardInterrupt):
            store._write_vault_yamls(conn, vault)
    assert "Renamed" in merchants.read_text() and merchants.stat().st_mode == mode
    assert categories.read_bytes() == former[categories][0]

    store._write_vault_yamls(conn, vault)
    assert "Renamed" in categories.read_text() and not list(vault.glob("*.partial"))


@pytest.mark.parametrize("broken", ["category_overrides.yaml", "accounts.yaml"])
def test_failed_first_vault_import_is_retried(vault: Path, broken: str) -> None:
    from click.testing import CliRunner
    from ledgerlift.cli import cli
    from ledgerlift.store import get_connection

    good = (vault / broken).read_text()
    (vault / broken).write_text("overrides: [unclosed\n")
    result = CliRunner().invoke(cli, ["status"])
    assert result.exit_code == 1 and broken in result.output
    conn = get_connection(vault / "ledgerlift.sqlite")
    assert _user_row_counts(conn) == [0] * 6

    (vault / broken).write_text(good)
    assert CliRunner().invoke(cli, ["status"]).exit_code == 0
    assert _user_row_counts(conn) == [1, 1, 1, 1, 2, 2]


def _import_file(db_file: Path, path: Path, data: dict) -> str:
    from click.testing import CliRunner
    from ledgerlift.cli import cli

    path.write_text(yaml.safe_dump(data))
    result = CliRunner().invoke(cli, ["rules", "import", str(path)], env=_clean_env(db_file))
    assert result.exit_code == 0, result.output
    return result.output


def test_reimporting_an_edited_override_file_applies_the_edits(tmp_db, tmp_path: Path) -> None:
    db_file, conn = tmp_db
    path = tmp_path / "category_overrides.yaml"
    first = {"id": "shop", "pattern": "shop", "category": "Shopping"}
    # The dashboard can give two different overrides the same id.
    second = {"id": "shop", "pattern": "market", "category": "Groceries"}
    for _ in range(2):
        output = _import_file(db_file, path, {"overrides": [first, second, first]})
        assert "Imported 2 category overrides" in output
        rows = _overrides(conn, "category_overrides")
        assert {(r[1], r[4]) for r in rows} == {("shop", "Shopping"), ("market", "Groceries")}
        assert len(rows) == 2

    assert "Imported 1 " in _import_file(db_file, path, {"overrides": [{**first, "category": "Gifts"}]})
    assert ("shop", "shop", None, None, "Gifts", None) in _overrides(conn, "category_overrides")


def test_account_and_counterparty_imports_report_what_changed(tmp_db, tmp_path: Path) -> None:
    db_file, conn = tmp_db
    account = {"account": "chase/checking", "numbers": [{"last4": "1234"}]}
    path = tmp_path / "accounts.yaml"
    _import_file(db_file, path, {"accounts": [account]})
    edited = {**account, "closed_date": "2026-01-31"}
    assert "Imported 1 accounts" in _import_file(db_file, path, {"accounts": [edited]})
    assert [r[0] for r in conn.execute("SELECT closed_date FROM accounts")] == ["2026-01-31"]

    path = tmp_path / "internal_counterparties.yaml"
    assert "Imported 1 " in _import_file(db_file, path, {"counterparties": ["Me", "Me"]})
    assert "Imported 1 " in _import_file(db_file, path, {"counterparties": ["Me", "Partner"]})


def test_accounts_round_trip_through_yaml(tmp_db, tmp_path: Path) -> None:
    from ledgerlift import store

    db_file, conn = tmp_db
    data = {
        "people": [{"name": "Me", "statement_names": ["MX EXAMPLE"]}, {"name": "Partner"}],
        "accounts": [
            {"account": "chase/credit-7777", "owner": "Partner", "statement_type": "chase_credit", "display_name": "Travel card",
             "closed_date": "2026-01-31", "numbers": [{"last4": "7777", "closed_date": "2025-05-05"}, {"last4": "8888"}]},
            {"account": "sofi/bank", "owner": "shared", "statement_type": "sofi_bank"},
            {"account": "sofi/bank-savings", "owner": "shared", "savings_of": "sofi/bank"},
        ],
    }
    for _ in range(2):  # importing it again doesn't double anything
        _import_file(db_file, tmp_path / "accounts.yaml", data)
    out = tmp_path / "out"
    for _ in range(2):
        store._write_vault_yamls(conn, out)
        assert yaml.safe_load((out / "accounts.yaml").read_text()) == data
        with conn:
            conn.execute("DELETE FROM accounts")
            conn.execute("DELETE FROM people")
        _import_file(db_file, out / "accounts.yaml", data)
