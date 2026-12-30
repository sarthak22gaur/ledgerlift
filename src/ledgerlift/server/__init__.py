"""The local web server."""

from __future__ import annotations

import errno
import http.client
import json
import os
import socket
import time
import webbrowser
from contextlib import closing
from pathlib import Path
from threading import Thread

from ledgerlift.paths import Paths
from ledgerlift.store import init_db
from ledgerlift.writer_lock import LedgerInUseError, writer_lock

HOST = "127.0.0.1"  # the only address served; there is no setting for it
DEFAULT_PORT = 8437
_PORTS_TO_TRY = 50


def _listen(port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if os.name == "posix":  # elsewhere this option lets two programs share a port
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((HOST, port))
        sock.listen()  # so that connections wait, not fail, while the server starts
    except OSError as exc:
        sock.close()
        if exc.errno == errno.EADDRINUSE:
            raise OSError(f"Port {port} is already in use. Choose another one with --port.") from exc
        raise
    return sock


def _listen_on_free_port() -> socket.socket:
    for port in range(DEFAULT_PORT, DEFAULT_PORT + _PORTS_TO_TRY):
        try:
            return _listen(port)
        except OSError:
            continue
    raise OSError(f"Ports {DEFAULT_PORT} to {port} are all in use. Choose another one with --port.")


def _record(paths: Paths) -> Path:
    """The file that says which port the running app uses, next to its settings."""
    return paths.settings.with_name("running.json")


def running_port(paths: Paths) -> int | None:
    """The port of the app that has this ledger open, or None if none answers."""
    try:
        record = json.loads(_record(paths).read_text(encoding="utf-8"))
        if record["db"] != str(paths.db):
            return None
        with closing(http.client.HTTPConnection(HOST, record["port"], timeout=5)) as connection:
            connection.request("GET", "/api/status")
            return record["port"] if "refreshing" in json.loads(connection.getresponse().read()) else None
    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
        return None


def _wait_for_running_app(paths: Paths, seconds: float = 3) -> int | None:
    """Look for a running app, which may only just be starting."""
    deadline = time.monotonic() + seconds
    while (port := running_port(paths)) is None and time.monotonic() < deadline:
        time.sleep(0.2)
    return port


def _open_browser(url: str) -> None:
    # On a thread, because a text-mode browser only returns once it is closed.
    Thread(target=webbrowser.open, args=(url,), daemon=True).start()


def launch(paths: Paths, port: int | None = None, browser: bool = True) -> None:
    """Open the app, starting it first unless it is already running with this ledger."""
    try:
        serve(paths, port, browser)
    except LedgerInUseError:
        running = _wait_for_running_app(paths)
        if running is None:
            raise
        url = f"http://{HOST}:{running}"
        print(f"LedgerLift is already running on {url}", flush=True)
        if browser:
            webbrowser.open(url)


def serve(paths: Paths, port: int | None = None, browser: bool = False) -> None:
    """Serve one ledger until interrupted. No other process can write to it meanwhile.

    Without a port, the first free one from DEFAULT_PORT on is used.
    """
    import uvicorn  # noqa: PLC0415

    from ledgerlift.server.app import create_app  # noqa: PLC0415

    with writer_lock(paths.db):
        init_db(paths=paths)
        with _listen_on_free_port() if port is None else _listen(port) as sock:
            port = sock.getsockname()[1]
            app = create_app(paths, port)
            config = uvicorn.Config(
                app,
                http="h11",
                ws="none",
                # A proxy in front may add forwarding headers, but they prove nothing.
                proxy_headers=False,
                server_header=False,
                log_level="warning",
                access_log=False,  # request URLs contain search terms and merchant names
            )
            server = uvicorn.Server(config)
            app.state.stop = lambda: setattr(server, "should_exit", True)
            url = f"http://{HOST}:{port}"
            record = _record(paths)
            record.parent.mkdir(parents=True, exist_ok=True)
            record.write_text(json.dumps({"port": port, "db": str(paths.db)}), encoding="utf-8")
            try:
                print(f"LedgerLift is running on {url}\nPress Ctrl+C to stop it.", flush=True)
                if browser:
                    _open_browser(url)
                server.run(sockets=[sock])
            finally:
                record.unlink(missing_ok=True)
