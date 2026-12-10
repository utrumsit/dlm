#!/usr/bin/env python3
"""
Enhanced Digital Library Search Tool
Features: fuzzy matching, DDC search, reading progress tracking
"""

import json
import os
import platform
import subprocess
import sys
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path

from .data import load_catalog, load_progress, save_progress
from .settings import LIBRARY_ROOT
from .extractor import extract_apple_books_notes, extract_skim_notes
from .fzf import run_fzf_search
from .joplin import JoplinClient
from .opener import open_file as _open_file
from .llm import get_backend


# ── Context helpers ─────────────────────────────────────────────────────

def _read_context_from_clipboard():
    """Read selected text from the system clipboard.

    Returns:
        tuple: (context_text, source_name) or (None, error_message)
    """
    import pyperclip
    try:
        text = pyperclip.paste()
        if text and text.strip():
            return text.strip(), "clipboard"
        return None, "Clipboard is empty. Select text in your reader and copy it (Ctrl/Cmd+C), then try again."
    except Exception as e:
        return None, f"Clipboard read failed: {e}"


def _read_context_from_file(path):
    """Read context from a file.

    Returns:
        tuple: (context_text, source_name) or (None, error_message)
    """
    try:
        with open(path) as f:
            text = f.read().strip()
        if text:
            return text, str(path)
        return None, f"File is empty: {path}"
    except Exception as e:
        return None, f"Could not read file: {e}"


def _read_context_from_stdin():
    """Read context from stdin (piped input).

    Returns:
        tuple: (context_text, source_name) or (None, error_message)
    """
    import select
    # If stdin is closed (e.g. closed pipe from `dlm ask` invoked
    # from a non-tty context), select() reports no fd → return early.
    if not sys.stdin.isatty():
        r, _, _ = select.select([sys.stdin], [], [], 0.0)
        if not r:
            return None, "No input received on stdin."
    try:
        text = sys.stdin.read().strip()
        if text:
            return text, "stdin"
        return None, "No input received on stdin."
    except Exception as e:
        return None, f"Could not read stdin: {e}"


def _resolve_context(question_args):
    """Resolve context from --file, stdin, or clipboard.

    Returns:
        tuple: (context_text, source_name) or (None, error_message)
    """
    file_path = question_args.get("--file")

    if file_path:
        return _read_context_from_file(file_path)

    # Non-TTY stdin can mean piped data OR a closed pipe (cron, systemd, some IDE
    # terminals). Try reading, but fall through to clipboard if nothing's there.
    if not sys.stdin.isatty():
        text, src = _read_context_from_stdin()
        if text:
            return text, src
        # stdin was empty — fall through to clipboard

    return _read_context_from_clipboard()


def _page_context(entry, page):
    """Extract one page of the open book. Returns (text, source) or (None, err)."""
    if not page:
        return None, (
            "No last-read page on file. "
            "Run `page N` or `askp N <question>` to say where you are."
        )

    from .readers.current_page import get_page_text
    file_path = LIBRARY_ROOT / entry["file_path"]
    file_type = entry.get("file_type", "")
    page_text = get_page_text(file_path, page, file_type)
    if not page_text:
        return None, (
            f"Couldn't extract page {page} from {file_path.name}. "
            "Copy text in your reader and use `ask`, or check the page number."
        )
    return page_text, f"page {page} (from {file_path.name})"


def _resolve_context_in_reading_mode(entry, progress_data, *, skip_clipboard=False, page_override=None):
    """
    Context resolver for ask / askp inside reading_mode_loop.

    `ask` (skip_clipboard=False): clipboard first, then saved page.
    `askp` (skip_clipboard=True): always the page — saved, or page_override.
    """
    if not skip_clipboard:
        context_text, source = _resolve_context({})
        if context_text:
            return context_text, source

    page = page_override
    if page is None:
        page = (progress_data.get(entry.get("id")) or {}).get("page")

    context_text, source = _page_context(entry, page)
    if context_text:
        return context_text, source
    if skip_clipboard or not source:
        return None, source
    return None, "Clipboard is empty and " + source[0].lower() + source[1:]


def _preview_context(text, width=80):
    """One-line snippet so stale clipboard is obvious before the LLM call."""
    preview = " ".join(text.split())
    if len(preview) > width:
        preview = preview[:width] + "…"
    return preview


