"""Serve the built web interface that ships inside the package."""

from __future__ import annotations

import mimetypes
from pathlib import Path

from starlette.datastructures import URL
from starlette.responses import PlainTextResponse, RedirectResponse, Response
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Scope

UI_DIR = Path(__file__).resolve().parents[1] / "ui"

NOT_BUILT = (
    "This copy of LedgerLift has no built web interface. From the root of your checkout, run:\n\n"
    "    python scripts/build_release.py --ui-only\n\n"
    "It needs Node.js and npm."
)

# Windows takes these from its registry, where another program may have changed them.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("font/woff2", ".woff2")


class _Pages(StaticFiles):
    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        if isinstance(response, RedirectResponse):
            # Only a slash was missing. A proxy in front may use another scheme than we see, so
            # leave out the address, and the folder too: a path can start with two slashes.
            url = URL(response.headers["location"])
            folder = url.path.rsplit("/", 2)[1]
            response.headers["location"] = f"{folder}/" + (f"?{url.query}" if url.query else "")
        # Files under _next/static are named after their content. The rest must not be kept:
        # wheels give every file the same date, so an update can look unchanged to a browser.
        named_by_content = scope["path"].startswith("/_next/static/")
        response.headers["Cache-Control"] = (
            "public, max-age=31536000, immutable" if named_by_content else "no-store"
        )
        return response


def is_built() -> bool:
    return (UI_DIR / "index.html").is_file()


def pages() -> ASGIApp:
    if is_built():
        return _Pages(directory=UI_DIR, html=True)
    return PlainTextResponse(NOT_BUILT, status_code=503)
