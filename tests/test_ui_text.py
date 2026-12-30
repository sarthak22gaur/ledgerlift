"""The app has to be usable without its commands, so its pages must not mention any."""

from __future__ import annotations

import re

import pytest

from ledgerlift.cli import cli
from ledgerlift.server.ui import UI_DIR, is_built

# The one thing a page can't do itself is start the app again.
ALLOWED = "Open Terminal and run"

_COMMAND = re.compile(
    rf"\bledgerlift\s+(?:-\w+\s+)*(?:{'|'.join(map(re.escape, sorted(cli.commands)))}|--?\w)(?![\w-])"
    r"|python3?\s+-m\s+ledgerlift|\bterminal\b",
    re.IGNORECASE,
)


def commands_in(text: str) -> list[str]:
    """The commands a page's code mentions, with what is around them."""
    text = text.replace(ALLOWED, "")
    # "LedgerLift app" and the like are sentences. Commands are written in lower case.
    return [
        text[max(0, m.start() - 60) : m.end() + 60]
        for m in _COMMAND.finditer(text)
        if not m[0].startswith("LedgerLift")
    ]


@pytest.mark.parametrize("text", [
    "Run `ledgerlift enrich --force`", "ledgerlift rules export-yaml", "python -m ledgerlift run", "Open Terminal and type",
])
def test_commands_are_recognized(text: str) -> None:
    assert commands_in(text)


@pytest.mark.skipif(not is_built(), reason="the web interface isn't built")
def test_the_built_pages_mention_no_command() -> None:
    files = [path for path in UI_DIR.rglob("*") if path.suffix in (".html", ".js", ".txt")]
    texts = [path.read_text(encoding="utf-8") for path in files]
    assert any(ALLOWED in text for text in texts)
    assert [found for text in texts for found in commands_in(text)] == []