def _parse_askpage_args(rest):
    """Parse `askp` / `askpage` args.

    Forms:
      askp <question>
      askp 50 <question>
      askp -p 50 <question>
      askp --page 50 <question>

    A leading all-digits token is the page. `1.1.1` is not a page number.

    Returns:
        (page_or_None, question) or (None, None) on usage error (message printed).
    """
    tokens = rest.split()
    if not tokens:
        print("Usage: askp [N | -p N] <question>")
        print("  askp <question>           this page (skips clipboard)")
        print("  askp 50 <question>        page 50 (skips clipboard)")
        print("  askp -p 50 <question>     same, explicit")
        return None, None

    page = None
    if tokens[0] in ("-p", "--page"):
        if len(tokens) < 2 or not tokens[1].isdigit() or int(tokens[1]) < 1:
            print("Usage: askp -p N <question>   (N is a positive integer)")
            return None, None
        page = int(tokens[1])
        question = " ".join(tokens[2:])
    elif tokens[0].isdigit():
        page = int(tokens[0])
        if page < 1:
            print("Page must be 1 or higher.")
            return None, None
        question = " ".join(tokens[1:])
    else:
        question = rest.strip()

    if not question:
        print("Please provide a question.")
        print("Usage: askp [N | -p N] <question>")
        return None, None
    return page, question


def _save_page(entry, page):
    """Record the current page in reading_progress.json."""
    progress_data = load_progress()
    file_id = entry.get("id")
    if file_id not in progress_data:
        progress_data[file_id] = {}
    progress_data[file_id]["page"] = page
    progress_data[file_id]["last_opened"] = datetime.now().isoformat()
    save_progress(progress_data)
    return progress_data


def _print_ask_answer(context_text, source, question):
    """Show a context preview, call the LLM, print the answer."""
    print(f'Context from {source} ({len(context_text)} chars): "{_preview_context(context_text)}"')
    print("Asking...")
    backend = get_backend()
    answer = backend.ask(context_text, question)
    print("\n--- Answer ---")
    print(answer)
    print("--------------")


def fuzzy_match(query, text, threshold=0.6):
    """Calculate similarity ratio between query and text"""
    query_lower = query.lower()
    text_lower = text.lower()

    # Exact substring match gets bonus
    if query_lower in text_lower:
        return 1.0

    # Otherwise use sequence matcher
    return SequenceMatcher(None, query_lower, text_lower).ratio()


def search_catalog(query, field=None, file_type=None, ddc=None, fuzzy=True):
    """
    Search the catalog for matching entries
    query: search term
    field: specific field to search (title, author, subjects, category) or None for all
    file_type: filter by file type (pdf, epub, etc.)
    ddc: search by DDC number (exact or prefix match)
    fuzzy: enable fuzzy matching for typos
    """
    catalog = load_catalog()

    # If no search criteria are provided, return the whole catalog
    if not query and not field and not file_type and not ddc:
        return catalog

    results = []

    query_lower = query.lower() if query else ""

    for entry in catalog:
        match = False
        score = 0.0

        # Filter by file type first
        if file_type and entry.get("file_type", "").lower() != file_type.lower():
            continue

        # If no other criteria, it's a match because it passed the file_type filter
        if not ddc and not query:
            match = True
            score = 1.0

        # DDC search
        elif ddc:
            entry_ddc = entry.get("ddc", "")
            if entry_ddc and str(entry_ddc).startswith(str(ddc)):
                match = True
                score = 1.0

        # Text search
        elif query:
            if field is None:
                # Search all fields
                title_score = fuzzy_match(query, entry.get("title", ""))
                author_score = fuzzy_match(query, entry.get("author", ""))
                subject_scores = [
                    fuzzy_match(query, s) for s in entry.get("subjects", [])
                ]
                category_score = fuzzy_match(query, entry.get("category", ""))

                max_score = max(
                    [title_score, author_score, category_score] + subject_scores
                )

                if fuzzy:
                    if max_score >= 0.6:
                        match = True
                        score = max_score
                else:
                    if max_score == 1.0:  # Exact match only
                        match = True
                        score = max_score

            elif field == "title":
                score = fuzzy_match(query, entry.get("title", ""))
                match = score >= (0.6 if fuzzy else 1.0)
            elif field == "author":
                score = fuzzy_match(query, entry.get("author", ""))
                match = score >= (0.6 if fuzzy else 1.0)
            elif field == "subject":
                scores = [fuzzy_match(query, s) for s in entry.get("subjects", [])]
                score = max(scores) if scores else 0
                match = score >= (0.6 if fuzzy else 1.0)
            elif field == "category":
                score = fuzzy_match(query, entry.get("category", ""))
                match = score >= (0.6 if fuzzy else 1.0)

        if match:
            entry["_score"] = score
            results.append(entry)

    # Sort by score (highest first)
    results.sort(key=lambda x: x.get("_score", 0), reverse=True)

    return results


