"""PDF text extraction utilities."""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

import pdfplumber

logger = logging.getLogger(__name__)


def extract_text_pages(pdf_path: Path) -> list[str]:
    """Extract text from each page of a PDF, returning a list of page texts."""
    stat = pdf_path.stat()
    return list(_extract(pdf_path, stat.st_mtime_ns, stat.st_size))


@lru_cache(maxsize=1)  # a new file is read to recognize it, and then once more to parse it
def _extract(pdf_path: Path, mtime_ns: int, size: int) -> list[str]:
    pages: list[str] = []
    with pdfplumber.open(pdf_path) as pdf:
        for i, page in enumerate(pdf.pages):
            text = page.extract_text() or ""
            pages.append(text)
            if not text.strip():
                logger.warning("Page %d of %s yielded no text", i + 1, pdf_path.name)
    return pages


def extract_full_text(pdf_path: Path) -> str:
    """Extract all text from a PDF as a single string."""
    pages = extract_text_pages(pdf_path)
    return "\n\n--- PAGE BREAK ---\n\n".join(pages)
