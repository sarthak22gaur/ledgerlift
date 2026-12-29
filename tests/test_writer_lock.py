"""Only one process may change a ledger at a time."""

from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from ledgerlift.cli import cli
from ledgerlift.writer_lock import LedgerInUseError, lock_path, writer_lock


def test_a_second_writer_is_refused_until_the_first_is_done(tmp_path: Path) -> None:
    db = tmp_path / "test.sqlite"
    with writer_lock(db):
        with pytest.raises(LedgerInUseError), writer_lock(db):
            pass
        with writer_lock(tmp_path / "other.sqlite"):
            pass
    with writer_lock(db):
        pass


def test_the_lock_stays_outside_the_folder_a_restore_replaces(paths) -> None:
    assert lock_path(paths.db) == paths.home.resolve() / "ledger.lock"


WRITES = [
    ["scan"], ["parse"], ["enrich"], ["run"], ["e2e"], ["intake"], ["rules", "import", "FILE"],
    ["accounts", "import", "FILE"], ["restore", "FILE"], ["adopt", "--from", "."],
]
READS = [
    ["status"], ["unresolved"], ["transfers"], ["reconcile"], ["coverage"], ["export"],
    ["rules", "export-yaml"], ["intake", "--dry-run"],
]


@pytest.mark.parametrize("command", WRITES, ids=" ".join)
def test_commands_that_write_stop_while_the_ledger_is_in_use(paths, tmp_path: Path, command: list[str]) -> None:
    file = tmp_path / "accounts.yaml"
    file.write_text("accounts:\n  - {institution: chase, account: checking}\n", encoding="utf-8")
    command = [str(file) if part == "FILE" else part for part in command]
    with writer_lock(paths.db):
        result = CliRunner().invoke(cli, command)
    assert result.exit_code == 1 and "already open" in result.output
    assert "already open" not in CliRunner().invoke(cli, command).output


@pytest.mark.parametrize("command", READS, ids=" ".join)
def test_commands_that_only_read_still_work(paths, command: list[str]) -> None:
    with writer_lock(paths.db):
        assert CliRunner().invoke(cli, command).exit_code == 0
