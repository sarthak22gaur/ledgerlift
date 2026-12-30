"""Add statement files: check them, ask what only the user knows, then save them.

A file waits in a folder of its own in the inbox until it is saved, so it is still there
after a restart. Everything else about it is worked out again from the file. All functions
that change something run on one thread.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock
from typing import Any

from ledgerlift import store
from ledgerlift.accounts import (
    Owner,
    accounts_by_id,
    create_account,
    find_account,
    learn_numbers,
    list_people,
    only_person,
    suggest_display_name,
)
from ledgerlift.detection import Detected, covered_by, detect, find_accounts, is_covered
from ledgerlift.hashing import hash_file
from ledgerlift.linking import NeedsAnswers, is_export, override_text, save_statement, saved_statement
from ledgerlift.models import CanonicalTransaction
from ledgerlift.overlaps import Purchase, Question
from ledgerlift.parsers import STATEMENT_TYPES
from ledgerlift.parsers.base import ParseError
from ledgerlift.paths import Paths, free_path
from ledgerlift.pipeline import _now_iso, account_of_file, discover_source_files, parse_file
from ledgerlift.services import NotPossible
from ledgerlift.services.people import owner_of_new
from ledgerlift.services.statements import balance_check

logger = logging.getLogger(__name__)

MAX_FILE_SIZE = 50 * 1024 * 1024

CHECKING = "checking"
READY = "ready"
NEEDS_ANSWER = "needs_answer"
NEEDS_ACCOUNT = "needs_account"
DUPLICATE = "duplicate"
OVERLAP = "overlap"  # a statement for these days is already saved
UNSUPPORTED = "unsupported"
UNREADABLE = "unreadable"
KEPT_PREVIOUS = "kept_previous"  # it couldn't be read again, so nothing changed
IMPORTED = "imported"

_LISTED_ROWS = 500


@dataclass
class Item:
    """One file that was added, and what is known about it so far."""

    id: str  # the hash of its contents
    name: str
    path: Path
    waiting: bool = True  # in the inbox. False for a saved file that is read again
    state: str = CHECKING
    detected: Detected | None = None
    owner: Owner | None = None  # whose file it is, if the user said so when adding it
    account: int | None = None  # chosen by the user
    suggested: bool = False  # the account was only suggested, while there was one person
    answers: dict[str, str] = field(default_factory=dict)
    import_anyway: bool = False
    changed: bool = False  # the result did, since the user looked at it
    alone: bool = False  # the result is shown without the other files that wait
    details: dict[str, Any] = field(default_factory=dict)  # what the page shows
    together: dict[str, Any] = field(default_factory=dict)  # the details if the others are imported too

    def describe(self) -> dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "state": self.state, "changed": self.changed, "alone": self.alone,
            **{key: value for key, value in self.details.items() if key not in ("slug", "lasting_id")},
        }

    @property
    def kinds(self) -> set[str]:
        return set(self.detected.reads) if self.detected else set()


def _keeps_promise(details: dict[str, Any], expected: dict[str, Any]) -> bool:
    """Whether an import does what its preview said: into which account, whose that is, and what it adds."""
    def promise(details: dict[str, Any]) -> tuple:
        account = details.get("account") or {}
        return details.get("slug"), account.get("name"), account.get("ownerId"), details.get("counts")

    # An account that is added by an import has no lasting ID yet, but its short name is known.
    return promise(details) == promise(expected) and expected.get("lasting_id") in (None, details["account"]["id"])


# --- File names -----------------------------------------------------------------


def safe_name(name: str) -> str:
    """Make a file name that works on every system and can't point to another folder."""
    name = re.split(r"[/\\]", name)[-1]
    name = re.sub(r'[\x00-\x1f\x7f<>:"|?*]', "_", name).strip(" .")
    stem, suffix = os.path.splitext(name)
    stem = stem.strip(" .")[:100] or "statement"
    if re.fullmatch(r"(con|prn|aux|nul|com\d|lpt\d)(\..*)?", stem, re.IGNORECASE):
        stem = f"_{stem}"
    return stem + suffix.lower()


