"""The local web server."""

from __future__ import annotations

import os
import socket

from ledgerlift.paths import Paths
from ledgerlift.store import init_db
from ledgerlift.writer_lock import writer_lock

HOST = "127.0.0.1"  # the only address served; there is no setting for it
DEFAULT_PORT = 8437


def _listen(port: int) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if os.name == "posix":  # elsewhere this option lets two programs share a port
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((HOST, port))
        sock.listen()  # so that connections wait, not fail, while the server starts
    except OSError:
        sock.close()
        raise
    return sock


def serve(paths: Paths, port: int = DEFAULT_PORT) -> None:
    """Serve one ledger until interrupted. No other process can write to it meanwhile."""
    import uvicorn  # noqa: PLC0415

    from ledgerlift.server.app import create_app  # noqa: PLC0415

    with writer_lock(paths.db):
        init_db(paths=paths)
        with _listen(port) as sock:
            port = sock.getsockname()[1]
            config = uvicorn.Config(
                create_app(paths, port),
                http="h11",
                ws="none",
                # A proxy in front may add forwarding headers, but they prove nothing.
                proxy_headers=False,
                server_header=False,
                log_level="warning",
                access_log=False,  # request URLs contain search terms and merchant names
            )
            print(f"LedgerLift is running on http://{HOST}:{port}", flush=True)
            uvicorn.Server(config).run(sockets=[sock])
