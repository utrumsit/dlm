"""
xAI Grok backend for the reading assistant.

Named form of the OpenAI-compatible HTTP backend, pointed at
https://api.x.ai/v1. Selected when llm.backend is "grok" or "native:grok".

    [llm]
    backend = "grok"

The API key is never read from the repo. Resolution order:

  1. api_key argument (tests and callers)
  2. XAI_API_KEY environment variable
  3. llm.grok.api_key in config.toml

The model defaults to the current flagship (see DEFAULT_GROK_MODEL in
config_schema.py). Override with llm.grok.model.

Gemini stays the default backend. This module is only loaded when Grok
is selected.
"""

from __future__ import annotations

import os

from ..config_schema import DEFAULT_GROK_MODEL
from .http_backend import HTTPBackend

XAI_API_BASE = "https://api.x.ai/v1"

_TROUBLE_HINT = (
    "Check XAI_API_KEY (or llm.grok.api_key) and llm.grok.model. "
    "Create a key at https://console.x.ai."
)

_MISSING_KEY = (
    "Error: No xAI API key found.\n"
    "  Set the XAI_API_KEY environment variable, or llm.grok.api_key\n"
    "  in ~/.config/dlm/config.toml.\n"
    "  Create a key at https://console.x.ai."
)


def _resolve_api_key(explicit: str) -> str:
    if explicit.strip():
        return explicit.strip()
    env_key = os.environ.get("XAI_API_KEY", "").strip()
    if env_key:
        return env_key
    from ..settings import XAI_API_KEY
    return (XAI_API_KEY or "").strip()


def _resolve_model(explicit: str) -> str:
    if explicit.strip():
        return explicit.strip()
    from ..settings import LLM_GROK_MODEL
    configured = (LLM_GROK_MODEL or "").strip()
    return configured or DEFAULT_GROK_MODEL


class GrokBackend(HTTPBackend):
    """xAI Grok via the OpenAI-compatible chat-completions API."""

    def __init__(
        self,
        api_key: str = "",
        model: str = "",
        timeout: float = 60.0,
    ):
        super().__init__(
            base_url=XAI_API_BASE,
            api_key=_resolve_api_key(api_key),
            model=_resolve_model(model),
            timeout=timeout,
            use_llm_api_key_env=False,
            trouble_hint=_TROUBLE_HINT,
        )
        self.name = "grok"

    def is_available(self) -> bool:
        return bool(self._api_key)

    def ask(self, context: str, question: str) -> str:
        if not self._api_key:
            return _MISSING_KEY
        return super().ask(context, question)


__all__ = ["GrokBackend", "XAI_API_BASE", "DEFAULT_GROK_MODEL"]
