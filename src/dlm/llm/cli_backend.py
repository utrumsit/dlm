"""
CLI-backed LLM adapter — shell out to a local agent binary.

Contract: the agent CLI receives the full prompt (context + question) on
stdin and writes its answer on stdout. We pick that contract because it
matches what most agent CLIs already accept (Claude Code's `-p`, Codex's
`exec`, Hermes's `-z`, etc.) and keeps DLM out of the business of per-agent
argument syntax.

Two ways to use this:

  llm.backend = "cli:hermes"        # built-in preset (see _PRESETS)
  llm.backend = "cli:claude -p"     # raw command; the rest of the string
                                     # after the first token is split with
                                     # shlex and appended to the preset call

If the agent CLI uses its own prompt flag instead of stdin (Hermes `-z`,
`codex exec <prompt>`), set `prompt_via_arg = True` in the preset and
the prompt will be appended as a final positional/keyword argument.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from typing import Optional, Sequence

from .base import LLMBackend

# ── Built-in presets ────────────────────────────────────────────────────
# Each preset is (argv, prompt_via_arg). `prompt_via_arg=True` means we
# append the prompt as the last CLI arg instead of piping via stdin.
#
# Hermes: -z <PROMPT> is the one-shot non-interactive path; --provider /
# --model route to your ~/.hermes/config.yaml aliases.
# Claude: -p prints non-interactively; reads prompt from arg or stdin.
# Codex:  `exec` is the non-interactive subcommand; prompt is a positional
#         arg, not stdin.

_PRESETS: dict[str, tuple[Sequence[str], bool]] = {
    "hermes": (["hermes", "-z"],            True),
    "claude": (["claude", "-p"],            False),
    "codex":  (["codex",  "exec"],          True),
}


def _resolve_command(spec: str) -> tuple[list[str], list[str], bool]:
    """
    Split `cli:`-stripped spec into (base_argv, user_extras, prompt_via_arg).

    base_argv is the preset's argv (e.g. ["hermes", "-z"]); user_extras is
    everything the user typed after the head token. Final composition is
    done by _build_argv, which knows each preset's flag layout.

    Examples:
        "hermes"            -> (["hermes", "-z"], [],              True)
        "claude -p"         -> (["claude", "-p"], ["-p"],         False)
        "hermes --provider sauron_qwen --model pi"
                             -> (["hermes", "-z"],
                                 ["--provider", "sauron_qwen",
                                  "--model", "pi"],                True)
        "codex"             -> (["codex", "exec"], [],             True)
    """
    parts = shlex.split(spec)
    if not parts:
        raise ValueError("Empty cli: backend spec")

    head = parts[0]
    if head in _PRESETS:
        base_argv, prompt_via_arg = _PRESETS[head]
        # Dedupe user extras against the preset's own flags
        # (e.g. "claude -p" -> preset has "-p", skip the dup).
        seen = set(base_argv)
        extras = []
        for tok in parts[1:]:
            if tok in seen:
                continue
            seen.add(tok)
            extras.append(tok)
        return list(base_argv), extras, prompt_via_arg

    # Free-form command. Default to stdin delivery; no preset structure.
    return list(parts), [], False


# Map preset name -> index of the arg that takes the prompt value.
# For Hermes, "-z" is followed by the prompt. For Codex "exec", the
# prompt is appended as a positional after the subcommand. Free-form
# commands use argv + [prompt] (end).
#
# Hermes quirk: global flags like `-p <profile>` must come BEFORE `-z`
# because argparse treats `-z` as a flag with an immediate value. So
# for hermes, "extras" go between `hermes` and `-z`, and the prompt
# follows `-z` directly.
_PROMPT_FLAG_INDEX: dict[str, int] = {
    "hermes": 2,   # argv = ["hermes", "-z", PROMPT, ...]  (extras before -z)
    "codex": 2,    # argv = ["codex", "exec", PROMPT, ...]
}


def _build_argv(head: str, base: list[str], extras: list[str], prompt: str) -> list[str]:
    """Build the final argv for a preset, respecting each agent's flag layout.

    Hermes layout:  [hermes, <extras...>, -z, <prompt>]
    Codex layout:   [codex, exec, <extras...>, <prompt>]
    Claude:         prompt goes via stdin, no prompt-in-argv logic
    """
    if head == "hermes":
        # Hermes: drop `-z` from base, splice in extras, then `-z`, then prompt.
        # base for hermes is ["hermes", "-z"].
        without_z = base[:-1]  # ["hermes"]
        return without_z + extras + ["-z", prompt]

    if head == "codex":
        # base is ["codex", "exec"]. Extras slot before the prompt.
        return base + extras + [prompt]

    # Fallback (shouldn't reach — presets without _PROMPT_FLAG_INDEX
    # use stdin delivery).
    return base + extras + [prompt]


def _build_prompt(context: str, question: str) -> str:
    """Format context + question for the agent CLI."""
    return (
        "You are an expert reading assistant. The user is reading a book and "
        "has a question about the selected text below.\n\n"
        "CONTEXT:\n"
        "\"\"\"\n"
        f"{context}\n"
        "\"\"\"\n\n"
        f"QUESTION: {question}\n\n"
        "Answer concisely based on the context."
    )


class CLIBackend(LLMBackend):
    """LLM backend that delegates to a local agent CLI.

    The `spec` argument is the part of the llm.backend value AFTER the
    `cli:` prefix has been stripped by the dispatcher.
    """

    # Plain attribute (overrides LLMBackend.name: str) so Pyright is happy
    # and downstream callers can still do `backend.name`.
    name: str = ""

    def __init__(self, spec: str, timeout: Optional[float] = None):
        self._spec = spec
        parts = shlex.split(spec)
        self._argv, self._extras, self._prompt_via_arg = _resolve_command(spec)
        self._head = parts[0] if parts else ""
        # Timeout priority: explicit arg > DLM_CLI_TIMEOUT env > 180s default.
        # 180s default because agent CLIs (Hermes in particular) take 10-30s
        # even on trivial prompts when hooks/skills/TUI warm up.
        if timeout is None:
            timeout = float(os.environ.get("DLM_CLI_TIMEOUT", "180"))
        self._timeout = timeout
        self.name = f"cli:{spec}"

    def is_available(self) -> bool:
        binary = self._argv[0]
        # Allow absolute paths; `which` for bare names
        if os.path.isabs(binary):
            return os.path.exists(binary) and os.access(binary, os.X_OK)
        return shutil.which(binary) is not None

    def ask(self, context: str, question: str) -> str:
        prompt = _build_prompt(context, question)

        if self._prompt_via_arg:
            # Each preset has its own argv layout (see _build_argv).
            argv = _build_argv(self._head, self._argv, self._extras, prompt)
            stdin_data = None
        else:
            # Claude / default — prompt is the whole stdin.
            argv = self._argv
            stdin_data = prompt

        try:
            proc = subprocess.run(
                argv,
                input=stdin_data,
                capture_output=True,
                text=True,
                timeout=self._timeout,
            )
        except FileNotFoundError:
            binary = self._argv[0]
            return (
                f"Error: CLI backend binary not found: {binary}\n"
                f"  Set llm.backend in ~/.config/dlm/config.toml to an installed "
                f"agent (cli:hermes, cli:claude, cli:codex) or install {binary}."
            )
        except subprocess.TimeoutExpired:
            return (
                f"Error: backend '{self._spec}' timed out after "
                f"{int(self._timeout)}s. Increase with DLM_CLI_TIMEOUT env var "
                f"or fix llm.timeout in config.toml."
            )
        except Exception as e:
            return f"Error: failed to run '{self._spec}': {e}"

        if proc.returncode != 0:
            stderr = (proc.stderr or "").strip()
            return (
                f"Error: '{self._spec}' exited {proc.returncode}.\n"
                + (f"  stderr: {stderr}\n" if stderr else "")
                + f"  Command: {' '.join(argv)}"
            )

        out = (proc.stdout or "").strip()
        if not out:
            return (
                f"Error: '{self._spec}' produced no output. "
                f"Check that the agent is logged in / has credentials."
            )
        return out


__all__ = ["CLIBackend", "_resolve_command", "_PRESETS"]