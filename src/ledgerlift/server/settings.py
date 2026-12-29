"""App settings kept in settings.json, which can also be edited by hand."""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_ADDRESS = re.compile(rf"({_LABEL}(?:\.{_LABEL})*)(?::([0-9]{{1,5}}))?")


class SettingsError(Exception):
    """settings.json can't be used as it is."""


def normalize_address(value: str) -> str:
    """Return a hostname, with its port unless that is a default one. Raises ValueError."""
    match = _ADDRESS.fullmatch(value.strip().lower())
    if match is None or len(match[1]) > 253 or (match[2] and not 0 < int(match[2]) < 65536):
        raise ValueError(
            f"{value!r} is not a hostname. Use a name such as my-mac.example.ts.net, or "
            "my-mac.example.ts.net:8443 for another port, without https:// or wildcards."
        )
    name, port = match[1], int(match[2] or 0)
    # Browsers leave default ports out of the headers these are compared with.
    return name if port in (0, 80, 443) else f"{name}:{port}"


class Settings:
    """Reads the file on every use, so a change applies at once however it was made."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def _load(self) -> dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            raise SettingsError(f"settings.json can't be read. Fix or delete it: {exc}") from exc
        if not isinstance(data, dict) or not isinstance(data.get("allowed_addresses", []), list):
            raise SettingsError('settings.json should look like {"allowed_addresses": ["name"]}')
        return data

    def allowed_addresses(self) -> list[str]:
        addresses = []
        for entry in self._load().get("allowed_addresses", []):
            try:
                addresses.append(normalize_address(str(entry)))
            except ValueError as exc:
                logger.warning("Ignoring an allowed address in settings.json: %s", exc)
        return addresses

    def set_allowed_addresses(self, addresses: list[str]) -> list[str]:
        """Replace the list, keeping any other settings. Raises ValueError for a bad entry."""
        normalized = list(dict.fromkeys(normalize_address(address) for address in addresses))
        data = {**self._load(), "allowed_addresses": normalized}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        partial = self.path.with_name(self.path.name + ".partial")
        partial.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        os.replace(partial, self.path)
        return normalized
