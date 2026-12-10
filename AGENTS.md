# AGENTS.md - Digital Library Manager (DLM)

## Multi-Machine Directory
This code directory is synced via **Syncthing** across multiple machines (macOS + Linux). Any agent reading this file may be on any of them. Detect the current host with `hostname -s` or `platform.node().split('.')[0]` before making machine-specific assumptions.

**Machine-specific notes:** if `AGENTS.local.md` exists alongside this file, read it for host-by-host details (reader paths, per-machine quirks). That file is gitignored but Syncthing-replicated.

### What Syncs (and What Doesn't)
- **Synced (Syncthing):** All code in `src/dlm/`, `scripts/`, `pyproject.toml`, `poetry.lock`, `AGENTS.md`, `.stignore`, `README.md`
- **NOT synced (`.stignore`):** `.venv*/`, `__pycache__/`, `dist/`, `build/`, `.DS_Store`, editor configs
- **NOT synced (local per-machine):** `~/.config/dlm/config.toml`, Poetry virtualenvs
- **Separate sync (OneDrive via rclone):** Library data at `DLM_LIBRARY_ROOT` — books, `catalog.json`, `reading_progress.json`

### Setup on a New/Refreshed Machine
1. Syncthing delivers the code automatically
2. Create local config: `mkdir -p ~/.config/dlm && cp config.toml.example ~/.config/dlm/config.toml` — then edit with machine-specific values
3. (Optional) If a legacy `config.py` exists, run `dlm-config migrate` to auto-convert to TOML
4. Set `DLM_LIBRARY_ROOT` in your shell profile
5. `pipx install -e .` or `poetry install`
6. Verify: `dlm-doctor`

## What This Is
A cross-platform CLI toolset for managing a personal digital library using Dewey Decimal Classification (DDC). Search via fzf, open PDFs in Skim (macOS) or Sioyek (Linux), EPUBs in Apple Books (macOS) or Foliate (Linux), extract annotations, and sync notes to Joplin or an Obsidian vault.

**Why it exists:** Humble Bundle (and similar) dumped a lot of PDFs with no good way to find or read them. The loop is search → open in a real reader → highlights into Joplin. Not Calibre. Karl will make it cooler later; do not expand it in a setup session.

## Architecture: Code vs Data
**Critical concept:** The code repo and the library data are separate. The code lives here (synced by Syncthing). The actual books, catalog, and config live at `DLM_LIBRARY_ROOT` (synced separately via OneDrive/rclone).

- **Code (this directory):** `src/dlm/` — the Python package
- **Data (`DLM_LIBRARY_ROOT`):** DDC folders (`000_Computer_Science/`, etc.), `catalog.json`, `reading_progress.json`, `_Inbox/`
- **Config (`~/.config/dlm/config.toml`):** Local per-machine. Joplin tokens, reader paths, Google API credentials. Never synced.

Never hardcode paths to the library. Always use `LIBRARY_ROOT` from `settings.py`.

## Architecture: Key Abstractions

### Readers (`src/dlm/readers/`)
Platform-agnostic reader abstraction. Each reader implements `Reader` (abstract base class):
- `open(path, page)` — launch the reader app with the file
- `extract_annotations(path)` → `list[Highlight]` — extract highlights/notes
- `is_available()` — check if the reader binary exists

`get_reader(file_type)` dispatches based on config + platform:
- PDF: SkimReader (macOS) / SioyekReader (Linux)
- EPUB: AppleBooksReader (macOS) / FoliateReader (Linux)
- Config override: `readers.pdf = "sioyek"` etc.

### LLM Backends (`src/dlm/llm/`)
Pluggable LLM backend abstraction. Each backend implements `LLMBackend`:
- `ask(context, question)` → `str` — send a question about context text

`get_backend()` dispatches based on `llm.backend` config (default: "gemini").
Built-in native backends are Gemini and Grok (xAI). CLI and OpenAI-compatible HTTP backends are also supported. Do not change the default away from Gemini.

### Config (`settings.py` + `config_schema.py`)
TOML config at `~/.config/dlm/config.toml`. Schema defined as dataclasses in `config_schema.py`. Settings exported as module-level names via `__getattr__` for backward compatibility. Legacy `config.py` auto-migrates on first run.