def display_results(results, show_progress=True):
    """Display search results in a numbered list"""
    if not results:
        print("No results found.")
        return None

    progress_data = load_progress() if show_progress else {}
    print(f"\nFound {len(results)} result(s):\n")

    for i, entry in enumerate(results, 1):
        author_str = f" by {entry['author']}" if entry.get("author") else ""
        ddc_str = f" [DDC: {entry['ddc']}]" if entry.get("ddc") else ""
        subjects_str = ", ".join(entry.get("subjects", [])[:3])  # Show first 3 subjects

        # Check reading progress
        file_id = entry.get("id")
        progress_str = ""
        if file_id in progress_data:
            prog = progress_data[file_id]
            if "page" in prog:
                progress_str = f" 📖 Last read: p.{prog['page']}"
            if "last_opened" in prog:
                progress_str += f" ({prog['last_opened']})"

        print(f"{i}. {entry['title']}{author_str}{ddc_str}")
        print(f"   Subjects: {subjects_str}")
        print(f"   Location: {entry['file_path']}{progress_str}")
        print()

    return results


def reading_mode_loop(entry):
    """Interactive loop for the active reading session."""
    print(f"\n--- Reading Session: {entry['title']} ---")
    print("Commands:")
    print("  ask <question>            Ask AI (clipboard if set, else this page)")
    print("  askp [N] <question>       Ask AI about this page (skips clipboard)")
    print("  page N                    Set the current page number")
    print("  notes                     Export notes to Joplin or Obsidian")
    print("  done                      Mark this book as read")
    print("  unread                    Remove read status")
    print("  q                         Quit reading session (and return to search)")

    while True:
        try:
            user_input = input("\n(dlm) > ").strip()
        except (KeyboardInterrupt, EOFError):
            print()
            break

        if not user_input:
            continue

        if user_input.lower() in ["q", "quit", "exit"]:
            break

        # page N — set the current page number so the next `ask`/`askp`
        # grabs the right page. (Sioyek/Foliate/Skim don't expose current
        # page over IPC; this is the cheapest manual sync.)
        if user_input.lower().startswith("page "):
            parts = user_input.split(maxsplit=1)
            if len(parts) < 2 or not parts[1].strip().isdigit():
                print("Usage: page N   (N is a positive integer)")
                continue
            new_page = int(parts[1].strip())
            if new_page < 1:
                print("Page must be 1 or higher.")
                continue
            _save_page(entry, new_page)
            print(f"📖 Page set to {new_page}.")
            continue

        if user_input.lower() == "done":
            progress_data = load_progress()
            file_id = entry.get("id")
            if file_id not in progress_data:
                progress_data[file_id] = {}
            progress_data[file_id]["status"] = "read"
            save_progress(progress_data)
            print(f"✅ Marked '{entry['title']}' as read.")
            continue

        if user_input.lower() == "unread":
            progress_data = load_progress()
            file_id = entry.get("id")
            if file_id in progress_data and "status" in progress_data[file_id]:
                del progress_data[file_id]["status"]
                save_progress(progress_data)
                print(f"📖 Removed read status from '{entry['title']}'.")
            else:
                print("Book wasn't marked as read.")
            continue

        if user_input.lower() == "notes":
            export_notes(entry)
            continue

        cmd = user_input.split(maxsplit=1)[0].lower()
        rest = user_input[len(cmd):].strip()

        # askpage / askp — always the page, ignore clipboard.
        # Optional page: `askp 50 …` or `askp -p 50 …` (also saves progress).
        if cmd in ("askp", "askpage"):
            page_override, question = _parse_askpage_args(rest)
            if question is None:
                continue
            if page_override is not None:
                progress_data = _save_page(entry, page_override)
            else:
                progress_data = load_progress()
            context_text, source = _resolve_context_in_reading_mode(
                entry, progress_data, skip_clipboard=True, page_override=page_override
            )
            if not context_text:
                print(f"Error: {source}")
                continue
            _print_ask_answer(context_text, source, question)
            continue

        if cmd == "ask":
            question = rest
            if not question:
                print("Please provide a question.")
                continue

            # Clipboard first, then auto-grab the saved page from the file.
            progress_data = load_progress()
            context_text, source = _resolve_context_in_reading_mode(entry, progress_data)
            if not context_text:
                print(f"Error: {source}")
                continue
            _print_ask_answer(context_text, source, question)
            continue

        print("Unknown command. Try 'ask ...', 'askp ...', 'notes', 'done', or 'q'.")


