# Digital Library Manager (DLM)

A cross-platform, command-line toolset for managing, reading, and annotating a personal digital library using the **Dewey Decimal Classification (DDC)** system.

Now featuring an **AI Reading Assistant** that answers questions about selected text in real-time (powered by Google Gemini via OAuth or API key).

![Digital Library Manager Interface](screenshot.png)

## Features

*   **System-Wide CLI:** Type `dlm` from anywhere to fuzzy-search your library.
*   **AI Reading Assistant:** Select text in your reader, copy it, then run `dlm ask "what does this mean?"` — DLM sends the selection to Gemini and prints the answer.
*   **Smart Annotation Sync:** Auto-extracts highlights from Skim (macOS PDF), Sioyek (Linux/macOS PDF), and Foliate (Linux EPUB) to Joplin, with intelligent dedup.
*   **Auto-Sorting:** Automatically organizes `_Inbox` files into DDC subject folders.
*   **Bundle ingest (agents):** `dlm-sort-inbox` files a Humble/O'Reilly drop using PDF-native metadata instead of Open Library.
*   **Code/Data Separation:** Your library lives wherever you want (local, OneDrive, Dropbox); the code lives here.
*   **Cross-Platform:** Runs on macOS and Linux.

---

## Installation & Setup

### Prerequisites

#### macOS
```bash
brew install pipx fzf poppler exiftool
# Recommended (optional):
#   Skim (PDF reader):      brew install --cask skim
#   Joplin (note sync):     brew install --cask joplin
```

#### Linux (Debian / Ubuntu)
```bash
sudo apt install pipx fzf poppler-utils libimage-exiftool-perl xclip
# Recommended (optional):
#   sioyek  (PDF reader):   sudo apt install sioyek
#   Foliate (EPUB reader):  sudo apt install foliate
#   Joplin (note sync):     install script at https://joplinapp.org/help/install
```

#### Linux (Arch)
```bash
sudo pacman -S python-pipx fzf poppler perl-image-exiftool xclip
# Recommended (optional):
#   sioyek  (PDF reader):  AUR — e.g. yay -S sioyek
#   Foliate (EPUB reader): sudo pacman -S foliate
#   Joplin (note sync):    AUR — e.g. yay -S joplin-desktop
```

#### Common (all platforms)
```bash
git clone https://github.com/utrumsit/dlm.git
cd dlm
pipx install -e .
```

This installs the following commands system-wide:

| Command | Description |
| :--- | :--- |
| `dlm` | Fuzzy-search your library and open books |
| `dlm-catalog` | Rescan all folders and rebuild `catalog.json`. Run after adding files. |
| `dlm-sort` | Scan `_Inbox/`, look up ISBNs/titles, and move files to correct DDC folders. |
| `dlm-sort-inbox` | **Agent helper** for Humble/O'Reilly bundles. Reads title/author from the PDF, guesses DDC, refuses Open Library overwrites, then catalogs. Not a pipx entry point — `scripts/sort_inbox.py`, linked as `~/.local/bin/dlm-sort-inbox`. |
| `dlm-init` | Scaffold the DDC directory structure and a starter config. |
| `dlm-toc` | Generate a `TOC.md` markdown file listing your entire collection. |
| `dlm-auth` | Authenticate with Google via OAuth for the AI Reading Assistant. |
| `dlm-config` | View, check, or edit config (`show`, `check`, `set`, `migrate`). |
| `dlm-doctor` | Diagnose your installation (checks all tools, readers, services). |
| `dlm-metafix` | Scan and fix metadata for existing books (title, author, ISBN). |

### First-Run Setup

1.  **Set your library root** (add to `~/.zshrc` or `~/.bashrc`):
    ```bash
    export DLM_LIBRARY_ROOT="/path/to/your/DigitalLibrary"
    ```
    Then reload: `source ~/.zshrc`

2.  **Scaffold the folder structure** (first time only):
    ```bash
    dlm-init
    ```

3.  **Configure DLM:**
    ```bash
    dlm-config check    # shows defaults, offers to write config.toml
    ```
    Then edit `~/.config/dlm/config.toml`:
    *   **Joplin:** Add your Web Clipper token.
    *   **Gemini AI** (choose one):
        *   **OAuth (recommended):** Add `llm.gemini.client_id` and `client_secret`, then run `dlm-auth`.
        *   **API key:** Set `llm.gemini.api_key` or the `GOOGLE_API_KEY` env var.
    *   **Readers:** Set `readers.pdf` / `readers.epub` if you want to override platform defaults.

    **Upgrading from config.py?** Run `dlm-config migrate` to auto-convert.

