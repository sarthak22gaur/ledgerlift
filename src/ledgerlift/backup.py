"""Back up, restore and bring over whole ledgers (database plus statement files).

A replacement ledger is built and checked in `ledger.incoming`, then swapped in with two
renames. A marker file written before the first rename lets the next start finish the swap
or put the previous ledger back.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import tempfile
import zipfile
import zlib
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from dotenv import dotenv_values

from ledgerlift import __version__, migrations
from ledgerlift.paths import (
    DB_ENV_VAR,
    DB_NAME,
    HOME_ENV_VAR,
    VAULT_ENV_VAR,
    Paths,
    is_checkout,
    resolve_paths,
)
from ledgerlift.store import close_connections
from ledgerlift.writer_lock import writer_lock

MANIFEST_NAME = "manifest.json"
BACKUP_FORMAT = 1

_COUNT_QUERIES = {
    "source files": "SELECT COUNT(*) FROM source_files",
    "statements": "SELECT COUNT(*) FROM statements",
    "transactions": "SELECT COUNT(*) FROM transactions",
    "merchant rules": "SELECT COUNT(*) FROM merchant_rules WHERE source='user'",
    "category rules": "SELECT COUNT(*) FROM category_rules WHERE source='user'",
    "merchant overrides": "SELECT COUNT(*) FROM merchant_overrides",
    "category overrides": "SELECT COUNT(*) FROM category_overrides",
    "accounts": "SELECT COUNT(*) FROM accounts",
    "people": "SELECT COUNT(*) FROM people",
}


class BackupError(Exception):
    """A backup, restore or bring-over could not be completed."""


def _files_under(folder: Path) -> list[Path]:
    return sorted(p for p in folder.rglob("*") if p.is_file())


def _describe(db: Path, raw: Path) -> tuple[int, dict[str, int]]:
    """Check a database and return its schema version and contents."""
    with closing(migrations.open_for_reading(db)) as conn:
        migrations.check_integrity(conn)
        version = migrations.read_version(conn)
        if version is None:
            raise BackupError(f"There is no ledger in {db}")
        migrations.check_supported(version)
        counts = {name: conn.execute(sql).fetchone()[0] for name, sql in _COUNT_QUERIES.items()}
    counts["raw files"] = len(_files_under(raw))
    return version, counts


def current_counts(paths: Paths) -> dict[str, int] | None:
    """Count the live ledger's contents, or None if there is no readable ledger."""
    if not paths.db.exists():
        return None
    try:
        return _describe(paths.db, paths.raw)[1]
    except (BackupError, migrations.SchemaError, sqlite3.Error):
        return None


def create_backup(paths: Paths, out: Path) -> dict[str, int]:
    """Write a zip holding a database snapshot, the statement files and a manifest."""
    if not paths.db.exists():
        raise BackupError(f"Nothing to back up: {paths.db} does not exist")
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".ledgerlift-backup-", dir=out.parent) as tmp:
        db = Path(tmp) / DB_NAME
        migrations.snapshot(paths.db, db)
        files = _files_under(paths.raw)
        version, counts = _describe(db, paths.raw)
        counts["raw files"] = len(files)
        manifest = {
            "format": BACKUP_FORMAT,
            "app_version": __version__,
            "schema_version": version,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "counts": counts,
        }
        partial = Path(tmp) / "backup.zip"
        with zipfile.ZipFile(
            partial, "w", zipfile.ZIP_DEFLATED, compresslevel=6, strict_timestamps=False
        ) as zf:
            zf.writestr(MANIFEST_NAME, json.dumps(manifest, indent=2))
            zf.write(db, DB_NAME)
            for path in files:
                zf.write(path, f"raw/{path.relative_to(paths.raw).as_posix()}")
        os.replace(partial, out)
    return counts


# --- Replacing the live ledger -------------------------------------------------


def _incoming(paths: Paths) -> Path:
    return paths.home / "ledger.incoming"


def _marker(paths: Paths) -> Path:
    return paths.home / "ledger.swap.json"


def replace_blocker(paths: Paths) -> str | None:
    """Explain why the ledger can't be replaced here, or return None if it can."""
    if paths.db_env_var:
        return (
            f"The database location is set by {paths.db_env_var}. "
            "Unset it to restore into LedgerLift's own folder."
        )
    if paths.checkout:
        return (
            "LedgerLift is running from a source checkout, which keeps its ledger in data/. "
            f"Use the installed app, or set {HOME_ENV_VAR}."
        )
    return None


@contextmanager
def _staging(paths: Paths) -> Iterator[Path]:
    blocker = replace_blocker(paths)
    if blocker:
        raise BackupError(blocker)
    recover(paths)
    discard(paths)
    folder = _incoming(paths)
    folder.mkdir(parents=True)
    try:
        yield folder
    except BaseException:
        discard(paths)
        raise


def discard(paths: Paths) -> None:
    """Delete a prepared replacement that will not be used."""
    if _marker(paths).exists():
        return  # a swap was interrupted, and recover() may need the folder
    if _incoming(paths).exists():
        shutil.rmtree(_incoming(paths))