def check_first_bytes(name: str, start: bytes) -> None:
    """Refuse a file whose contents can't be what its name says."""
    suffix = Path(safe_name(name)).suffix  # the name it gets, or one like "...pdf" would lose its ending
    if suffix not in (".pdf", ".csv"):
        raise NotPossible("LedgerLift reads PDF and CSV files.")
    if suffix == ".pdf" and b"%PDF-" not in start[:1024]:
        raise NotPossible("This file is named .pdf but isn't a PDF.")
    if suffix == ".csv" and (b"\x00" in start or start.startswith((b"%PDF-", b"PK\x03\x04"))):
        raise NotPossible("This file is named .csv but isn't a CSV.")


def _folder(relative_path: str | None) -> str | None:
    """The bank and account folder of a path below raw/, such as chase/credit-2."""
    parts = (relative_path or "").split("/")
    return "/".join(parts[:2]) if len(parts) > 2 else None


# --- Descriptions for the page --------------------------------------------------


def describe_purchase(purchase: Purchase) -> dict[str, Any]:
    amount = purchase.cents / 100
    return {
        "date": purchase.day.isoformat(),
        "description": purchase.description,
        "amount": -amount if purchase.direction == "debit" else amount,
        "reference": purchase.reference,
    }


def describe_question(question: Question, conn: sqlite3.Connection | None = None) -> dict[str, Any]:
    """Describe a question for the page. One about overrides needs `conn` to say what they are."""

    def side(purchase: Purchase) -> dict[str, Any]:
        described = describe_purchase(purchase)
        if question.about_override:
            described["override"] = override_text(conn, purchase.key)
        return described

    return {
        "id": question.id,
        "kind": "override" if question.about_override else "same",
        "pairs": [{"file": side(row), "ledger": side(known)} for row, known in zip(question.rows, question.known)],
    }


def _describe_transaction(txn: CanonicalTransaction) -> dict[str, Any]:
    return {
        "date": txn.transaction_date.isoformat(),
        "description": txn.description_normalized,
        "amount": float(txn.amount),
        "reference": txn.reference_number,
    }


# --- The inbox ------------------------------------------------------------------