4.  **Build the catalog:**
    ```bash
    dlm-catalog
    ```

5.  **Verify your setup:**
    ```bash
    dlm-doctor
    ```

---

## Usage

### Search & Read
```bash
dlm
```
*   Type to fuzzy-search by title, author, subject, or filename.
*   Press **Enter** to open in your configured reader (Skim, Sioyek, Foliate, etc.).
*   Use `--ddc 780` to filter by DDC category, `--type pdf` for file type.

### AI Reading Assistant

Select text in your reader (Ctrl/Cmd+C), then ask a question:

```bash
dlm ask "explain this in simple terms"
```

Context sources (in priority order):
*   `--file PATH` — read context from a file
*   `cat notes.txt | dlm ask "summarize"` — piped stdin
*   Clipboard — whatever you last copied

You can also use it inside Reading Mode after opening a book:
```text
(dlm) > ask What is the main argument here?
(dlm) > askp What does Danka mean by definition 1.1.1?
(dlm) > askp 50 Explain the diagram
```

`ask` uses the clipboard if it has anything, then falls back to the current page. `askp` / `askpage` **always** uses the page (`pdftotext` / ebooklib) and ignores the clipboard — use it when the clipboard has leftover text from something else. A leading number (`askp 50 …` or `askp -p 50 …`) picks that page and saves it as your place in the book. The page otherwise comes from the last `page N` / `--set-page` you ran.

#### Choosing your "ask" backend

`dlm ask` is backend-agnostic. Three forms of `llm.backend` are supported:

| Form | Example | Use when |
|------|---------|----------|
| `native:gemini` (or just `gemini`) | `gemini` | You want Google's Gemini, configured via `dlm-auth` or `llm.gemini.api_key` |
| `cli:<command>` | `cli:hermes --provider sauron_qwen --model pi` | You want to route through a local agent CLI (Hermes, Claude Code, Codex, Ollama, anything) |
| `http:<base_url>` | `http:http://100.89.104.72:8099/v1` | You have an OpenAI-compatible endpoint (llama.cpp, vLLM, Ollama, LM Studio, OpenAI) |

In `~/.config/dlm/config.toml`:

```toml
[llm]
# Pick one of:
backend = "gemini"
# backend = "cli:hermes --provider sauron_qwen --model pi"
# backend = "http:http://localhost:11434/v1"

# Required only for http: backends
[llm.http]
# api_key = "..."   # or set LLM_API_KEY env var
# model   = "qwen3.8-flash-next"
```

You can override per-invocation with the `DLM_BACKEND` environment variable:

```bash
DLM_BACKEND="cli:claude -p" dlm ask "summarize this"
```

For CLI backends, bump the per-call timeout if the agent is slow to start:

```bash
DLM_CLI_TIMEOUT=300 dlm ask "..."
```

Built-in CLI presets (work without flags):
*   `cli:hermes` → `hermes -z "<prompt>"` (pass `--provider`, `--model` as extras)
*   `cli:claude` → `claude -p` (reads prompt from stdin)
*   `cli:codex`  → `codex exec --quiet "<prompt>"`

Free-form CLIs are also accepted: `cli:ollama run llama3.2`, `cli:/usr/local/bin/my-agent --chat`, etc.

Run `dlm-doctor` to see which backend is active and whether it's reachable.

### Sync Notes
In the reading prompt, sync highlights to Joplin:
```text
(dlm) > notes
```
Pulls highlights from your reader and appends them to a Joplin notebook. Only **new** highlights are synced (tracked per book).

### Sorting a book bundle (for agents)

Use this when the user drops a Humble Bundle (or similar) of new PDFs into Downloads. **Do not run raw `dlm-sort` on a new-book bundle.** Open Library often misses recent O’Reilly titles or matches the wrong book, and `dlm-sort` will happily write that bad metadata into the PDF.

```bash
# Preview what will be filed (no moves)
dlm-sort-inbox --move-from ~/Downloads --since today --dry-run

# Move today's PDFs into _Inbox, file them, rebuild catalog
dlm-sort-inbox --move-from ~/Downloads --since today
```

