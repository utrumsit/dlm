"""
Track which highlight IDs have already been exported.

Uses a JSON file at DLM_DATA_DIR/notes_sync.json keyed by book ID.
A list of UUID strings is the older Joplin-only shape. A dict of
destination name to UUID list tracks Joplin and Obsidian separately.
"""

import json
from pathlib import Path
from typing import Set, List

from .settings import DLM_DATA_DIR

SYNC_STATE_PATH = DLM_DATA_DIR / "notes_sync.json"


def _read() -> dict:
    if not SYNC_STATE_PATH.exists():
        return {}
    try:
        with open(SYNC_STATE_PATH) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError):
        return {}


def _write(data: dict):
    SYNC_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(SYNC_STATE_PATH, "w") as f:
        json.dump(data, f, indent=2)


def load_synced_ids(book_id: str, destination: str = "joplin") -> Set[str]:
    """Load highlight UUIDs already exported for a book and destination.

    A legacy list belongs to Joplin. Other destinations see none of those
    ids, so switching to Obsidian still exports highlights Joplin already has.
    """
    entry = _read().get(book_id, [])
    if isinstance(entry, list):
        return set(entry) if destination == "joplin" else set()
    if isinstance(entry, dict):
        values = entry.get(destination, [])
        return set(values) if isinstance(values, list) else set()
    return set()


def add_synced_ids(book_id: str, new_ids: List[str], destination: str = "joplin"):
    """Record highlight UUIDs as exported for one destination."""
    data = _read()
    entry = data.get(book_id, [])
    fresh = set(new_ids)
    if isinstance(entry, list):
        if destination == "joplin":
            data[book_id] = sorted(set(entry) | fresh)
        else:
            data[book_id] = {
                "joplin": sorted(set(entry)),
                destination: sorted(fresh),
            }
    elif isinstance(entry, dict):
        current = entry.get(destination, [])
        have = set(current) if isinstance(current, list) else set()
        entry[destination] = sorted(have | fresh)
        data[book_id] = entry
    else:
        data[book_id] = {destination: sorted(fresh)}
    _write(data)