class Inbox:
    """The files being added. Reading the list is safe from any thread."""

    def __init__(self, paths: Paths) -> None:
        self._paths = paths
        self._items: dict[str, Item] = {}
        self._lock = Lock()
        self._outdated: set[str] = set()  # the kinds of files that were read but not previewed yet
        self._lasting: set[int] = set()  # the accounts there were before the preview

    def load(self, conn: sqlite3.Connection) -> bool:
        """Find the files left from last time. Returns whether there are any."""
        if not self._paths.inbox.is_dir():
            return False
        for folder in sorted(self._paths.inbox.iterdir()):
            if folder.name.startswith(".incoming-"):
                folder.unlink(missing_ok=True)  # an upload that never finished
            elif folder.is_dir() and re.fullmatch(r"[0-9a-f]{64}", folder.name):
                files = [path for path in folder.iterdir() if path.is_file()]
                if not files or self._is_saved(conn, folder.name):
                    shutil.rmtree(folder)  # it was imported just before the app stopped
                else:
                    self._put(Item(folder.name, files[0].name, files[0]))
        return bool(self._items)

    @staticmethod
    def _is_saved(conn: sqlite3.Connection, file_hash: str) -> bool:
        file = store.get_source_file(conn, file_hash)
        return file is not None and file["parse_status"] == "parsed"

    def _put(self, item: Item) -> None:
        with self._lock:
            self._items[item.id] = item

    def items(self) -> list[Item]:
        with self._lock:
            return list(self._items.values())

    def describe(self) -> list[dict[str, Any]]:
        return [item.describe() for item in self.items()]

    def get(self, item_id: str) -> Item:
        with self._lock:
            if item_id not in self._items:
                raise NotPossible("This file is no longer in the list.")
            return self._items[item_id]

    def add(self, uploaded: Path, name: str, owner: Owner | None = None) -> Item:
        """Take over a file that was just uploaded. The same file twice is one item.

        `owner` is whose file it is, if the user said so.
        """
        name = safe_name(name)
        file_hash = hash_file(uploaded)
        folder = self._paths.inbox / file_hash
        with self._lock:
            current = self._items.get(file_hash)
            if current is not None and current.waiting and current.state != IMPORTED:
                uploaded.unlink()
                if owner is not None and owner != current.owner:
                    current = self._items[file_hash] = Item(file_hash, current.name, current.path, owner=owner)
                return current
            shutil.rmtree(folder, ignore_errors=True)
            folder.mkdir(parents=True)
            path = folder / name
            os.replace(uploaded, path)
            self._items[file_hash] = item = Item(file_hash, name, path, owner=owner)
            return item

    def add_copy(self, path: Path) -> Item:
        partial = self._paths.inbox / f".incoming-{hash_file(path)}"
        partial.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, partial)
        return self.add(partial, path.name)

    def add_saved(self, file_hash: str, path: Path) -> Item:
        """List a file that is already in the raw folder, to ask about it."""
        item = Item(file_hash, path.name, path, waiting=False)
        self._put(item)
        return item

    def remove(self, conn: sqlite3.Connection, item_id: str) -> None:
        item = self.get(item_id)
        if item.waiting:
            shutil.rmtree(self._paths.inbox / item.id, ignore_errors=True)
        with self._lock:
            self._items.pop(item_id, None)
        if item.state != IMPORTED:
            self.preview(conn, item.kinds)

    # --- Checking ---

    def check(
        self,
        conn: sqlite3.Connection,
        progress: Callable[[int, int, str], None] = lambda *_: None,
        stopping: Callable[[], bool] = lambda: False,
        more_coming: Callable[[], bool] = lambda: False,
    ) -> None:
        """Read the new files, then work out what importing them would do.

        That can only change for files of the same kind. If another check follows, it does this
        for the files of both.
        """
        new = [item for item in self.items() if item.detected is None]
        for number, item in enumerate(new):
            if stopping():
                return
            progress(number, len(new), item.name)
            try:
                item.detected = detect(item.path, item.id)
            except Exception:
                logger.exception("Checking %s failed", item.name)
                item.detected = Detected(reason="Something went wrong while reading this file.")
            self._outdated |= item.kinds
        if not more_coming():
            self.preview(conn, self._outdated)
            self._outdated = set()

    def preview(self, conn: sqlite3.Connection, kinds: set[str] | None = None) -> None:
        """Import everything that is ready, note the results, and undo it.

        This way files added together are also compared with each other. With `kinds`, only
        files of these kinds are looked at, and those that have no result yet.
        """
        items = [i for i in self._in_order() if kinds is None or i.kinds & kinds or i.state == CHECKING]
        outcomes = []
        with store.transaction(conn, keep=False):
            self._lasting = set(accounts_by_id(conn))
            for item in items:
                outcomes.append((item, *self._save(conn, item, self._place(conn, item))))
        for item, state, details in outcomes:
            item.together = details
            if item.alone:
                with store.transaction(conn, keep=False):
                    state, details = self._save(conn, item, self._place(conn, item))
            item.details, item.state = details, state

    def _in_order(self) -> list[Item]:
        """The unfinished items, starting with the earliest period."""

        def start(item: Item) -> tuple[str, str]:
            days = [
                read.parsed.metadata.statement_start_date.isoformat()
                for read in item.detected.reads.values()
                if read.parsed.metadata.statement_start_date
            ]
            return min(days, default=""), item.name

        return sorted((i for i in self.items() if i.detected is not None and i.state != IMPORTED), key=start)

    def _place(self, conn: sqlite3.Connection, item: Item) -> str | None:
        """The path below raw/ of a file that already has one."""
        file = store.get_source_file(conn, item.id)
        if file is not None and (self._paths.raw / file["relative_path"]).is_file():
            return file["relative_path"]
        return None if item.waiting else item.path.relative_to(self._paths.raw).as_posix()

    @staticmethod
    def _owner(conn: sqlite3.Connection, item: Item) -> Owner | None:
        """Whose the user said this file is, unless that person was removed since."""
        gone = item.owner is not None and item.owner.id is not None and item.owner.id not in list_people(conn)
        return None if gone else item.owner

    def _save(
        self, conn: sqlite3.Connection, item: Item, relative_path: str | None
    ) -> tuple[str, dict[str, Any]]:
        """Save one file inside the caller's transaction, or say what it still needs."""
        conn.execute("SAVEPOINT file")
        try:
            state, details = self._try_to_save(conn, item, relative_path)
        except BaseException:
            conn.execute("ROLLBACK TO file")
            raise
        finally:
            conn.execute("RELEASE file")
        return state, details

    def _try_to_save(
        self, conn: sqlite3.Connection, item: Item, relative_path: str | None
    ) -> tuple[str, dict[str, Any]]:
        known = store.get_source_file(conn, item.id)
        saved = saved_statement(conn, item.id)
        if known is not None and known["parse_status"] == "parsed" and saved is not None:
            return DUPLICATE, {
                "added_on": saved["imported_at"][:10],
                "account": find_account(conn, known["account_id"]).describe(),
            }
        detected = item.detected
        if not detected.reads:
            if saved is not None:
                return KEPT_PREVIOUS, {"message": detected.reason}
            return UNREADABLE if detected.supported else UNSUPPORTED, {"message": detected.reason}

        owner = self._owner(conn, item)
        found = find_accounts(conn, list(detected.reads), detected.numbers, owner)
        account = found.account
        any_read = next(iter(detected.reads.values()))
        meta = any_read.parsed.metadata
        details: dict[str, Any] = {
            "period": {
                "start": meta.statement_start_date.isoformat() if meta.statement_start_date else None,
                "end": meta.statement_end_date.isoformat(),
            },
            # Those that only exist while this is tried out can't be chosen.
            "accounts": [account.describe() for account in found.possible if account.id in self._lasting],
            "new_accounts": [
                {
                    "statement_type": kind,
                    "label": STATEMENT_TYPES[kind].label,
                    "name": suggest_display_name(kind, detected.numbers),
                }
                for kind in detected.reads
            ],
            "numbers": list(detected.numbers),
            "transactions": len(any_read.parsed.raw_transactions),
        }
        chosen = find_account(conn, item.account) if item.account is not None else None
        if item.suggested and only_person(conn) is None:
            chosen = None  # it can be someone else's since
        if saved is not None:
            account = find_account(conn, known["account_id"])
        elif chosen is not None:
            account = chosen
        elif account is None and known is not None and owner is None:
            account = find_account(conn, known["account_id"])
        elif found.by_number and owner is not None and owner.id != account.owner_id and len(list_people(conn)) > 1:
            # The user said it is someone else's, so they should know why it goes here.
            details["by_number"] = next(number for number in detected.numbers if number in account.numbers)
        is_new = account is None and found.new_for is not None
        if account is None and not is_new:
            return NEEDS_ACCOUNT, details | {"owner_known": owner is not None}
        if is_new:
            [kind] = detected.reads
            account = create_account(conn, found.new_for.id, kind, None, detected.numbers, _folder(relative_path))
        kind = account.statement_type
        if kind not in detected.reads:
            return NEEDS_ACCOUNT, details

        read = detected.reads[kind]
        details["account"], details["slug"] = account.describe() | {"is_new": is_new}, account.slug
        details["lasting_id"] = account.id if account.id in self._lasting else None
        details["balance"] = balance_check(read.parsed)
        if saved is None and not is_export(item.name) and not item.import_anyway:
            if is_covered(conn, item.id, account.id, covered_by(read, detected.numbers)):
                return OVERLAP, details

        details["new_numbers"] = [] if is_new else learn_numbers(
            conn, account.id, detected.numbers, chosen=chosen is not None
        )
        year = meta.statement_end_date.year
        relative_path = relative_path or f"{account.slug}/{year}/{item.name}"
        conn.execute(
            "INSERT INTO source_files (file_hash, relative_path, account_id) VALUES (?, ?, ?) "
            "ON CONFLICT(file_hash) DO UPDATE SET relative_path = excluded.relative_path, "
            "account_id = excluded.account_id",
            (item.id, relative_path, account.id),
        )
        try:
            result = save_statement(conn, item.id, read.parsed, account, _now_iso(), item.answers)
        except NeedsAnswers as exc:
            conn.execute("ROLLBACK TO file")
            return NEEDS_ANSWER, {**details, "questions": [describe_question(q) for q in exc.questions]}
        except ParseError as exc:
            conn.execute("ROLLBACK TO file")
            return UNREADABLE if saved is None else KEPT_PREVIOUS, {"message": str(exc)}
        details["counts"] = {
            "total": len(read.parsed.raw_transactions),
            "new": result.new,
            "already": len(result.already),
            "missing": result.missing,
        }
        details["matched"] = [_describe_transaction(txn) for txn in result.already[:_LISTED_ROWS]]
        return READY, details

    # --- Answers from the user ---

    def change(
        self,
        conn: sqlite3.Connection,
        item_id: str,
        account: int | None = None,
        new_account: tuple[str, str | None, Owner | None] | None = None,
        answers: dict[str, str] | None = None,
        import_anyway: bool | None = None,
        again: bool = False,
        same_for: list[str] = [],
    ) -> None:
        """Note what the user decided about a file, then check everything again.

        `same_for` has other files that are waiting for an account and get the same one, also if
        it is new.
        """
        item = self.get(item_id)
        if item.state == IMPORTED:
            raise NotPossible("This file was already imported.")
        if new_account is not None:
            kind, name, owner = new_account
            if item.detected is None or kind not in item.detected.reads:
                raise NotPossible("This file doesn't belong to that kind of account.")
            owner_id = owner_of_new(conn, owner)
            with store.transaction(conn):
                # The accounts suggested for other files come first, so that this one can't take
                # their place and make them uncertain.
                for other in self._in_order():
                    if other is not item and other.details.get("account", {}).get("is_new"):
                        [other_kind] = other.detected.reads
                        other.account = create_account(
                            conn, other.details["account"]["ownerId"], other_kind, None, other.detected.numbers,
                            _folder(self._place(conn, other)),
                        ).id
                        other.suggested = only_person(conn) is not None
                account = create_account(
                    conn, owner_id, kind, name, item.detected.numbers, _folder(self._place(conn, item))
                ).id
        if account is not None:
            found = find_account(conn, account)
            if found is None or item.detected is None or found.statement_type not in item.detected.reads:
                raise NotPossible("This file doesn't belong to that kind of account.")
            item.account, item.suggested, item.answers, item.import_anyway = account, False, {}, False
            for other in self.items():
                # A file with another number is about another card, so that has its own answer.
                if other.id in same_for and other.state == NEEDS_ACCOUNT and (
                    (other.kinds, other.detected.numbers) == (item.kinds, item.detected.numbers)
                ):
                    other.account, other.suggested = account, False
        item.answers.update(answers or {})
        item.changed = False
        if import_anyway is not None:
            item.import_anyway = import_anyway
        self._outdated |= item.kinds
        if again:
            item.detected = None
        self.check(conn)

    # --- Importing ---

    def import_ready(
        self,
        conn: sqlite3.Connection,
        progress: Callable[[int, int, str], None] = lambda *_: None,
        stopping: Callable[[], bool] = lambda: False,
        only: str | None = None,
    ) -> int:
        """Save every file that is ready, or only one. Returns how many were saved.

        Each is saved completely or not at all, and none holds up another.
        """
        ready = [item for item in self._in_order() if item.state == READY and only in (None, item.id)]
        saved = 0
        for number, item in enumerate(ready):
            if stopping():
                break
            progress(number, len(ready), item.name)
            try:
                saved += self._import(conn, item, item.details if only else item.together)
            except Exception:
                logger.exception("Importing %s failed", item.name)
                item.state = UNREADABLE
                item.details = {"message": "Something went wrong while saving this file. The log has the details."}
        # The others are compared with what was just saved. A failure keeps its message.
        failed = [(i, i.state, i.details) for i in ready if i.state == UNREADABLE]
        self.preview(conn, set().union(*(item.kinds for item in ready)))
        for item, state, details in failed:
            item.state, item.details = state, details
        return saved

    def _import(self, conn: sqlite3.Connection, item: Item, expected: dict[str, Any]) -> bool:
        place = self._place(conn, item)
        copy = None
        conn.execute("BEGIN IMMEDIATE")
        try:
            state, details = self._save(conn, item, place)
            if state != READY or not _keeps_promise(details, expected):
                # The ledger changed since the preview, or the preview counted on files that
                # aren't imported now. The user has to look again.
                conn.execute("ROLLBACK")
                item.alone = item.alone or expected is item.details
                item.state, item.details, item.changed = state, details, True
                return False
            if place is None:
                # The folder depends on the account, which may only exist since a moment ago.
                [wanted] = conn.execute(
                    "SELECT relative_path FROM source_files WHERE file_hash = ?", (item.id,)
                ).fetchone()
                path = self._paths.raw / wanted
                if not (path.is_file() and hash_file(path) == item.id):
                    path = copy = self._copy_to_raw(item, path)
                conn.execute(
                    "UPDATE source_files SET relative_path = ? WHERE file_hash = ?",
                    (path.relative_to(self._paths.raw).as_posix(), item.id),
                )
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            if copy is not None:
                copy.unlink(missing_ok=True)
            raise
        item.state, item.details, item.changed = IMPORTED, details, False
        if item.waiting:
            shutil.rmtree(self._paths.inbox / item.id, ignore_errors=True)
        return True

    @staticmethod
    def _copy_to_raw(item: Item, wanted: Path) -> Path:
        wanted.parent.mkdir(parents=True, exist_ok=True)
        path = free_path(wanted.parent, wanted.name)
        partial = path.with_name(path.name + ".partial")
        shutil.copyfile(item.path, partial)
        os.replace(partial, path)
        return path


