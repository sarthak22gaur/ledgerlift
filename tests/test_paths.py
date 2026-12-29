"""Where the ledger lives for each way of running LedgerLift."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import platformdirs
import pytest

import ledgerlift
from ledgerlift.paths import resolve_paths


def test_checkout_keeps_its_data_layout(tmp_path: Path) -> None:
    paths = resolve_paths({}, checkout=tmp_path)
    data = tmp_path / "data"
    assert (paths.db, paths.raw) == (data / "state" / "ledgerlift.sqlite", data / "raw")
    assert (paths.statements, paths.exports) == (data / "statements", data / "exports")
    assert (paths.logs, paths.rules) == (data / "logs", data / "rules")


def test_checkout_with_a_vault_moves_only_the_database(tmp_path: Path) -> None:
    vault = tmp_path / "vault"
    paths = resolve_paths({"LEDGERLIFT_VAULT": str(vault)}, checkout=tmp_path)
    assert paths.db == vault.resolve() / "ledgerlift.sqlite"
    assert paths.vault == vault.resolve()
    assert paths.raw == tmp_path / "data" / "raw"


def test_home_variable_wins_over_checkout_and_user_folder(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(platformdirs, "user_data_path", lambda *a, **k: tmp_path / "user")
    assert resolve_paths({}).home == tmp_path / "user"
    home = tmp_path / "home"
    for checkout in (None, tmp_path):
        paths = resolve_paths({"LEDGERLIFT_HOME": str(home)}, checkout=checkout)
        assert paths.db == home.resolve() / "ledger" / "ledgerlift.sqlite"
        assert not paths.checkout


@pytest.mark.parametrize("from_checkout", [True, False])
def test_only_a_checkout_reads_its_env_file(tmp_path: Path, from_checkout: bool) -> None:
    """An installed copy must not pick up a .env from a folder above it."""
    root = tmp_path / "root"
    shutil.copytree(
        Path(ledgerlift.__file__).parent, root / "src" / "ledgerlift",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    if from_checkout:
        (root / "pyproject.toml").touch()
    (root / ".env").write_text(f"LEDGERLIFT_VAULT={tmp_path / 'vault'}\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("LEDGERLIFT_")}
    env |= {"PYTHONPATH": str(root / "src"), "HOME": str(tmp_path / "user")}

    def database(**extra: str) -> Path:
        code = "import ledgerlift.cli as c; print(c.resolve_paths().db)"
        result = subprocess.run(
            [sys.executable, "-c", code], env=env | extra, cwd=root,
            capture_output=True, text=True, check=True,
        )
        return Path(result.stdout.strip())

    if from_checkout:
        assert database() == (tmp_path / "vault").resolve() / "ledgerlift.sqlite"
        chosen = tmp_path / "chosen.sqlite"
        assert database(LEDGERLIFT_DB=str(chosen)) == chosen.resolve()
    else:
        home = tmp_path / "home"
        assert database(LEDGERLIFT_HOME=str(home)) == home.resolve() / "ledger" / "ledgerlift.sqlite"
