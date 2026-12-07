"""
LLM package — pluggable backend abstraction for the reading assistant.

Backends are selected by the `llm.backend` config value. Four forms are
supported:

    llm.backend = "gemini"                              # built-in (native), the default
    llm.backend = "native:gemini"                       # explicit native
    llm.backend = "grok"                                # built-in xAI Grok
    llm.backend = "native:grok"                         # explicit native
    llm.backend = "cli:hermes"                          # shell out to a CLI
    llm.backend = "cli:hermes --provider X --model Y"  # CLI + extra flags
    llm.backend = "http:http://host:port/v1"            # OpenAI-compatible
    llm.backend = "http:https://api.x.ai/v1"            # Grok via the HTTP form

Dispatch is prefix-based:

  cli:<spec>    -> CLIBackend(spec)
  http:<url>    -> HTTPBackend(base_url=url, ...)
  native:<x>    -> build the named native backend ("gemini" or "grok")
  <bare>        -> treated as native:<bare> (back-compat for "gemini")

`get_backend()` raises NotImplementedError with a helpful message listing
the known forms if the requested backend is not registered.

The DLM_BACKEND environment variable, when set, overrides the TOML value
(this is how one-shot `DLM_BACKEND=cli:claude dlm ask "..."` works).
"""

from __future__ import annotations

import os
from typing import Optional

from .base import LLMBackend

# Backend-name registry. Keep this in one place so doctor can iterate it.
KNOWN_NATIVE_BACKENDS = ("gemini", "grok")
KNOWN_CLI_PRESETS = ("hermes", "claude", "codex")


def _detect_prefix(value: str) -> tuple[str, str]:
    """Split '<prefix>:<rest>' into (prefix, rest).

    Recognizes only known dispatch prefixes — leaves URLs intact even
    though they contain ':'. This is what keeps http://host:port/v1 from
    being misparsed as prefix='http', rest='//host:port/v1'.
    """
    known = ("cli:", "native:", "http:")
    for p in known:
        if value.startswith(p):
            return p[:-1], value[len(p):]
    return "native", value


def _build_native(name: str) -> LLMBackend:
    """Instantiate a built-in native backend by name."""
    if name == "gemini":
        from .gemini import GeminiBackend
        return GeminiBackend()
    if name == "grok":
        from .grok import GrokBackend
        return GrokBackend()
    raise NotImplementedError(
        f"Unknown native LLM backend: {name!r}. "
        f"Known native backends: {', '.join(KNOWN_NATIVE_BACKENDS)}."
    )


def get_backend() -> LLMBackend:
    """Get the configured LLM backend instance.

    Selection priority:
      1. DLM_BACKEND environment variable (if set)
      2. llm.backend from config.toml (defaults to "gemini")
    """
    from ..settings import LLM_BACKEND

    raw = os.environ.get("DLM_BACKEND") or LLM_BACKEND or "gemini"
    prefix, rest = _detect_prefix(raw)

    if prefix == "cli":
        from .cli_backend import CLIBackend
        return CLIBackend(rest)

    if prefix == "http":
        from .http_backend import HTTPBackend
        # Base URL is in `rest`. api_key and model come from llm.http.*
        from ..settings import LLM_HTTP_API_KEY, LLM_HTTP_MODEL
        return HTTPBackend(
            base_url=rest,
            api_key=LLM_HTTP_API_KEY,
            model=LLM_HTTP_MODEL,
        )

    if prefix == "native":
        return _build_native(rest)

    raise NotImplementedError(
        f"Unknown LLM backend prefix: {prefix!r}. "
        f"Use one of: native:<name>, cli:<command>, http:<base_url>. "
        f"Known native: {', '.join(KNOWN_NATIVE_BACKENDS)}. "
        f"Known CLI presets: {', '.join(KNOWN_CLI_PRESETS)}."
    )


# ── Backwards-compatible module-level function ────────────────────────

def ask_gemini(context_text: str, question: str) -> str:
    """Convenience wrapper — delegates to GeminiBackend().

    Kept for backwards compatibility with existing callers.
    """
    from .gemini import ask_gemini as _ask_gemini
    return _ask_gemini(context_text, question)


__all__ = [
    "LLMBackend",
    "get_backend",
    "ask_gemini",
    "KNOWN_NATIVE_BACKENDS",
    "KNOWN_CLI_PRESETS",
]