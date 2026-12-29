"""Refuse requests that a website made through the user's browser.

A site can point its own hostname at this computer, or submit a form to it. Browsers put the
name they used in Host and the page's own address in Origin, and a site can't fake either.
This is not a login: any other program can send whatever headers it likes.
"""

from __future__ import annotations

import html
import logging

from starlette.datastructures import Headers
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

from ledgerlift.server.settings import Settings, SettingsError

logger = logging.getLogger(__name__)

_PAGE = """<!doctype html>
<html lang="en">
<meta charset="utf-8">
<title>Address not allowed - LedgerLift</title>
<body style="font-family: system-ui, sans-serif; max-width: 40rem; margin: 4rem auto; padding: 0 1rem">
<h1>This address isn't allowed</h1>
<p>LedgerLift was opened as <strong>{host}</strong>, which is not on its list of allowed addresses.</p>
<p>If you set this address up yourself, add its name to <code>allowed_addresses</code> in
<code>settings.json</code>, in the LedgerLift folder on the computer that runs it. Then reload this page.</p>
<pre>{{"allowed_addresses": ["my-mac.example.ts.net"]}}</pre>
<p>Anyone who can reach an allowed address can read and change everything. There is no login.</p>
</body>
</html>
"""


def error_response(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message}}, status_code=status)


class AddressGuard:
    """Check Host on every request, and Origin on every request that could change something."""

    def __init__(self, app: ASGIApp, port: int, settings: Settings) -> None:
        self.app = app
        self.own = {f"127.0.0.1:{port}", f"localhost:{port}"}
        self.settings = settings

    def _allowed(self, address: str) -> bool:
        if address in self.own:
            return True
        try:
            return address in self.settings.allowed_addresses()
        except SettingsError as exc:
            logger.warning("Only local addresses are allowed: %s", exc)
            return False

    def _refusal(self, scope: Scope) -> Response | None:
        headers = Headers(scope=scope)
        hosts = headers.getlist("host")
        host = hosts[0].lower() if len(hosts) == 1 else ""
        if not self._allowed(host):
            if scope["path"].startswith("/api/"):
                return error_response(
                    403, "address_not_allowed",
                    "This address is not on LedgerLift's list of allowed addresses.",
                )
            return HTMLResponse(_PAGE.format(host=html.escape(host)), status_code=403)
        if scope["method"] not in ("GET", "HEAD"):
            origins = headers.getlist("origin")
            scheme, _, address = (origins[0].lower() if len(origins) == 1 else "").partition("://")
            if scheme not in ("http", "https") or not self._allowed(address):
                return error_response(
                    403, "origin_not_allowed", "Changes are only accepted from LedgerLift's own pages."
                )
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        refusal = self._refusal(scope) if scope["type"] == "http" else None
        await (refusal or self.app)(scope, receive, send)
