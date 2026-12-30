"""Read what a page sends."""

from __future__ import annotations

import tempfile
from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel, ValidationError
from starlette.requests import Request

from ledgerlift.services import NotPossible


class BadRequest(Exception):
    """The request can't be understood. The message is shown to the user."""


def _describe(error: ValidationError) -> str:
    return "; ".join(
        ": ".join(filter(None, (".".join(map(str, e["loc"])), e["msg"].removeprefix("Value error, "))))
        for e in error.errors()
    )


def parse[M: BaseModel](model: type[M], body: bytes) -> M:
    try:
        return model.model_validate_json(body)
    except ValidationError as exc:
        raise BadRequest(_describe(exc)) from exc


async def receive_file(
    request: Request,
    folder: Path,
    max_size: int | None = None,
    check_start: Callable[[bytes], None] = lambda start: None,
) -> Path:
    """Store the request's body as a new file in a folder, or refuse it. The caller moves or deletes it."""
    too_large = NotPossible(f"This file is larger than {(max_size or 0) // 2**20} MB.")
    announced = request.headers.get("content-length", "")
    if max_size and announced.isdigit() and int(announced) > max_size:
        raise too_large
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=folder, prefix=".incoming-", delete=False) as fh:
        partial = Path(fh.name)
        try:
            size, start = 0, b""
            async for chunk in request.stream():
                size += len(chunk)
                if max_size and size > max_size:
                    raise too_large
                if len(start) < 4096:
                    start += chunk[:4096]
                fh.write(chunk)
            if not size:
                raise NotPossible("This file is empty.")
            check_start(start)
        except BaseException:
            fh.close()
            partial.unlink(missing_ok=True)
            raise
    return partial