def scan_folders(conn: sqlite3.Connection, paths: Paths, inbox: Inbox) -> dict[str, int]:
    """Look for files copied in by hand.

    Those in the drop folder are listed like uploaded ones. Those already sorted into the raw
    folder say by their place which account they belong to, so they are imported. If nobody said
    whose that folder is, they are listed too.
    """
    found = {"waiting": 0, "imported": 0, "failed": 0, "removed": 0}
    if paths.statements.is_dir():
        for path in sorted(paths.statements.iterdir()):
            if not path.is_file() or path.suffix.lower() not in (".pdf", ".csv"):
                continue
            file_hash = hash_file(path)
            if store.was_removed(conn, file_hash):
                found["removed"] += 1  # the user took it out of the ledger
            elif store.get_source_file(conn, file_hash) is None:
                inbox.add_copy(path)
                found["waiting"] += 1
    for path, institution, account, _ in discover_source_files(paths):
        file = store.get_source_file(conn, hash_file(path))
        if file is None and account_of_file(conn, hash_file(path), institution, account) is None:
            if all(item.id != hash_file(path) or item.state == IMPORTED for item in inbox.items()):
                inbox.add_saved(hash_file(path), path)
            found["waiting"] += 1
        elif file is None or file["parse_status"] == "pending":
            found["imported" if parse_file(conn, paths, path, institution, account) else "failed"] += 1
    return found