def open_file(entry, set_page=None):
    """Open a file and enter reading mode."""
    if not _open_file(entry, set_page=set_page):
        return False

    # Enter the interactive reading loop
    reading_mode_loop(entry)
    
    return True


def _format_biblio_md(entry):
    """Build a markdown biblio header from a catalog entry."""
    parts = []
    if entry.get("author"):
        parts.append(f"**Author:** {entry['author']}")
    if entry.get("ddc"):
        parts.append(f"**DDC:** {entry['ddc']}")
    if entry.get("subjects"):
        parts.append(f"**Subjects:** {', '.join(entry['subjects'])}")
    return "\n".join(parts)


def _sync_highlights_to_joplin(entry, highlights, author_tags):
    """Append highlights Joplin has not already received."""
    title = entry.get("title", "Notes")
    book_id = str(entry.get("id") or "")

    if not highlights:
        print("No highlights found.")
        return False

    from .sync_state import add_synced_ids, load_synced_ids

    already = load_synced_ids(book_id, "joplin") if book_id else set()
    new = [h for h in highlights if h.uuid not in already]
    if not new:
        print("No new highlights to sync.")
        return False

    biblio_str = _format_biblio_md(entry)
    lines = [f"# Notes for {title}", "", biblio_str, "", "---", ""]
    for hl in new:
        if hl.text:
            lines.append(f"> {hl.text}")
        if hl.note:
            lines.append(f"\n**Note:** {hl.note}\n")
        if hl.page is not None:
            lines.append(f"(page {hl.page})")
        lines.append("")

    print(f"Found {len(new)} new highlight(s) (of {len(highlights)} total). Exporting to Joplin...")
    joplin = JoplinClient()
    if joplin.notebook_id:
        joplin.create_or_update_note(title, "\n".join(lines), tags=author_tags, append=True)
        if book_id:
            add_synced_ids(book_id, [h.uuid for h in new], "joplin")
        return True
    print("Could not find or create Joplin notebook. Please check your config.")
    return False


def _export_highlights(entry, highlights, author_tags):
    """Send a highlight list to each configured destination."""
    from .obsidian import NotesError, destinations, export_highlights

    if not highlights:
        print("No highlights found.")
        return False

    try:
        dests = destinations()
    except NotesError as exc:
        print(exc)
        return False

    wrote = False
    for dest in dests:
        if dest == "obsidian":
            try:
                result = export_highlights(entry, highlights)
            except NotesError as exc:
                print(exc)
                continue
            print(result.message)
            wrote = wrote or result.written > 0
        else:
            wrote = _sync_highlights_to_joplin(entry, highlights, author_tags) or wrote
    return wrote


