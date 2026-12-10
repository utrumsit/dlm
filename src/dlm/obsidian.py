"""Write reading highlights into an Obsidian vault as Markdown.

One file per book, under notes.subdir (default Highlights). A later export
appends highlights the book has not already sent to Obsidian. Existing
text in the file is left in place.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

_BAD_FILENAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


class NotesError(Exception):
    """The vault setting cannot be used."""


@dataclass
class ExportResult:
    written: int
    path: Optional[Path]
    message: str


def destinations() -> list:
    """Configured note destinations, in export order."""
    from .settings import NOTES_DESTINATION

    dest = str(NOTES_DESTINATION or "joplin").strip().lower()
    if dest == "both":
        return ["obsidian", "joplin"]
    if dest in ("obsidian", "joplin"):
        return [dest]
    raise NotesError(
        f"Unknown notes.destination {dest!r}. Use joplin, obsidian, or both."
    )


def require_vault(vault) -> Path:
    """Return the vault path when it contains an .obsidian directory."""
    root = Path(vault).expanduser()
    if not str(vault or "").strip():
        raise NotesError(
            "notes.vault is not set. Point it at the directory that contains .obsidian."
        )
    root = root.resolve()
    if not root.is_dir() or not (root / ".obsidian").is_dir():
        raise NotesError(f"Not an Obsidian vault: {root}")
    return root


def notes_dir(vault: Path, subdir: str) -> Path:
    """Resolve subdir inside the vault. Refuse a path that leaves the vault."""
    vault = Path(vault).resolve()
    raw = (subdir or "Highlights").strip() or "Highlights"
    if Path(raw).is_absolute():
        raise NotesError("notes.subdir must stay inside the vault.")
    folder = (vault / raw).resolve()
    if folder != vault and vault not in folder.parents:
        raise NotesError("notes.subdir escapes the vault.")
    return folder


def note_filename(title: str, author: str) -> str:
    """File name matching the vault's existing `Title - Author.md` notes."""
    def clean(part: str) -> str:
        part = _BAD_FILENAME.sub(" ", part or "")
        part = re.sub(r"\s+", " ", part).strip(" .")
        return part

    title_part = clean(title) or "Untitled"
    author_part = clean(author)
    name = f"{title_part} - {author_part}" if author_part else title_part
    if len(name) > 120:
        name = name[:120].rstrip(" .")
    return name + ".md"


def _parse_frontmatter(text: str) -> dict:
    if not text.startswith("---\n"):
        return {}
    end = text.find("\n---\n", 4)
    if end < 0:
        return {}
    data = {}
    for line in text[4:end].splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            try:
                value = json.loads(value) if value[0] == '"' else value[1:-1]
            except json.JSONDecodeError:
                value = value[1:-1]
        data[key.strip()] = value
    return data


def _frontmatter_of(path: Path) -> dict:
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            return _parse_frontmatter(handle.read(4096))
    except OSError:
        return {}


def _find_by_id(folder: Path, book_id: str) -> Optional[Path]:
    if not book_id or not folder.is_dir():
        return None
    for path in sorted(folder.glob("*.md")):
        if _frontmatter_of(path).get("dlm_id") == book_id:
            return path
    return None


def _target_path(folder: Path, entry: dict) -> Path:
    book_id = str(entry.get("id") or "")
    found = _find_by_id(folder, book_id)
    if found is not None:
        return found
    candidate = folder / note_filename(entry.get("title") or "", entry.get("author") or "")
    if not candidate.exists():
        return candidate
    marker = _frontmatter_of(candidate)
    if book_id and marker.get("dlm_id") == book_id:
        return candidate
    stem = candidate.stem
    for number in range(2, 100):
        alt = folder / f"{stem} ({number}).md"
        if not alt.exists():
            return alt
    raise NotesError(f"No free note name next to {candidate.name}")


def _yaml(value) -> str:
    return json.dumps("" if value is None else str(value), ensure_ascii=False)


def _quote(text: str) -> str:
    lines = (text or "").strip().splitlines() or [""]
    return "\n".join(f"> {line}" if line else ">" for line in lines)


def render_highlights(highlights) -> str:
    blocks = []
    for highlight in highlights:
        parts = []
        if highlight.text:
            parts.append(_quote(highlight.text))
        if highlight.note:
            parts.append(f"**Note:** {highlight.note}")
        if highlight.page is not None:
            parts.append(f"(page {highlight.page})")
        if parts:
            blocks.append("\n\n".join(parts))
    return "\n\n".join(blocks)


def _document(entry: dict, highlights) -> str:
    title = entry.get("title") or "Notes"
    author = entry.get("author") or ""
    ddc = entry.get("ddc") or ""
    lines = [
        "---",
        f"dlm_id: {_yaml(entry.get('id') or '')}",
        f"title: {_yaml(title)}",
        f"author: {_yaml(author)}",
        f"ddc: {_yaml(ddc)}",
        f"source: {_yaml(entry.get('file_path') or '')}",
        "---",
        "",
        f"# {title}",
        "",
    ]
    if author:
        lines.append(f"**Author:** {author}")
    if ddc:
        lines.append(f"**DDC:** {ddc}")
    subjects = entry.get("subjects") or []
    if subjects:
        lines.append("**Subjects:** " + ", ".join(subjects))
    lines.append("")
    body = render_highlights(highlights).rstrip()
    if body:
        lines.append(body)
    lines.append("")
    return "\n".join(lines)


def _atomic_write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)


def _configured_folder(vault, subdir) -> Path:
    from .settings import NOTES_SUBDIR, NOTES_VAULT

    root = require_vault(NOTES_VAULT if vault is None else vault)
    folder = notes_dir(root, NOTES_SUBDIR if subdir is None else subdir)
    return folder


def export_highlights(entry: dict, highlights, vault=None, subdir=None) -> ExportResult:
    """Append highlights this book has not already sent to Obsidian."""
    from .sync_state import add_synced_ids, load_synced_ids

    book_id = str(entry.get("id") or entry.get("file_path") or "")
    already = load_synced_ids(book_id, "obsidian") if book_id else set()
    fresh = [item for item in highlights if item.uuid and item.uuid not in already]
    if not highlights:
        return ExportResult(0, None, "No highlights found.")
    if not fresh:
        return ExportResult(0, None, "No new highlights to sync.")

    folder = _configured_folder(vault, subdir)
    path = _target_path(folder, entry)
    addition = render_highlights(fresh).rstrip() + "\n"
    if path.exists():
        existing = path.read_text(encoding="utf-8")
        if not existing.endswith("\n"):
            existing += "\n"
        _atomic_write(path, existing + "\n" + addition)
    else:
        _atomic_write(path, _document(entry, fresh))
    if book_id:
        add_synced_ids(book_id, [item.uuid for item in fresh], "obsidian")
    noun = "highlight" if len(fresh) == 1 else "highlights"
    return ExportResult(len(fresh), path, f"Wrote {len(fresh)} {noun} to {path}")


def export_legacy_markdown(entry: dict, notes: str, vault=None, subdir=None) -> ExportResult:
    """Write a one-shot note from a reader that has no highlight ids.

    A second run leaves an existing note alone. Those readers hand back the
    whole set each time, so appending would repeat it.
    """
    folder = _configured_folder(vault, subdir)
    path = _target_path(folder, entry)
    if path.exists():
        return ExportResult(0, path, f"Obsidian note already exists: {path}")
    text = _document(entry, []) + (notes or "").strip() + "\n"
    _atomic_write(path, text)
    return ExportResult(1, path, f"Wrote notes to {path}")