## Module Map
| Module | Purpose |
|--------|---------|
| `cli.py` | Main entry point (`dlm`). Search, open, reading mode, `ask` subcommand |
| `config_cli.py` | `dlm config` subcommands: show, check, set, migrate |
| `config_schema.py` | TOML config dataclass schema + dotted-path navigation |
| `settings.py` | Config loading (TOML first, legacy Python fallback), env overrides |
| `doctor.py` | `dlm-doctor` diagnostic command (11 checks) |
| `fzf.py` | Interactive fzf-based search with preview panel |
| `opener.py` | Unified file opener — delegates to `readers/` package |
| `readers/` | Reader abstraction (Skim, Apple Books, Sioyek, Foliate) |
| `llm/` | LLM backend abstraction. `gemini` (default), `grok`, `cli:<command>`, `http:<url>` |
| `auth/` | Google OAuth2 flow for Gemini |
| `data.py` | Shared data access — `load_catalog()`, `load_progress()`, `save_progress()` |
| `catalog.py` | Scans library folders, extracts PDF/EPUB metadata, builds `catalog.json` |
| `sort.py` | Auto-sorts `_Inbox/` files using Open Library DDC lookup. **Do not use on new Humble/O'Reilly bundles** — see `scripts/sort_inbox.py` |
| `scripts/sort_inbox.py` | Agent helper (`dlm-sort-inbox`). Files a bundle from `_Inbox` using PDF-native metadata + guessed DDC |
| `extractor.py` | Thin wrappers delegating to reader classes |
| `sync_state.py` | Tracks which highlight IDs have been exported, per destination |
| `joplin.py` | Joplin Web Clipper API client with smart note merging |
| `obsidian.py` | Writes one Markdown file per book into an Obsidian vault |
| `toc.py` | Generates `TOC.md` from library structure |
| `init.py` | Scaffolds a new library with DDC folders |
| `lookup.py` | Shared metadata lookup (ISBN, OpenLibrary, Google Books) |
| `metafix.py` | Retroactive metadata fixer CLI |

## Entry Points (pyproject.toml)
| Command | Module |
|---------|--------|
| `dlm` | `cli:main` |
| `dlm ask "question"` | `cli:main` (subcommand, clipboard/file/stdin) |
| `dlm-catalog` | `catalog:main` |
| `dlm-sort` | `sort:main` |
| `dlm-toc` | `toc:main` |
| `dlm-init` | `init:main` |
| `dlm-auth` | `auth:auth_command` |
| `dlm-config` | `config_cli:main` |
| `dlm-doctor` | `doctor:main` |
| `dlm-metafix` | `metafix:main` |
| `dlm-sort-inbox` | `scripts/sort_inbox.py` (not a poetry entry point; symlink `~/.local/bin/dlm-sort-inbox`) |

## Package Manager
**Poetry** (or pipx for end-users). Virtualenvs live in Poetry's cache, NOT in-project. This avoids Syncthing conflicts between machines.

- `poetry install` — set up on a new machine
- `poetry run dlm` — run without activating venv
- `pipx install -e .` — end-user install (system-wide commands)

## Configuration (`~/.config/dlm/config.toml`)
This file is **local per machine** — never synced. TOML format with sections:

| Section | Key | Purpose |
|---------|-----|---------|
| `[joplin]` | `token`, `api_url`, `notebook_name` | Joplin Web Clipper |
| `[notes]` | `destination`, `vault`, `subdir` | `joplin` (default), `obsidian`, or `both`. Vault is the directory that contains `.obsidian` |
| `[llm]` | `backend` | LLM backend (default: "gemini") |
| `[llm.gemini]` | `api_key`, `client_id`, `client_secret` | Google Gemini credentials |
| `[llm.grok]` | `api_key`, `model` | xAI Grok. Key from `XAI_API_KEY` if empty. Default model `grok-4.7` |
| `[llm.http]` | `base_url`, `api_key`, `model` | OpenAI-compatible HTTP endpoint (`LLM_API_KEY`; `api.x.ai` also reads `XAI_API_KEY`) |
| `[readers]` | `pdf`, `epub` | Reader override (empty = platform default) |
| `[skim]` | `app_path` | Skim.app bundle path (macOS) |
| `[sioyek]` | `binary`, `shared_db` | Sioyek binary and highlights DB |
| `[foliate]` | `binary`, `library_dir` | Foliate binary and library directory |

Legacy `config.py` users: run `dlm-config migrate` to auto-convert.

## DDC Folder Convention
Top-level folders follow `NNN_Name` pattern matching Dewey centuries:
```
000_Computer_Science, 100_Philosophy, 200_Religion, 300_Social_Sciences,
400_Language, 500_Science, 600_Technology, 700_Arts, 800_Literature, 900_History
```
Subcategories nest inside: e.g., `700_Arts/780_Music/781.65_Jazz/`

New categories must be added to **both** `CATEGORY_INFO` (top-level) or `DDC_SUBCATEGORIES` (nested) in `catalog.py`, **and** to `init.py` if they should be created on first run.

## Asking the LLM about a page (agents)

`dlm ask` is the reading-assistant entry point. There are two ways it gets context:

**Standalone** (from any shell):
```bash
dlm ask "what does Danka mean by definition 1.1.1?" --file notes.txt
dlm ask "summarize this"            # uses clipboard
cat excerpt.txt | dlm ask "ELI5?"   # uses stdin
```

**Inside reading mode** (after opening a book via `dlm`):
```text
(dlm) > ask What does Danka mean by definition 1.1.1? ELI5?
(dlm) > askp What does Danka mean by definition 1.1.1?
(dlm) > askp 50 Explain the diagram
```

