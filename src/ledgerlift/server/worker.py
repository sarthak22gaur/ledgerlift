"""Do the slow work in the background, one thing at a time."""

from __future__ import annotations

import logging
import sqlite3
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future
from contextlib import closing
from threading import Condition, Thread
from typing import Any

from ledgerlift import pipeline
from ledgerlift.paths import Paths
from ledgerlift.store import get_connection, refresh_pending

logger = logging.getLogger(__name__)

Job = Callable[[sqlite3.Connection], Any]


class _Interrupted(Exception):
    """A refresh stopped early, for a job or because the app is closing. It starts over later."""


class Worker:
    """Run jobs in order on one thread, and keep categories and transfer pairs up to date.

    A refresh follows whenever something needs one. Changes made while it runs are picked up
    together by one more run after it. Jobs don't wait for it: they interrupt it.
    """

    def __init__(self, paths: Paths) -> None:
        self._paths = paths
        self._changed = Condition()
        self._jobs: deque[tuple[str | None, Job, Future]] = deque()
        self._refresh_requested = False
        self._refreshing = False
        self._stopping = False
        self._finished = 0
        self._error: str | None = None
        self._job: dict[str, Any] | None = None
        self._jobs_finished = 0
        self._thread = Thread(target=self._work, name="worker", daemon=True)

    def start(self) -> None:
        with closing(get_connection(self._paths.db)) as conn:
            if refresh_pending(conn):
                self.request_refresh()
        self._thread.start()

    def stop(self) -> None:
        with self._changed:
            self._stopping = True
            self._changed.notify()
        self._thread.join()
        for _, _, future in self._jobs:
            future.cancel()

    def stopping(self) -> bool:
        return self._stopping

    def request_refresh(self) -> None:
        with self._changed:
            self._refresh_requested = True
            self._changed.notify()

    def submit(self, kind: str | None, job: Job) -> Future:
        """Queue a job. The result or exception is in the returned future.

        Without a kind it only looks something up, so pages aren't told that anything changed.
        """
        future: Future = Future()
        with self._changed:
            if self._stopping:
                raise RuntimeError("The app is closing")
            self._jobs.append((kind, job, future))
            self._changed.notify()
        return future

    def queued(self, kind: str) -> bool:
        """Whether another job of this kind waits."""
        with self._changed:
            return any(waiting == kind for waiting, _, _ in self._jobs)

    def progress(self, done: int, total: int, name: str) -> None:
        """Called by the running job before each file."""
        if self._job is not None:
            self._job = {**self._job, "done": done, "total": total, "name": name}

    def status(self) -> dict[str, Any]:
        """The finished runs are counted, so a page notices one it never saw running."""
        with self._changed:
            queued = next((kind for kind, _, _ in self._jobs if kind), None)
            return {
                "refreshing": self._refreshing or self._refresh_requested,
                "refreshes": self._finished,
                "error": self._error,
                "job": self._job or (_job(queued) if queued else None),
                "jobs": self._jobs_finished,
            }

    def _work(self) -> None:
        while True:
            with self._changed:
                self._changed.wait_for(lambda: self._stopping or self._jobs or self._refresh_requested)
                if self._stopping:
                    return
                if self._jobs:
                    kind, job, future = self._jobs.popleft()
                    self._job = _job(kind) if kind else None
                else:
                    job = None
                    self._refreshing, self._refresh_requested = True, False
            if job is None:
                self._refresh()
            else:
                self._run(kind, job, future)

    def _run(self, kind: str | None, job: Job, future: Future) -> None:
        result, error = None, None
        try:
            with closing(get_connection(self._paths.db)) as conn:
                try:
                    result = job(conn)
                finally:
                    if refresh_pending(conn):
                        self.request_refresh()
        except Exception as exc:
            error = exc
        with self._changed:
            self._job = None
            self._jobs_finished += kind is not None
        if error is None:
            future.set_result(result)
        else:
            logger.debug("The %s job failed", kind, exc_info=error)
            future.set_exception(error)

    def _refresh(self) -> None:
        error = None
        try:
            with closing(get_connection(self._paths.db)) as conn:
                pipeline.refresh(conn, self._paths, before_file=self._give_way)
        except _Interrupted:
            with self._changed:
                self._refreshing, self._refresh_requested = False, True
            return
        except Exception:
            logger.exception("Updating categories failed")
            error = (
                "Categories couldn't be updated. LedgerLift tries again after your next change, "
                "or when you restart it. The log has the details."
            )
        with self._changed:
            self._error = error
            self._finished += 1
            self._refreshing = False

    def _give_way(self) -> None:
        if self._stopping or self._jobs:
            raise _Interrupted


def _job(kind: str) -> dict[str, Any]:
    return {"kind": kind, "done": 0, "total": 0, "name": None}
