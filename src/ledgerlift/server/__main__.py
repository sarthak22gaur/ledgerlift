"""Run the server on its own: python -m ledgerlift.server"""

from __future__ import annotations

import click
import yaml

from ledgerlift.backup import recover
from ledgerlift.cli import setup_logging  # importing it also loads a checkout's .env
from ledgerlift.migrations import SchemaError
from ledgerlift.paths import resolve_paths
from ledgerlift.server import DEFAULT_PORT, serve
from ledgerlift.writer_lock import LedgerInUseError


@click.command()
@click.option("--port", type=click.IntRange(0, 65535), default=DEFAULT_PORT, show_default=True)
def main(port: int) -> None:
    """Serve the ledger's API on this computer only. Port 0 picks a free one."""
    paths = resolve_paths()
    try:
        recover(paths)  # before setup_logging creates folders
        setup_logging(paths, quiet=True)
        serve(paths, port)
    except (LedgerInUseError, SchemaError, yaml.YAMLError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc


if __name__ == "__main__":
    main()
