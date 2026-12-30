"""Answer requests from the user's own ledger, or from the sample one while that is open.

This is also where a whole ledger is backed up, restored or brought over.
"""

from __future__ import annotations

import asyncio
import errno
import re
import shutil
import sqlite3
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import Headers, MutableHeaders, QueryParams
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response
from starlette.routing import Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ledgerlift import backup, demo
from ledgerlift.backup import BackupError
from ledgerlift.migrations import SchemaError
from ledgerlift.paths import Paths
from ledgerlift.server.addresses import error_response
from ledgerlift.server.requests import parse, receive_file
from ledgerlift.server.worker import Worker
from ledgerlift.services import NotPossible
from ledgerlift.store import init_db

# Every answer says which ledger it is from, and a page sends that back with each change.
LEDGER_HEADER = "X-Ledger"

SAMPLE = "sample"
# What the sample ledger can't do. Everything here is about the user's own files.
_NOT_IN_SAMPLE = ("/imports", "/scan", "/reprocess", "/statements", "/rules/import")


class OpenLedger(Protocol):
    worker: Worker
    routes: ASGIApp

    def start(self) -> None: ...
    def stop(self) -> None: ...


class Source(BaseModel):
    model_config = ConfigDict(strict=True)

    path: str


class Prepared(BaseModel):
    model_config = ConfigDict(strict=True)

    id: str


def why_not_replaceable(paths: Paths) -> str | None:
    """Tell the user why their ledger can't be replaced here, or return None if it can."""
    if backup.replace_blocker(paths) is None:
        return None
    where = (
        f"Your ledger is in a folder you chose yourself with {paths.db_env_var}"
        if paths.db_env_var
        else "Your ledger is in the source folder that LedgerLift runs from"
    )
    return (
        f"{where}, so LedgerLift won't replace it. You can restore your backups in an installed copy "
        "of LedgerLift, which keeps its ledger in a folder of its own."
    )


async def _attempt(work: Any) -> Any:
    """Wait for work on a whole ledger. The reasons it can fail for are meant for the user."""
    try:
        return await work
    except (BackupError, SchemaError, sqlite3.Error, OSError) as exc:
        raise NotPossible(_plain_reason(exc)) from exc


def _plain_reason(exc: Exception) -> str:
    if getattr(exc, "errno", None) == errno.ENOSPC or getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_FULL:
        return "There isn't enough free space on this disk. Nothing was changed."
    if isinstance(exc, sqlite3.OperationalError):
        return "This ledger couldn't be opened. Close other programs that use it, then try again."
    if isinstance(exc, sqlite3.Error):
        return "This isn't a LedgerLift ledger, or it is damaged. Nothing was changed."
    if isinstance(exc, OSError):
        where = f" {exc.filename}" if exc.filename else " a file"
        if isinstance(exc, PermissionError):
            return f"LedgerLift isn't allowed to use{where}. Check who can open it, then try again."
        return f"LedgerLift couldn't read or write{where}. Nothing was changed."
    return str(exc)


