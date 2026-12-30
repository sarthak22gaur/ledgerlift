"""Backup, restore and bringing over an existing ledger."""

import json
import sqlite3
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, nullcontext
from pathlib import Path

import pytest
from click.testing import CliRunner

from ledgerlift import backup
from ledgerlift.backup import BackupError
from ledgerlift.accounts import account_of_folder
from ledgerlift.cli import cli
from ledgerlift.paths import Paths, resolve_paths
from ledgerlift.store import get_connection, init_db
from ledgerlift.writer_lock import writer_lock

TABLES = ("source_files", "statements", "raw_transactions", "transactions", "merchant_rules",
          "category_rules", "merchant_overrides", "category_overrides", "accounts")


def contents(db: Path) -> dict[str, list[tuple]]:
    with closing(sqlite3.connect(db)) as conn:
        return {t: conn.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall() for t in TABLES}


def tree(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def fill(paths: Paths, name: str = "a") -> None:
    """Create a small synthetic ledger with one statement file."""
    relative = f"chase/checking/2026/{name} é.pdf"
    statement = paths.raw / relative
    statement.parent.mkdir(parents=True)
    statement.write_bytes(f"synthetic {name}".encode())
    init_db(paths=paths)
    with closing(get_connection(paths.db)) as conn, conn:
        account_id = account_of_folder(conn, "chase", "checking").id
        conn.execute(
            "INSERT INTO source_files (file_hash, relative_path, account_id) VALUES (?, ?, ?)",
            (name, relative, account_id))
        conn.execute(
            "INSERT INTO statements (id, source_file_hash, account_type, parser_name, parser_version)"
            " VALUES (?, ?, 'checking', 'p', '1')",
            (f"s-{name}", name))
        conn.execute(
            "INSERT INTO transactions (transaction_id, source_file_hash, statement_id,"
            " account_id, account_type, transaction_date, description_raw, description_normalized,"
            " amount, direction, parser_name, parser_version, import_timestamp) VALUES (?, ?, ?,"
            " ?, 'checking', '2026-01-05', 'Shop', 'Shop', -4.5, 'debit', 'p', '1',"
            " '2026-02-01')", (f"t-{name}", name, f"s-{name}", account_id))
        conn.execute("INSERT INTO merchant_overrides (id, pattern, merchant) VALUES (?, 'shop', 'Shop')", (name,))


@pytest.fixture
def archive(paths: Paths, tmp_path: Path) -> Path:
    fill(paths)
    out = tmp_path / "backup.zip"
    backup.create_backup(paths, out)
    return out


def test_backup_then_restore_is_identical(paths: Paths, archive: Path) -> None:
    before, raw = contents(paths.db), tree(paths.raw)
    with closing(get_connection(paths.db)) as conn, conn:
        conn.execute("DELETE FROM source_files")
        conn.execute("DELETE FROM merchant_overrides")
    next(paths.raw.rglob("*.pdf")).unlink()

    result = CliRunner().invoke(cli, ["restore", str(archive), "--yes"])
    assert result.exit_code == 0, result.output
    assert contents(paths.db) == before
    assert tree(paths.raw) == raw
    [previous] = paths.backups.glob("ledger-*")
    assert contents(previous / "ledgerlift.sqlite")["transactions"] == []
    assert not backup._incoming(paths).exists() and not backup._marker(paths).exists()


def test_declining_a_restore_changes_nothing(paths: Paths, archive: Path) -> None:
    before = contents(paths.db)
    result = CliRunner().invoke(cli, ["restore", str(archive)], input="n\n")
    assert result.exit_code != 0
    assert contents(paths.db) == before
    assert not backup._incoming(paths).exists()


def rewrite(archive: Path, change) -> None:
    with zipfile.ZipFile(archive) as zf:
        entries = {n: zf.read(n) for n in zf.namelist()}
    change(entries)
    with zipfile.ZipFile(archive, "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)


def _newer_schema(entries: dict[str, bytes]) -> None:
    conn = sqlite3.connect(":memory:")
    conn.deserialize(entries["ledgerlift.sqlite"])
    conn.execute("UPDATE schema_versions SET version = 99")
    conn.commit()
    entries["ledgerlift.sqlite"] = conn.serialize()


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda e: e.pop("manifest.json"), "not a LedgerLift backup"),
        (lambda e: e.update({"raw/../../escape.pdf": b"x"}), "unexpected file"),
        (lambda e: e.update({"ledgerlift.sqlite": e["ledgerlift.sqlite"][:5000]}), ""),
        (lambda e: [e.pop(n) for n in list(e) if n.startswith("raw/")], "incomplete"),
        (_newer_schema, "newer LedgerLift"),
    ],
    ids=["no-manifest", "outside-folder", "truncated-database", "missing-statement", "newer-schema"],
)
def test_bad_backups_are_refused(paths: Paths, archive: Path, change, message: str) -> None:
    before = contents(paths.db)
    rewrite(archive, change)
    result = CliRunner().invoke(cli, ["restore", str(archive), "--yes"])
    assert result.exit_code == 1 and "Error:" in result.output and message in result.output
    assert contents(paths.db) == before
    assert not backup._incoming(paths).exists() and not list(paths.backups.glob("ledger-*"))