If the files are already in `_Inbox/`:

```bash
dlm-sort-inbox --dry-run
dlm-sort-inbox
```

What it does:

1. Reads **Title** / **Author** from the PDF (`exiftool`, then the title page). It does **not** trust Open Library for new books.
2. Guesses a Dewey number from the title + filename (005.133 programming languages, 006.31 ML, 006.312 data, etc.) using this library’s existing `005` / `006` folder rules.
3. Drives `dlm-sort` and answers **n** to “Write metadata to file?”
4. Runs `dlm-catalog`.

After a run: check for same-edition duplicates (Humble often re-downloads a book already in the library) and delete the extra copy. Confirm DDC guesses that look off — the rules live at the top of `scripts/sort_inbox.py`.

### Retroactive Metadata Fixing
Scan and fix metadata for existing books:
```bash
dlm-metafix --dry-run       # safe preview
dlm-metafix --yes           # apply all
```

### Configuration Reference
```bash
dlm config show    # all keys with values and sources (env / file / default)
dlm config check   # diff against schema, offer to fill missing keys
dlm config set joplin.token abc123    # set a value by dotted path
dlm config migrate # convert legacy config.py → config.toml
```
Full key reference: see `config.toml.example`.

---

## Multi-Machine Sync

*   **Sync Data, Not Code:** Keep your library folder in OneDrive/Dropbox (or sync with rclone). Keep this code repo separate.
*   **Config is Per-Machine:** Each machine has its own `~/.config/dlm/config.toml` with machine-specific tokens and paths. Never sync this file.
*   **rclone (recommended over OneDrive app):** OneDrive's filesystem driver often shows files as "local" but can't actually read them. Use rclone to sync to a real local folder:
    ```bash
    rclone sync onedrive:Documents/DigitalLibrary /path/to/local/DigitalLibrary
    ```
    Set `DLM_LIBRARY_ROOT` to the local path.
*   **Skim Sidecars (macOS):** In Skim Preferences, enable **"Automatically save notes sidecar file"** so `.skim` annotation files sync across machines.

---

## Project Structure

```
dlm/
├── src/dlm/
│   ├── auth/            # Google OAuth2 flow for Gemini
│   │   └── __init__.py
│   ├── llm/             # LLM backend abstraction (v1: Gemini only)
│   │   ├── base.py      # LLMBackend abstract class
│   │   ├── gemini.py    # Gemini implementation
│   │   └── __init__.py  # get_backend() dispatcher
│   ├── readers/         # Reader abstraction (PDF + EPUB)
│   │   ├── base.py      # Reader abstract class + Highlight dataclass
│   │   ├── skim.py      # Skim (macOS PDF)
│   │   ├── apple_books.py  # Apple Books (macOS EPUB)
│   │   ├── sioyek.py    # Sioyek (Linux/macOS PDF)
│   │   ├── foliate.py   # Foliate (Linux EPUB)
│   │   └── __init__.py  # get_reader() dispatcher
│   ├── catalog.py       # Library scanner, metadata extraction
│   ├── cli.py           # Main CLI entry point and reading mode
│   ├── config_cli.py    # dlm-config subcommands
│   ├── config_schema.py # TOML config dataclass schema
│   ├── data.py          # Catalog and progress file I/O
│   ├── doctor.py        # dlm-doctor diagnostic command
│   ├── extractor.py     # Thin wrappers for reader annotations
│   ├── fzf.py           # fzf interactive search interface
│   ├── init.py          # Library scaffolding
│   ├── joplin.py        # Joplin Web Clipper integration
│   ├── lookup.py        # Metadata lookup (ISBN, OpenLibrary, Google Books)
│   ├── metafix.py       # Retroactive metadata fixer
│   ├── opener.py        # File opening (delegates to readers/)
│   ├── settings.py      # Config loading (TOML + legacy Python)
│   ├── sort.py          # Inbox auto-sorting
│   ├── sync_state.py    # Joplin highlight sync tracking
│   └── toc.py           # Table of contents generator
├── config.toml.example  # TOML config template (recommended)
├── config.py.example    # Python config template (deprecated, auto-migrates)
├── scripts/
│   └── sort_inbox.py    # dlm-sort-inbox — agent helper for Humble/O'Reilly bundles
├── pyproject.toml       # Dependencies and entry points
└── README.md
```

---

*License: MIT*
