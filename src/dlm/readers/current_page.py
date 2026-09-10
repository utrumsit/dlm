"""
Current-page text extraction for the reading assistant.

When a user asks the LLM a question via `dlm ask` while in reading mode,
and they haven't copied anything to the clipboard, we want to send the
current page as context. We don't have live IPC into the reader, so we
use the last-saved page number from `reading_progress.json` and extract
the text from the file with the right tool:

  PDF  -> pdftotext -layout -f N -l N file.pdf -
  EPUB -> ebooklib (lazy import, falls back gracefully if not installed)

Both paths return "" on failure rather than raising — the caller should
treat empty as "no page text available."
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from typing import Optional


def _pdf_page_text(path: Path, page: int) -> str:
    """Extract text from a single PDF page using pdftotext (poppler)."""
    pdftotext = shutil.which("pdftotext")
    if pdftotext is None:
        return ""
    try:
        result = subprocess.run(
            [pdftotext, "-layout", "-f", str(page), "-l", str(page), str(path), "-"],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except (subprocess.TimeoutExpired, OSError):
        pass
    return ""


def _epub_page_text(path: Path, page: int) -> str:
    """
    Extract text from one EPUB "page" using ebooklib.

    EPUBs don't have a real page number — `page` here is treated as a
    1-indexed chapter index, which is a reasonable proxy for "where the
    user is in the book." For a more precise mapping we'd need to parse
    the epubcfi; deferred.
    """
    try:
        import ebooklib
        from ebooklib import epub
        from bs4 import BeautifulSoup
    except ImportError:
        # ebooklib / bs4 not installed — silent fallback. We don't print
        # here because this fires every time the user opens an EPUB.
        return ""

    try:
        book = epub.read_epub(str(path), options={"ignore_ncx": True})
        items = list(book.get_items_of_type(ebooklib.ITEM_DOCUMENT))
        if not items:
            return ""

        # 1-indexed chapter index → document.
        idx = max(0, min(page - 1, len(items) - 1))
        item = items[idx]
        soup = BeautifulSoup(item.get_content(), "html.parser")
        return soup.get_text(separator="\n", strip=True)
    except Exception:
        return ""


def get_page_text(file_path: Path | str, page: Optional[int], file_type: str = "") -> str:
    """
    Extract the text of `page` from `file_path`.

    Args:
        file_path: Absolute path to the book file.
        page: 1-indexed page number (or chapter number for EPUB). None/0 → "".
        file_type: "pdf", "epub", or "" (auto-detected from suffix).

    Returns:
        The page text, or "" if extraction failed.
    """
    if not page or page < 1:
        return ""

    path = Path(file_path).expanduser()
    if not path.exists():
        return ""

    ft = (file_type or path.suffix.lstrip(".")).lower()

    if ft == "pdf":
        return _pdf_page_text(path, page)
    if ft in ("epub", "mobi", "azw3", "azw"):
        return _epub_page_text(path, page)

    # Unknown type — best effort
    return _pdf_page_text(path, page) or _epub_page_text(path, page)


__all__ = ["get_page_text"]