class PowerCut(BaseException):
    """Stops a swap without running its error handling."""


@pytest.mark.parametrize("renames_done", [0, 1, 2])
def test_next_start_settles_an_interrupted_swap(
    paths: Paths, archive: Path, monkeypatch, renames_done: int
) -> None:
    restored = contents(paths.db)
    with closing(get_connection(paths.db)) as conn, conn:
        conn.execute("DELETE FROM merchant_overrides")
    live = contents(paths.db)
    backup.prepare_restore(paths, archive)

    real, calls = Path.rename, []

    def rename(self: Path, target: Path) -> Path:
        if len(calls) == renames_done:
            raise PowerCut
        calls.append(target)
        return real(self, target)

    def unlink_marker(self: Path, missing_ok: bool = False) -> None:
        raise PowerCut

    with monkeypatch.context() as patch, pytest.raises(PowerCut):
        patch.setattr(Path, "rename", rename)
        if renames_done == 2:
            patch.setattr(Path, "unlink", unlink_marker)
        backup.activate(paths)

    result = CliRunner().invoke(cli, ["status"])
    assert result.exit_code == 0, result.output
    assert contents(paths.db) == (live if renames_done == 0 else restored)
    assert not backup._marker(paths).exists()


def test_stopping_mid_swap_does_not_lose_the_new_ledger(paths: Paths, archive: Path, monkeypatch) -> None:
    restored = contents(paths.db)
    with closing(get_connection(paths.db)) as conn, conn:
        conn.execute("DELETE FROM merchant_overrides")
    real = Path.rename

    def rename(self: Path, target: Path) -> Path:
        if self == backup._incoming(paths):
            raise KeyboardInterrupt
        return real(self, target)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", rename)
        assert CliRunner().invoke(cli, ["restore", str(archive), "--yes"]).exit_code != 0
    assert CliRunner().invoke(cli, ["status"]).exit_code == 0
    assert contents(paths.db) == restored


def test_failed_swap_puts_the_previous_ledger_back(paths: Paths, archive: Path, monkeypatch) -> None:
    before = contents(paths.db)
    backup.prepare_restore(paths, archive)
    real = Path.rename

    def rename(self: Path, target: Path) -> Path:
        if self == backup._incoming(paths):
            raise PermissionError("folder in use")
        return real(self, target)

    monkeypatch.setattr(Path, "rename", rename)
    with pytest.raises(BackupError, match="left as it was"):
        backup.activate(paths)
    assert contents(paths.db) == before
    assert not backup._marker(paths).exists()


def test_a_failed_swap_survives_a_folder_made_in_between(paths: Paths, archive: Path, monkeypatch) -> None:
    """Something recreates the empty ledger folder, and the new ledger can't be put there."""
    before = contents(paths.db)
    backup.prepare_restore(paths, archive)
    real = Path.rename

    def rename(self: Path, target: Path) -> Path:
        if self == backup._incoming(paths):
            (paths.db.parent / "raw").mkdir(parents=True, exist_ok=True)
            raise PermissionError("folder in use")
        return real(self, target)

    monkeypatch.setattr(Path, "rename", rename)
    with pytest.raises(BackupError, match="left as it was"):
        backup.activate(paths)
    assert contents(paths.db) == before


def test_starting_does_not_disturb_a_swap_in_progress(paths: Paths, archive: Path, monkeypatch) -> None:
    backup.prepare_restore(paths, archive)
    real, outputs = Path.rename, []

    def rename(self: Path, target: Path) -> Path:
        if self == backup._incoming(paths) and not outputs:
            with ThreadPoolExecutor() as pool:  # as another process would
                outputs.append(pool.submit(CliRunner().invoke, cli, ["status"]).result())
        return real(self, target)

    monkeypatch.setattr(Path, "rename", rename)
    with writer_lock(paths.db):
        backup.activate(paths)
    assert outputs[0].exit_code == 1 and "already open" in outputs[0].output
    assert contents(paths.db)["transactions"] and not backup._marker(paths).exists()


