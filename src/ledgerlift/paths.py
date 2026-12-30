"""Where LedgerLift keeps its files."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path

from ledgerlift.config import SUPPORTED_SOURCES

DB_NAME = "ledgerlift.sqlite"

DB_ENV_VAR = "LEDGERLIFT_DB"
VAULT_ENV_VAR = "LEDGERLIFT_VAULT"
HOME_ENV_VAR = "LEDGERLIFT_HOME"


@dataclass(frozen=True)
class Paths:
    """Resolved locations for one ledger."""

    home: Path
    db: Path
    raw: Path
    statements: Path
    exports: Path
    logs: Path
    rules: Path
    backups: Path
    inbox: Path  # files added in the app and not imported yet, each in a folder of its own
    removed: Path
    vault: Path | None = None
    db_env_var: str | None = None  # the variable that placed the database, if any
    checkout: bool = False  # True for the data/ layout of a source checkout

    @property
    def settings(self) -> Path:
        """App settings. They belong to this computer, so they stay out of the ledger."""
        return (self.home / "state" if self.checkout else self.home) / "settings.json"

    def ensure_dirs(self) -> None:
        """Create all required data directories if they don't exist."""
        for institution, accounts in SUPPORTED_SOURCES.items():
            for account in accounts:
                (self.raw / institution / account).mkdir(parents=True, exist_ok=True)
        for folder in (self.exports, self.logs, self.rules, self.backups):
            folder.mkdir(parents=True, exist_ok=True)


def free_path(folder: Path, name: str) -> Path:
    """The path for a new file, numbered if the name is taken."""
    path, number = folder / name, 2
    while path.exists():
        path = folder / f"{Path(name).stem} ({number}){Path(name).suffix}"
        number += 1
    return path


def is_checkout(root: Path) -> bool:
    return (root / "pyproject.toml").is_file() and (root / "src" / "ledgerlift").is_dir()


def running_checkout() -> Path | None:
    """The source checkout this code runs from, or None for an installed copy."""
    root = Path(__file__).resolve().parents[2]
    return root if is_checkout(root) else None


def resolve_paths(
    env: Mapping[str, str | None] | None = None, checkout: Path | None = None
) -> Paths:
    """Resolve every location from the environment.

    Home: $LEDGERLIFT_HOME, then the checkout's data/ folder when running from
    source, then the per-user data folder.
    Database: $LEDGERLIFT_DB, then $LEDGERLIFT_VAULT/ledgerlift.sqlite, then home.
    """
    if env is None:
        env = os.environ
        checkout = running_checkout()

    def from_env(name: str) -> Path | None:
        value = env.get(name)
        return Path(value).expanduser().resolve() if value else None

    home = from_env(HOME_ENV_VAR)
    use_checkout = home is None and checkout is not None
    if use_checkout:
        home = checkout / "data"
        db, raw = home / "state" / DB_NAME, home / "raw"
        # Under state/ so that safety copies stay ignored by git.
        statements, backups = home / "statements", home / "state" / "backups"
        inbox, removed = home / "state" / "inbox", home / "state" / "removed"
    else:
        if home is None:
            from platformdirs import user_data_path  # noqa: PLC0415

            home = user_data_path("LedgerLift", appauthor=False)
        db, raw = home / "ledger" / DB_NAME, home / "ledger" / "raw"
        # Files put here by hand lie directly in the folder, so the two uses don't mix.
        statements, backups = home / "inbox", home / "backups"
        inbox, removed = home / "inbox", home / "removed"

    vault = from_env(VAULT_ENV_VAR)
    env_db = from_env(DB_ENV_VAR)
    db_env_var = None
    if env_db is not None:
        db, db_env_var = env_db, DB_ENV_VAR
    elif vault is not None:
        db, db_env_var = vault / DB_NAME, VAULT_ENV_VAR

    return Paths(
        home=home,
        db=db,
        raw=raw,
        statements=statements,
        exports=home / "exports",
        logs=home / "logs",
        rules=home / "rules",
        backups=backups,
        inbox=inbox,
        removed=removed,
        vault=vault,
        db_env_var=db_env_var,
        checkout=use_checkout,
    )


def read_resource(name: str) -> str:
    """Read a text file shipped inside the package."""
    return (files("ledgerlift") / name).read_text(encoding="utf-8")