def _read_manifest(zf: zipfile.ZipFile) -> dict[str, Any]:
    names = zf.namelist()
    if MANIFEST_NAME not in names or DB_NAME not in names:
        raise BackupError("This zip is not a LedgerLift backup.")
    try:
        manifest = json.loads(zf.read(MANIFEST_NAME))
        backup_format, counts = manifest["format"], manifest["counts"]
    except (ValueError, KeyError, TypeError) as exc:
        raise BackupError("The backup is damaged, so it can't be restored. Nothing was changed.") from exc
    if backup_format != BACKUP_FORMAT or not isinstance(counts, dict):
        raise BackupError("This backup was made by a newer LedgerLift. Update and try again.")
    for name in names:
        path = PurePosixPath(name)
        if name in (MANIFEST_NAME, DB_NAME):
            continue
        if path.parts[:1] != ("raw",) or ".." in path.parts:
            raise BackupError(f"The backup contains an unexpected file: {name}")
    return manifest


def prepare_restore(paths: Paths, archive: Path) -> dict[str, int]:
    """Unpack and check a backup beside the live ledger. Returns what it contains."""
    with _staging(paths) as folder:
        try:
            with zipfile.ZipFile(archive) as zf:
                manifest = _read_manifest(zf)
                zf.extractall(folder)  # verifies each file's checksum
        except (zipfile.BadZipFile, zlib.error, EOFError, RuntimeError) as exc:
            if not zipfile.is_zipfile(archive):
                raise BackupError("This file isn't a LedgerLift backup. Those are zip files.") from exc
            raise BackupError("The backup is damaged, so it can't be restored. Nothing was changed.") from exc
        (folder / MANIFEST_NAME).unlink()
        try:
            counts = _finish_staging(folder)
        except migrations.OlderLedger as exc:
            raise BackupError(
                "This backup was made by an older LedgerLift, whose ledgers this version can't open. "
                "Nothing was changed."
            ) from exc
        if counts != manifest["counts"]:
            raise BackupError("The backup is incomplete or was changed, so it can't be restored. Nothing was changed.")
        return counts


def _find_ledger(source: Path) -> tuple[Path, Path]:
    """Return the database and statement folder of an existing ledger."""
    source = source.expanduser().resolve()
    if source.name == "data" and is_checkout(source.parent):
        source = source.parent
    if is_checkout(source):
        # A checkout may keep its database elsewhere through its own .env file.
        settings = dotenv_values(source / ".env")
        env = {
            name: str(source / Path(settings[name]).expanduser())
            for name in (DB_ENV_VAR, VAULT_ENV_VAR, HOME_ENV_VAR)
            if settings.get(name)
        }
        old = resolve_paths(env, checkout=source)
        db, raw = old.db, old.raw
    else:
        folder = source / "ledger" if (source / "ledger" / DB_NAME).is_file() else source
        db, raw = folder / DB_NAME, folder / "raw"
    if not db.is_file():
        raise BackupError(f"No ledger found at {db}")
    return db, raw


def prepare_adopt(paths: Paths, source: Path) -> dict[str, int]:
    """Copy another ledger beside the live one, leaving the original untouched."""
    db, raw = _find_ledger(source)
    if db == paths.db.resolve():
        raise BackupError("That is the ledger LedgerLift already uses")
    with _staging(paths) as folder:
        migrations.snapshot(db, folder / DB_NAME)
        if raw.is_dir():
            shutil.copytree(raw, folder / "raw")
        return _finish_staging(folder)


def _finish_staging(folder: Path) -> dict[str, int]:
    (folder / "raw").mkdir(exist_ok=True)
    db = folder / DB_NAME
    _, counts = _describe(db, folder / "raw")
    migrations.upgrade(db, backups=None)  # the original is still in the backup or source
    return counts


def activate(paths: Paths) -> Path | None:
    """Swap the prepared ledger in. Returns where the previous ledger was kept."""
    close_connections()
    ledger = paths.db.parent
    previous = None
    if ledger.exists():
        if _files_under(ledger):
            previous = paths.backups / f"ledger-{migrations.timestamp()}"
            paths.backups.mkdir(parents=True, exist_ok=True)
        else:
            shutil.rmtree(ledger)  # only the empty folders made at startup

    marker = _marker(paths)
    partial = marker.with_name(marker.name + ".partial")
    with open(partial, "w", encoding="utf-8") as fh:
        json.dump({"previous": previous.name if previous else None}, fh)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(partial, marker)

    try:
        if previous is not None:
            ledger.rename(previous)
        _incoming(paths).rename(ledger)
    except OSError as exc:
        recover(paths)
        if _incoming(paths).exists():
            raise BackupError(f"Could not replace the ledger, so it was left as it was: {exc}") from exc
    marker.unlink(missing_ok=True)
    return previous


def recover_interrupted_swap(paths: Paths) -> None:
    """Settle a swap that a crash left half done. Raises LedgerInUseError while one is running."""
    if _marker(paths).exists():
        with writer_lock(paths.home / "ledger" / DB_NAME):
            recover(paths)


def recover(paths: Paths) -> None:
    """Settle an interrupted swap while holding the ledger. Call before anything creates folders."""
    marker = _marker(paths)
    if not marker.exists():
        return
    name = json.loads(marker.read_text(encoding="utf-8"))["previous"]
    previous = paths.backups / name if name else None
    ledger, incoming = paths.home / "ledger", _incoming(paths)

    def is_missing() -> bool:
        if ledger.exists() and not _files_under(ledger):
            shutil.rmtree(ledger)  # empty folders made meanwhile. The ledger itself was moved away
        return not ledger.exists()

    if is_missing():
        try:
            incoming.rename(ledger)
        except OSError:
            if previous is not None and previous.exists() and is_missing():
                previous.rename(ledger)
            elif incoming.exists():
                raise
    marker.unlink()