def test_restore_is_refused_when_the_database_is_elsewhere(paths: Paths, archive: Path, monkeypatch, tmp_path) -> None:
    for name in ("LEDGERLIFT_VAULT", "LEDGERLIFT_DB"):
        with monkeypatch.context() as patch:
            patch.setenv(name, str(tmp_path / "elsewhere"))
            result = CliRunner().invoke(cli, ["restore", str(archive), "--yes"])
        assert result.exit_code == 1 and name in result.output
        assert not (tmp_path / "elsewhere").exists()
    with pytest.raises(BackupError, match="source checkout"):
        backup.prepare_restore(resolve_paths({}, checkout=tmp_path), archive)


@pytest.mark.parametrize("open_elsewhere", [False, True])
@pytest.mark.parametrize("with_vault", [False, True])
def test_adopt_copies_a_checkout_and_leaves_it_alone(
    paths: Paths, tmp_path: Path, with_vault: bool, open_elsewhere: bool
) -> None:
    checkout = tmp_path / "checkout"
    (checkout / "src" / "ledgerlift").mkdir(parents=True)
    (checkout / "pyproject.toml").touch()
    env = {}
    if with_vault:
        env["LEDGERLIFT_VAULT"] = str(tmp_path / "vault")
        (checkout / ".env").write_text(f"LEDGERLIFT_VAULT={tmp_path / 'vault'}\n")
    old = resolve_paths(env, checkout=checkout)
    fill(old, "old")
    before = contents(old.db)
    with closing(get_connection(old.db)) if open_elsewhere else nullcontext() as other:
        if other:
            other.execute("INSERT INTO accounts (institution, short_name) VALUES ('late', 'write')")
            other.commit()
            before["accounts"] = [tuple(r) for r in other.execute("SELECT * FROM accounts")]
        files = tree(tmp_path)
        result = CliRunner().invoke(cli, ["adopt", "--from", str(checkout), "--yes"])
        after = tree(tmp_path)
    assert result.exit_code == 0, result.output
    # -shm is a lock table that readers of an open database share, not ledger content.
    assert {n: d for n, d in after.items() if not n.endswith("-shm")} == {
        n: d for n, d in files.items() if not n.endswith("-shm")
    }
    assert after.keys() == files.keys()
    assert contents(paths.db) == before
    assert tree(paths.raw) == tree(old.raw)


def test_adopting_a_vault_alone_says_statement_files_are_missing(paths: Paths, tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    fill(resolve_paths({"LEDGERLIFT_VAULT": str(vault), "LEDGERLIFT_HOME": str(tmp_path / "other")}))
    result = CliRunner().invoke(cli, ["adopt", "--from", str(vault), "--yes"])
    assert result.exit_code == 0, result.output
    assert "statement files are missing" in result.output
    assert contents(paths.db)["transactions"][0][0] == "t-a"


def test_adopt_needs_an_existing_ledger(paths: Paths, tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    result = CliRunner().invoke(cli, ["adopt", "--from", str(empty), "--yes"])
    assert result.exit_code == 1 and "No ledger found" in result.output
    assert not list(empty.iterdir())


def test_manifest_records_versions_and_counts(archive: Path) -> None:
    with zipfile.ZipFile(archive) as zf:
        manifest = json.loads(zf.read("manifest.json"))
        assert "raw/chase/checking/2026/a é.pdf" in zf.namelist()
    assert manifest["schema_version"] == 5
    assert manifest["counts"]["transactions"] == manifest["counts"]["raw files"] == 1


def test_backup_zip_never_replaces_a_file(paths: Paths, archive: Path, tmp_path: Path) -> None:
    folder = tmp_path / "backups"
    for _ in range(3):
        result = CliRunner().invoke(cli, ["backup-zip", "--out", str(folder)])
        assert result.exit_code == 0, result.output
    names = sorted(path.stem for path in folder.iterdir())
    assert len(names) == 3 and [name[len(names[0]):] for name in names] == ["", "-2", "-3"]

    before = archive.read_bytes()
    result = CliRunner().invoke(cli, ["backup-zip", "--out", str(archive)])
    assert result.exit_code == 1 and "already exists" in result.output
    assert archive.read_bytes() == before