- `ask` — clipboard if non-empty, else the saved page. Stale clipboard from another app will win.
- `askp` / `askpage` — **always the page**, ignores clipboard. Optional page: `askp 50 <q>` or `askp -p 50 <q>` (also writes `reading_progress.json`).

The page comes from `reading_progress.json` (last `page N` / `--set-page` / `askp N`), and the text is extracted directly from the file:
   - PDF → `pdftotext -layout -f N -l N file.pdf -`
   - EPUB → `ebooklib` + `beautifulsoup4` (lazy-imported; missing deps fall back to clipboard)
If neither clipboard nor a saved page is available, DLM tells you to copy text or run `page N` / `askp N <question>`.

This works **reader-agnostically** — Sioyek, Skim, Foliate, Apple Books all just work because DLM reads from the file itself, not from the reader's IPC.

The backend is selected by `llm.backend` in `~/.config/dlm/config.toml`. Four forms. Gemini stays the default.

```toml
[llm]
# 1. Built-in (Gemini — needs dlm-auth or llm.gemini.api_key). Default.
backend = "gemini"

# 2. Built-in xAI Grok. Export XAI_API_KEY; do not commit a key.
#    Default model is grok-4.7 (override with llm.grok.model).
# backend = "grok"

# 3. Shell out to a local agent CLI
#    Hermes preset uses -z for one-shot; pass provider/model as extras.
# backend = "cli:hermes --provider sauron_qwen --model pi"
#    Other presets: "cli:claude", "cli:codex", or any free-form command.
#    Use DLM_CLI_TIMEOUT=300 if the agent is slow to start.

# 4. OpenAI-compatible HTTP endpoint (llama.cpp, vLLM, Ollama, LM Studio, xAI)
# backend = "http:http://100.89.104.72:8099/v1"
# backend = "http:https://api.x.ai/v1"
# [llm.http]
# api_key = ""       # or LLM_API_KEY; api.x.ai also reads XAI_API_KEY
# model   = "grok-4.7"
```

Override per-invocation with `DLM_BACKEND=grok dlm ask "..."` or `DLM_BACKEND="cli:claude -p" dlm ask "..."`. Grok one-shots still need `XAI_API_KEY`.

**Each machine picks its own.** The config is per-machine (Syncthing excludes it), so the macOS box can use Gemini while the Linux box uses sauron_qwen via Hermes. `dlm-doctor` shows which one is active and whether it's reachable.

CLI backend contract: the agent receives the prompt on stdin (or as a positional/flag arg for `prompt_via_arg` presets) and writes its answer on stdout. DLM wraps it in the "expert reading assistant" prompt format.

## Sorting a book bundle (agents)

When the user buys a Humble Bundle (or similar) and asks to file the PDFs, **use `dlm-sort-inbox`, not `dlm-sort`.**

`dlm-sort` looks up titles on Open Library. New O’Reilly books are often missing or match the wrong work, and the sorter will write that bad metadata into the PDF. `dlm-sort-inbox` reads Title/Author from the file itself, guesses Dewey from the title + Humble slug, answers **n** to Open Library overwrites, then runs `dlm-catalog`.

```bash
# Typical flow: today's Downloads → _Inbox → DDC folders
dlm-sort-inbox --move-from ~/Downloads --since today --dry-run
dlm-sort-inbox --move-from ~/Downloads --since today
```

If the user already moved files into `_Inbox/`:

```bash
dlm-sort-inbox --dry-run
dlm-sort-inbox
```

Afterward:

- Dedup same-edition copies (same ISBN / title / page count). Humble often re-downloads a book already in the library; keep one.
- Spot-check DDC guesses. Keyword rules are in `DDC_RULES` at the top of `scripts/sort_inbox.py` (005.133 languages, 006.31 ML, 006.312 data, 005.54 Excel, …). They file into existing `005_Programming` / `006_Artificial_Intelligence` folders via `sorting_config.json`.
- Do not invent new subcategory folders unless the user asks.

Script path: `scripts/sort_inbox.py`. Command: `dlm-sort-inbox` (symlink in `~/.local/bin`). Full human/agent write-up: README.md → “Sorting a book bundle (for agents)”.

## Known Issues / Tech Debt
- No graceful handling when `catalog.json` doesn't exist (crashes; should suggest running `dlm-catalog`)
- No test suite beyond `test_lookup.py` (manual one-off)
- Per-machine setup TODOs (e.g. unfilled tokens) live in `AGENTS.local.md`, not here
- `dlm-sort` Open Library lookup is unreliable for new books; agents must use `dlm-sort-inbox` for bundles

## Testing
No test suite yet. `test_lookup.py` is a manual one-off script for Open Library API testing.

## Environment Requirements
- **macOS (Darwin):** Skim, Apple Books, AppleScript for context extraction
- **Linux:** Sioyek (PDF), Foliate (EPUB), xclip/wl-clipboard
- **Both:** Python 3.9+, `fzf`, `pdfinfo` (poppler), Joplin (optional, for note sync)
- **Syncthing** for code sync between machines