def export_notes(entry):
    """Extract notes and export them.

    Destination comes from notes.destination: joplin, obsidian, or both.
    Sioyek and Foliate return highlight ids, and only new ones are written.
    Skim and Apple Books return one blob. Obsidian writes that blob once.
    """
    file_path = entry["file_path"]
    full_path = LIBRARY_ROOT / file_path
    file_type = entry.get("file_type", "").lower()
    title = entry.get("title", "Notes")
    author = entry.get("author", "")

    # Create author tag
    author_tags = []
    if author:
        names = author.split(" ")
        if len(names) > 1:
            last_name = names[-1]
            first_name = "-".join(names[:-1])
            author_tags.append(f"{last_name.lower()}-{first_name.lower()}")
        else:
            author_tags.append(author.lower())

    notes = None

    # ── PDF path ──────────────────────────────────────────────────
    if file_type == "pdf":
        from .readers import get_highlights_from_reader

        highlights = get_highlights_from_reader("pdf", full_path)

        if isinstance(highlights, list):
            return _export_highlights(entry, highlights, author_tags)

        # Legacy path: string-based extraction (Skim on Mac)
        skim_notes = extract_skim_notes(full_path)
        if skim_notes:
            biblio_str = _format_biblio_md(entry)
            notes = f"# Notes for {title}\n\n{biblio_str}\n---\n\n{skim_notes}"

    # ── EPUB path ─────────────────────────────────────────────────
    elif file_type in ["epub", "mobi", "azw3", "azw"]:
        # Try the Highlight-list reader first (Foliate on Linux)
        from .readers import get_highlights_from_reader

        highlights = get_highlights_from_reader(file_type, full_path)

        if isinstance(highlights, list):
            return _export_highlights(entry, highlights, author_tags)

        # Legacy path: Apple Books dict (macOS)
        data = extract_apple_books_notes(title)
        if data and data["notes"]:
            biblio_info = data.get("bibliographical_info", {})
            apple_notes = data.get("notes", [])

            # Format bibliographical info
            biblio_str = ""
            if biblio_info:
                biblio_str += f"**Author:** {biblio_info.get('author', 'N/A')}\n"
                biblio_str += f"**Genre:** {biblio_info.get('genre', 'N/A')}\n"
                biblio_str += f"**Language:** {biblio_info.get('language', 'N/A')}\n"
                biblio_str += (
                    f"**Page Count:** {biblio_info.get('page_count', 'N/A')}\n"
                )
                if biblio_info.get("release_date"):
                    release_date = datetime(2001, 1, 1) + datetime.timedelta(
                        seconds=biblio_info["release_date"]
                    )
                    biblio_str += (
                        f"**Release Date:** {release_date.strftime('%Y-%m-%d')}\n"
                    )

                if biblio_info.get("description"):
                    biblio_str += f"\n---\n\n> {biblio_info['description']}\n\n---\n\n"

            formatted_notes = [f"# Notes for {title}\n\n{biblio_str}"]
            for note in apple_notes:
                if note.get("highlight"):
                    formatted_notes.append(f"> {note['highlight']}")
                if note.get("note"):
                    formatted_notes.append(f"\n**Note:** {note['note']}\n")
            notes = "\n".join(formatted_notes)

    # ── Final export (readers that return one blob, not highlight ids) ──
    if not notes:
        print("No new notes found to export.")
        return

    from .obsidian import NotesError, destinations, export_legacy_markdown

    try:
        dests = destinations()
    except NotesError as exc:
        print(exc)
        return

    for dest in dests:
        if dest == "obsidian":
            try:
                result = export_legacy_markdown(entry, notes)
            except NotesError as exc:
                print(exc)
                continue
            print(result.message)
            continue
        print("Found notes. Exporting to Joplin...")
        joplin = JoplinClient()
        if joplin.notebook_id:
            joplin.create_or_update_note(title, notes, tags=author_tags, append=True)
        else:
            print("Could not find or create Joplin notebook. Please check your config.")