class Ledgers:
    """The user's ledger, which stays open, and at times the sample ledger in front of it."""

    def __init__(self, paths: Paths, open_ledger: Callable[..., OpenLedger]) -> None:
        self._paths = paths
        self._open = open_ledger
        self._own = open_ledger(paths)
        self._own_name = self._identify()
        self._sample: OpenLedger | None = None
        self._changing = asyncio.Lock()  # held while another ledger is prepared or opened
        self._prepared: str | None = None
        self._active = 0  # requests being answered
        self._idle: asyncio.Event | None = None  # set for a pause, once none is left
        self._resumed: asyncio.Event | None = None
        self._downloads = paths.backups / ".download"

    def _identify(self) -> str:
        """A name that changes when another ledger takes this one's place."""
        return f"own-{self._paths.db.stat().st_ino}"

    @asynccontextmanager
    async def running(self) -> AsyncIterator[None]:
        await run_in_threadpool(self._clean_up)
        await run_in_threadpool(self._own.start)
        yield
        for ledger in (self._sample, self._own):
            if ledger is not None:
                await run_in_threadpool(ledger.stop)
        await run_in_threadpool(self._clean_up)

    def _clean_up(self) -> None:
        shutil.rmtree(self._downloads, ignore_errors=True)
        for upload in self._paths.backups.glob(".incoming-*"):  # from an app that was killed meanwhile
            upload.unlink(missing_ok=True)
        if backup.replace_blocker(self._paths) is None:
            backup.discard(self._paths)  # prepared, but never confirmed

    # --- Requests about the ledger that is open ---

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        while self._resumed is not None:
            await self._resumed.wait()
        self._active += 1
        try:
            await self._answer(scope, receive, send)
        finally:
            self._active -= 1
            if self._idle is not None and not self._active:
                self._idle.set()

    async def _answer(self, scope: Scope, receive: Receive, send: Send) -> None:
        ledger, name = (self._sample, SAMPLE) if self._sample else (self._own, self._own_name)

        async def send_named(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)[LEDGER_HEADER] = name
            await send(message)

        reads = scope["method"] in ("GET", "HEAD")
        # A link to a file can't send a header, so it has the name in its address.
        seen = QueryParams(scope["query_string"]).get("ledger") if reads else Headers(scope=scope).get(LEDGER_HEADER)
        if seen not in (None, name):
            nothing = "saved" if reads else "changed"
            refusal = error_response(
                409, "other_ledger", f"LedgerLift has another ledger open now. Nothing was {nothing}."
            )
            return await refusal(scope, receive, send_named)
        if not reads:
            path = scope["path"].removeprefix(scope.get("root_path", ""))
            if self._sample and path.startswith(_NOT_IN_SAMPLE):
                raise NotPossible("This is sample data. Exit it first to work with your own files.")
        await ledger.routes(scope, receive, send_named)

    # --- Sample data ---

    async def _open_sample(self, request: Request) -> Response:
        def prepare() -> OpenLedger:
            ledger = self._open(demo.create_sample(self._paths), sample=True)
            ledger.start()
            return ledger

        async with self._changing:
            if self._sample is None:
                self._sample = await run_in_threadpool(prepare)
        return JSONResponse({})

    async def _exit_sample(self, request: Request) -> Response:
        async with self._changing:
            if self._sample is not None:
                closing, self._sample = self._sample, None
                await run_in_threadpool(closing.stop)
        return JSONResponse({})

    # --- Backups ---

    def _needs_own(self) -> None:
        if self._sample is not None:
            raise NotPossible("This is sample data. Exit it first to work with your own ledger.")

    async def _create_backup(self, request: Request) -> Response:
        self._needs_own()
        name = f"{uuid.uuid4().hex}.zip"

        def work(conn: sqlite3.Connection) -> dict[str, int]:
            shutil.rmtree(self._downloads, ignore_errors=True)
            return backup.create_backup(self._paths, self._downloads / name)

        counts = await _attempt(asyncio.wrap_future(self._own.worker.submit("backup", work)))
        size = (self._downloads / name).stat().st_size
        return JSONResponse({"id": name.removesuffix(".zip"), "size": size, "counts": counts})

    def _download_backup(self, request: Request) -> Response:
        backup_id = request.query_params.get("id", "")
        path = self._downloads / f"{backup_id}.zip"
        if not re.fullmatch(r"[0-9a-f]{32}", backup_id) or not path.is_file():
            raise NotPossible("This backup is no longer there. Make a new one under Settings, Backup.")
        name = f"ledgerlift-backup-{date.today().isoformat()}.zip"
        return FileResponse(path, media_type="application/zip", filename=name)

    # --- Replacing the ledger ---

    def _check_replaceable(self) -> None:
        self._needs_own()
        if reason := why_not_replaceable(self._paths):
            raise NotPossible(reason)

    async def _prepare(self, kind: str, prepare: Callable[[], dict[str, int]]) -> Response:
        """Set another ledger ready beside the live one, and say what each of them holds."""
        self._prepared = None
        new = await _attempt(asyncio.wrap_future(self._own.worker.submit(kind, lambda conn: prepare())))
        self._prepared = uuid.uuid4().hex
        current = await run_in_threadpool(backup.current_counts, self._paths)
        return JSONResponse({"id": self._prepared, "current": current, "new": new})

    async def _restore(self, request: Request) -> Response:
        self._check_replaceable()
        archive = await receive_file(request, self._paths.backups)
        try:
            async with self._changing:
                return await self._prepare("restore", lambda: backup.prepare_restore(self._paths, archive))
        finally:
            archive.unlink(missing_ok=True)

    async def _adopt(self, request: Request) -> Response:
        self._check_replaceable()
        # Finder and terminals copy a path with quotes around it if it has spaces.
        source = Path(parse(Source, await request.body()).path.strip().strip("'\"")).expanduser()
        if not source.is_absolute():
            raise NotPossible(f"Enter the full path of the folder, such as {Path.home() / 'ledgerlift'}.")
        if source.is_file():
            source = source.parent
        async with self._changing:
            return await self._prepare("adopt", lambda: backup.prepare_adopt(self._paths, source))

    async def _replace(self, request: Request) -> Response:
        """Put the prepared ledger in place while no request or job uses the present one."""
        self._check_replaceable()
        body = parse(Prepared, await request.body())
        async with self._changing:
            if body.id != self._prepared:
                raise NotPossible("This was prepared a while ago and is gone. Please start again.")
            self._prepared = None
            self._idle, self._resumed = asyncio.Event(), asyncio.Event()
            try:
                if self._active:
                    await self._idle.wait()
                previous = await _attempt(run_in_threadpool(self._swap))
            finally:
                resumed, self._idle, self._resumed = self._resumed, None, None
                resumed.set()
        return JSONResponse({"previous": str(previous) if previous else None})

    def _swap(self) -> Path | None:
        self._own.stop()
        try:
            return backup.activate(self._paths)
        finally:
            init_db(paths=self._paths)
            self._own = self._open(self._paths)
            self._own_name = self._identify()
            self._own.start()

    async def _discard(self, request: Request) -> Response:
        async with self._changing:
            self._prepared = None
            if backup.replace_blocker(self._paths) is None:
                await run_in_threadpool(backup.discard, self._paths)
        return JSONResponse({})

    def endpoints(self) -> list[Route]:
        return [
            Route("/demo", self._open_sample, methods=["POST"]),
            Route("/demo", self._exit_sample, methods=["DELETE"]),
            Route("/backup", self._create_backup, methods=["POST"]),
            Route("/backup", self._download_backup, methods=["GET"]),
            Route("/restore", self._restore, methods=["POST"]),
            Route("/adopt", self._adopt, methods=["POST"]),
            Route("/replace", self._replace, methods=["POST"]),
            Route("/replace", self._discard, methods=["DELETE"]),
        ]
