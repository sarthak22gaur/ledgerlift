"""Apply rule changes in the background, one run at a time."""

from __future__ import annotations

import logging
from contextlib import closing
from threading import Event, Thread
from typing import Any

from ledgerlift import pipeline
from ledgerlift.paths import Paths
from ledgerlift.store import get_connection, refresh_pending

logger = logging.getLogger(__name__)


class _Stopped(Exception):
    """The app is closing. What is left to do is found again when it next starts."""


class Refresher:
    """Bring categories and transfer pairs up to date on a thread of its own.

    Changes made during a run are picked up together by one more run after it.
    """

    def __init__(self, paths: Paths) -> None:
        self._paths = paths
        self._requested = Event()
        self._stopping = False
        self._running = False
        self._finished = 0
        self._error: str | None = None
        self._thread = Thread(target=self._work, name="refresh", daemon=True)

    def start(self) -> None:
        with closing(get_connection(self._paths.db)) as conn:
            if refresh_pending(conn):
                self.request()
        self._thread.start()

    def stop(self) -> None:
        self._stopping = True
        self._requested.set()
        self._thread.join()

    def request(self) -> None:
        self._requested.set()

    def status(self) -> dict[str, Any]:
        """`refreshes` counts the finished runs, so a page notices one it never saw running."""
        return {
            "refreshing": self._running or self._requested.is_set(),
            "refreshes": self._finished,
            "error": self._error,
        }

    def _work(self) -> None:
        while True:
            self._requested.wait()
            if self._stopping:
                return
            self._running = True  # before clear(), so that status() never misses a run
            self._requested.clear()
            try:
                with closing(get_connection(self._paths.db)) as conn:
                    pipeline.refresh(conn, self._paths, before_file=self._stop_if_closing)
                self._error = None
            except _Stopped:
                return
            except Exception:
                logger.exception("Updating categories failed")
                self._error = (
                    "Categories couldn't be updated. LedgerLift tries again after your next rule "
                    "change, or when you restart it. The log has the details."
                )
            self._finished += 1
            self._running = False

    def _stop_if_closing(self) -> None:
        if self._stopping:
            raise _Stopped
