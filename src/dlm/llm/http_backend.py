"""
OpenAI-compatible HTTP backend for the reading assistant.

Speaks the chat-completions subset of the OpenAI HTTP API, which covers
llama.cpp, vLLM, LM Studio, Ollama (with /v1/chat/completions), and any
OpenAI-compatible cloud provider. Used when llm.backend starts with
"http:" — the part after the prefix is the base URL (with optional
/v1 suffix).

    llm.backend = "http:http://100.89.104.72:8099/v1"

Credentials come from (in priority order):
  1. llm.http.api_key in config.toml
  2. LLM_API_KEY environment variable

Model name comes from llm.http.model in config.toml.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Optional

from ..settings import LLM_HTTP_API_KEY, LLM_HTTP_BASE_URL, LLM_HTTP_MODEL
from .base import LLMBackend


def _normalize_base_url(raw: str) -> str:
    """Strip trailing slash; ensure a base URL even if user gave us a path."""
    url = raw.strip()
    if not url:
        return ""
    return url.rstrip("/")


class HTTPBackend(LLMBackend):
    """OpenAI-compatible chat-completions backend."""

    name: str = ""

    def __init__(
        self,
        base_url: str = "",
        api_key: str = "",
        model: str = "",
        timeout: float = 60.0,
    ):
        self._base_url = _normalize_base_url(base_url)
        self._api_key = api_key or os.environ.get("LLM_API_KEY", "")
        self._model = model
        self._timeout = timeout
        self.name = f"http:{base_url}" if base_url else "http:"

    def is_available(self) -> bool:
        # Cheap probe — just confirm base_url is configured and looks URL-ish.
        return bool(self._base_url) and self._base_url.startswith(("http://", "https://"))

    def ask(self, context: str, question: str) -> str:
        if not self.is_available():
            return (
                "Error: HTTP backend has no base_url configured.\n"
                "  Set llm.http.base_url in config.toml, e.g. "
                "\"http://localhost:11434/v1\" or \"http://100.89.104.72:8099/v1\"."
            )

        url = f"{self._base_url}/chat/completions"
        prompt = (
            "You are an expert reading assistant. The user is reading a book and "
            "has a question about the selected text below.\n\n"
            "CONTEXT:\n"
            "\"\"\"\n"
            f"{context}\n"
            "\"\"\"\n\n"
            f"QUESTION: {question}\n\n"
            "Answer concisely based on the context."
        )

        payload = {
            "model": self._model,
            "messages": [{"role": "user", "content": prompt}],
        }

        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                **({"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}),
            },
        )

        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                body = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", errors="replace") if e.fp else ""
            return (
                f"Error: HTTP {e.code} from {url}\n"
                + (f"  body: {detail[:200]}\n" if detail else "")
                + "  Check that llm.http.base_url / api_key / model are correct."
            )
        except urllib.error.URLError as e:
            return f"Error: cannot reach {url}: {e.reason}"
        except TimeoutError:
            return f"Error: HTTP backend timed out after {int(self._timeout)}s."
        except Exception as e:
            return f"Error: HTTP request failed: {e}"

        try:
            data = json.loads(body)
        except json.JSONDecodeError:
            return (
                f"Error: non-JSON response from {url}\n"
                f"  body: {body[:200]}"
            )

        # OpenAI chat-completions shape
        try:
            return data["choices"][0]["message"]["content"].strip()
        except (KeyError, IndexError, TypeError):
            return (
                "Error: unexpected response shape from HTTP backend.\n"
                f"  body: {json.dumps(data)[:200]}"
            )


def from_config() -> Optional[HTTPBackend]:
    """Build an HTTPBackend from the loaded config, or None if base_url missing."""
    if not LLM_HTTP_BASE_URL:
        return None
    return HTTPBackend(
        base_url=LLM_HTTP_BASE_URL,
        api_key=LLM_HTTP_API_KEY,
        model=LLM_HTTP_MODEL,
    )


__all__ = ["HTTPBackend", "from_config"]