def print_usage():
    """Print usage information"""
    print(
        """
Enhanced Digital Library Search Tool

Usage:
  dlm <query>                    Search all fields (fuzzy)
  dlm --title <query>            Search titles only
  dlm --author <query>           Search authors only
  dlm --subject <query>          Search subjects only
  dlm --category <query>         Search categories only
  dlm --ddc <number>             Search by DDC number (e.g., 780, 006.3)
  dlm --type <ext> <query>       Filter by file type (pdf, epub)
  dlm --set-page <n> <query>     Set/save page for the selected file immediately
  dlm --exact <query>            Disable fuzzy matching (exact only)
  dlm ask <question>              Ask AI about selected text (clipboard / --file / stdin)
  dlm ask <question> --file PATH  Ask AI about text in a file

DDC Quick Reference:
  000 - Computer Science     400 - Language          700 - Arts
  100 - Philosophy           500 - Science           780 - Music  
  200 - Religion             600 - Technology        790 - Recreation

Examples:
  python search_enhanced.py beethoven
  python search_enhanced.py --ddc 780           # All music
  python search_enhanced.py --ddc 006.3         # AI/ML only
  python search_enhanced.py --type pdf homer
  python search_enhanced.py --subject "byzantine liturgy"
  python search_enhanced.py --exact "Machine Learning"

After searching, enter a number to open that file, or 'q' to quit.
"""
    )


def main():
    # Helper Command: Ask about selected text
    if len(sys.argv) > 1 and sys.argv[1] == "ask":
        if len(sys.argv) < 3:
            print("Usage: dlm ask <question> [--file PATH]")
            print()
            print("Context sources (in priority order):")
            print("  --file PATH   Read context from a file")
            print("  stdin pipe    e.g. cat notes.txt | dlm ask 'summarize'")
            print("  clipboard     Text you copied with Ctrl/Cmd+C")
            return

        # Parse --file flag and extract question
        question_parts = []
        file_path = None
        i = 2
        while i < len(sys.argv):
            arg = sys.argv[i]
            if arg == "--file":
                if i + 1 < len(sys.argv):
                    file_path = sys.argv[i + 1]
                    i += 2
                else:
                    print("Error: --file requires a path")
                    return
            else:
                question_parts.append(arg)
                i += 1

        question = " ".join(question_parts)
        if not question:
            print("Usage: dlm ask <question> [--file PATH]")
            return

        context_text, source = _resolve_context({"--file": file_path})
        if not context_text:
            print(f"Error: {source}")
            return

        print(f"Context from {source} ({len(context_text)} chars).")
        print(f"Asking: {question}...\n")

        backend = get_backend()
        answer = backend.ask(context_text, question)
        print("--- Answer ---")
        print(answer)
        print("--------------")
        return

    if len(sys.argv) > 1 and sys.argv[1] in ["-h", "--help"]:
        print_usage()
        return

    # Parse arguments
    field = None
    query = None
    file_type = None
    ddc = None
    fuzzy = True

    set_page = None
    i = 1
    while i < len(sys.argv):
        arg = sys.argv[i]

        if arg == "--title":
            field = "title"
            i += 1
        elif arg == "--author":
            field = "author"
            i += 1
        elif arg == "--subject":
            field = "subject"
            i += 1
        elif arg == "--category":
            field = "category"
            i += 1
        elif arg == "--ddc":
            if i + 1 < len(sys.argv):
                ddc = sys.argv[i + 1]
                i += 2
            else:
                print("Error: --ddc requires a number")
                return
        elif arg == "--type":
            if i + 1 < len(sys.argv):
                file_type = sys.argv[i + 1]
                i += 2
            else:
                print("Error: --type requires a file extension")
                return
        elif arg == "--set-page":
            if i + 1 < len(sys.argv) and sys.argv[i + 1].isdigit():
                set_page = int(sys.argv[i + 1])
                i += 2
            else:
                print("Error: --set-page requires an integer page number")
                return
        elif arg == "--exact":
            fuzzy = False
            i += 1
        else:
            # Rest is the query
            query = " ".join(sys.argv[i:])
            break

    # If specific arguments are used, run once
    if set_page is not None or query:
        results = search_catalog(query, field, file_type, ddc, fuzzy)
        if not results:
            print("No results found.")
            return

        progress_data = load_progress()
        selected_entry = run_fzf_search(results, progress_data)
        if selected_entry:
            open_file(selected_entry, set_page=set_page)
        return

    # Interactive Loop Mode
    while True:
        results = search_catalog(None, field, file_type, ddc, fuzzy)

        if not results:
            print("No results found.")
            break

        progress_data = load_progress()
        selected_entry = run_fzf_search(results, progress_data)

        if selected_entry:
            open_file(selected_entry)
            print("\nReturning to library...")
            import time

            time.sleep(1)
        else:
            print("Goodbye!")
            break


if __name__ == "__main__":
    main()
