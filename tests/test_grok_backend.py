"""Run with PYTHONPATH=src python -m unittest discover -s tests."""
import io
import json
import os
import unittest
import urllib.error
from unittest.mock import patch

from dlm import doctor
from dlm.config_schema import (
    DEFAULT_GROK_MODEL,
    Config,
    LLMConfig,
    LLMGrokConfig,
)
from dlm.llm import KNOWN_NATIVE_BACKENDS, get_backend
from dlm.llm.grok import GrokBackend, XAI_API_BASE
from dlm.llm.http_backend import HTTPBackend


class _Body:
    def __init__(self, raw):
        self._raw = raw
        self.status = 200

    def read(self, n=-1):
        if n is None or n < 0:
            return self._raw
        return self._raw[:n]

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class GrokBackendTests(unittest.TestCase):
    def test_default_backend_is_still_gemini(self):
        self.assertEqual(LLMConfig().backend, "gemini")
        self.assertEqual(KNOWN_NATIVE_BACKENDS[0], "gemini")
        self.assertIn("grok", KNOWN_NATIVE_BACKENDS)
        self.assertEqual(LLMGrokConfig().model, DEFAULT_GROK_MODEL)
        self.assertIn("llm.grok.api_key", Config.list_keys())
        self.assertIn("llm.grok.model", Config.list_keys())

    def test_dispatch_default_still_builds_gemini(self):
        import sys
        from unittest.mock import MagicMock

        fake_mod = MagicMock()
        sentinel = object()
        fake_mod.GeminiBackend.return_value = sentinel
        with patch.dict(os.environ, {"DLM_BACKEND": ""}), \
             patch.dict("dlm.settings._config_store", {"LLM_BACKEND": "gemini"}), \
             patch.dict(sys.modules, {"dlm.llm.gemini": fake_mod}):
            backend = get_backend()
        self.assertIs(backend, sentinel)
        fake_mod.GeminiBackend.assert_called_once_with()

    def test_dispatch_grok_and_native_grok(self):
        for value in ("grok", "native:grok"):
            with self.subTest(value=value):
                with patch.dict(os.environ, {"DLM_BACKEND": value, "XAI_API_KEY": "test-key"}):
                    backend = get_backend()
                self.assertEqual(type(backend).__name__, "GrokBackend")
                self.assertEqual(backend.name, "grok")
                self.assertEqual(backend.base_url, XAI_API_BASE)
                self.assertEqual(backend.api_key, "test-key")

    def test_unknown_native_lists_grok(self):
        with patch.dict(os.environ, {"DLM_BACKEND": "native:nope"}):
            with self.assertRaises(NotImplementedError) as ctx:
                get_backend()
        message = str(ctx.exception)
        self.assertIn("grok", message)
        self.assertIn("gemini", message)

    def test_http_form_still_targets_xai(self):
        with patch.dict(os.environ, {
            "DLM_BACKEND": "http:https://api.x.ai/v1",
            "XAI_API_KEY": "test-key",
            "LLM_API_KEY": "",
        }), patch.dict("dlm.settings._config_store", {
            "LLM_HTTP_API_KEY": "",
            "LLM_HTTP_MODEL": "grok-4.7",
        }):
            backend = get_backend()
        self.assertEqual(type(backend).__name__, "HTTPBackend")
        self.assertEqual(backend.base_url, XAI_API_BASE)
        self.assertEqual(backend.api_key, "test-key")
        self.assertEqual(backend.model, "grok-4.7")

    def test_named_backend_ignores_llm_api_key(self):
        with patch.dict(os.environ, {"XAI_API_KEY": "", "LLM_API_KEY": "other-provider"}), \
             patch.dict("dlm.settings._config_store", {"XAI_API_KEY": ""}):
            backend = GrokBackend()
        self.assertEqual(backend.api_key, "")
        self.assertFalse(backend.is_available())

    def test_env_key_beats_config_file_key(self):
        with patch.dict(os.environ, {"XAI_API_KEY": "env-key"}), \
             patch.dict("dlm.settings._config_store", {"XAI_API_KEY": "file-key"}):
            backend = GrokBackend()
        self.assertEqual(backend.api_key, "env-key")

    def test_config_file_key_used_when_env_empty(self):
        with patch.dict(os.environ, {"XAI_API_KEY": ""}), \
             patch.dict("dlm.settings._config_store", {"XAI_API_KEY": "file-key", "LLM_GROK_MODEL": "grok-4"}):
            backend = GrokBackend()
        self.assertEqual(backend.api_key, "file-key")
        self.assertEqual(backend.model, "grok-4")

    def test_empty_model_falls_back_to_flagship(self):
        with patch.dict(os.environ, {"XAI_API_KEY": ""}), \
             patch.dict("dlm.settings._config_store", {"LLM_GROK_MODEL": "", "XAI_API_KEY": ""}):
            backend = GrokBackend()
        self.assertEqual(backend.model, DEFAULT_GROK_MODEL)

    def test_explicit_model_wins(self):
        with patch.dict("dlm.settings._config_store", {"LLM_GROK_MODEL": "grok-4.7"}):
            backend = GrokBackend(api_key="test-key", model="grok-4")
        self.assertEqual(backend.model, "grok-4")
        self.assertEqual(backend.api_key, "test-key")

    def test_missing_key_does_not_call_network(self):
        with patch.dict(os.environ, {"XAI_API_KEY": "", "LLM_API_KEY": "other-provider"}), \
             patch.dict("dlm.settings._config_store", {"XAI_API_KEY": ""}):
            backend = GrokBackend()
            with patch("urllib.request.urlopen") as urlopen:
                answer = backend.ask("ctx", "q")
        urlopen.assert_not_called()
        self.assertTrue(answer.startswith("Error:"))
        self.assertIn("XAI_API_KEY", answer)

    def test_ask_posts_chat_completions(self):
        captured = {}

        def fake_urlopen(req, timeout=0):
            captured["url"] = req.full_url
            captured["auth"] = req.get_header("Authorization")
            captured["timeout"] = timeout
            captured["body"] = json.loads(req.data.decode())
            return _Body(json.dumps({
                "choices": [{"message": {"content": "  A definition.  "}}],
            }).encode())

        backend = GrokBackend(api_key="test-key", model="grok-4")
        with patch("urllib.request.urlopen", fake_urlopen):
            answer = backend.ask("Danka defines 1.1.1", "What does it mean?")
        self.assertEqual(answer, "A definition.")
        self.assertEqual(captured["url"], "https://api.x.ai/v1/chat/completions")
        self.assertEqual(captured["auth"], "Bearer test-key")
        self.assertEqual(captured["timeout"], 60)
        self.assertEqual(captured["body"]["model"], "grok-4")
        prompt = captured["body"]["messages"][0]["content"]
        self.assertIn("Danka defines 1.1.1", prompt)
        self.assertIn("What does it mean?", prompt)
        self.assertNotIn("test-key", prompt)

    def test_http_error_names_xai_key_and_hides_it(self):
        def fake_urlopen(req, timeout=0):
            raise urllib.error.HTTPError(
                req.full_url, 401, "Unauthorized", None,
                io.BytesIO(b'{"error":"incorrect api key"}'),
            )

        backend = GrokBackend(api_key="test-key", model="grok-4.7")
        with patch("urllib.request.urlopen", fake_urlopen):
            answer = backend.ask("ctx", "q")
        self.assertIn("HTTP 401", answer)
        self.assertIn("XAI_API_KEY", answer)
        self.assertNotIn("test-key", answer)


class HTTPXAIKeyTests(unittest.TestCase):
    def test_xai_host_reads_xai_api_key(self):
        with patch.dict(os.environ, {"LLM_API_KEY": "", "XAI_API_KEY": "xai-from-env"}):
            backend = HTTPBackend(base_url="https://api.x.ai/v1/", api_key="", model="grok-4.7")
        self.assertEqual(backend.base_url, "https://api.x.ai/v1")
        self.assertEqual(backend.api_key, "xai-from-env")

    def test_llm_api_key_wins_over_xai_api_key(self):
        with patch.dict(os.environ, {"LLM_API_KEY": "generic", "XAI_API_KEY": "xai-from-env"}):
            backend = HTTPBackend(base_url="https://api.x.ai/v1", api_key="")
        self.assertEqual(backend.api_key, "generic")

    def test_other_hosts_ignore_xai_api_key(self):
        with patch.dict(os.environ, {"LLM_API_KEY": "", "XAI_API_KEY": "xai-from-env"}):
            backend = HTTPBackend(base_url="http://localhost:11434/v1", api_key="")
        self.assertEqual(backend.api_key, "")

    def test_explicit_key_wins(self):
        with patch.dict(os.environ, {"LLM_API_KEY": "generic", "XAI_API_KEY": "xai-from-env"}):
            backend = HTTPBackend(base_url="https://api.x.ai/v1", api_key="from-config")
        self.assertEqual(backend.api_key, "from-config")


class GrokConfigTests(unittest.TestCase):
    def test_env_override_registered_and_applied(self):
        from dlm.config_cli import ENV_OVERRIDES, _build_config

        self.assertEqual(ENV_OVERRIDES["llm.grok.api_key"], "XAI_API_KEY")
        with patch.dict(os.environ, {"XAI_API_KEY": "env-secret"}):
            cfg = _build_config({
                "llm": {"grok": {"api_key": "file-secret", "model": "grok-4"}},
            })
            self.assertEqual(cfg.llm.backend, "gemini")
            self.assertEqual(cfg.llm.grok.api_key, "env-secret")
            self.assertEqual(cfg.llm.grok.model, "grok-4")
            value, source = Config.resolve_value(cfg, "llm.grok.api_key", "XAI_API_KEY")
            self.assertEqual(value, "env-secret")
            self.assertEqual(source, "env")

    def test_toml_store_then_env_wins(self):
        from dlm import settings

        saved = dict(settings._config_store)
        try:
            settings._apply_toml_to_store({
                "llm": {
                    "backend": "grok",
                    "grok": {"api_key": "file-key", "model": "grok-4"},
                },
            })
            self.assertEqual(settings._config_store["LLM_BACKEND"], "grok")
            self.assertEqual(settings._config_store["XAI_API_KEY"], "file-key")
            self.assertEqual(settings._config_store["LLM_GROK_MODEL"], "grok-4")
            settings._apply_toml_to_store({"llm": {"grok": {"api_key": ""}}})
            self.assertEqual(settings._config_store["XAI_API_KEY"], "file-key")
            with patch.dict(os.environ, {"XAI_API_KEY": "env-key"}):
                settings._apply_env_overrides()
            self.assertEqual(settings._config_store["XAI_API_KEY"], "env-key")
            self.assertEqual(settings._config_store["LLM_GROK_MODEL"], "grok-4")
        finally:
            settings._config_store.clear()
            settings._config_store.update(saved)


class GrokDoctorTests(unittest.TestCase):
    def test_missing_key_warns(self):
        with patch.dict(os.environ, {"DLM_BACKEND": "grok", "XAI_API_KEY": ""}), \
             patch.dict("dlm.settings._config_store", {"XAI_API_KEY": ""}), \
             patch.object(doctor, "check") as report:
            doctor._check_llm()
        label, status, detail, hint = report.call_args.args
        self.assertEqual(label, "Grok")
        self.assertEqual(status, "warn")
        self.assertIn("No API key", detail)
        self.assertIn("XAI_API_KEY", hint)

    def test_reachable_probes_models(self):
        captured = {}

        def fake_urlopen(req, timeout=0):
            captured["url"] = req.full_url
            captured["auth"] = req.get_header("Authorization")
            captured["timeout"] = timeout
            return _Body(b"{}")

        with patch.dict(os.environ, {"DLM_BACKEND": "grok", "XAI_API_KEY": "test-key"}), \
             patch.dict("dlm.settings._config_store", {"LLM_GROK_MODEL": "grok-4.7", "XAI_API_KEY": ""}), \
             patch("urllib.request.urlopen", fake_urlopen), \
             patch.object(doctor, "check") as report:
            doctor._check_llm()
        label, status, detail = report.call_args.args[:3]
        self.assertEqual(label, "Grok")
        self.assertEqual(status, "ok")
        self.assertIn("grok-4.7", detail)
        self.assertEqual(captured["url"], "https://api.x.ai/v1/models")
        self.assertEqual(captured["auth"], "Bearer test-key")
        self.assertEqual(captured["timeout"], 5)
        self.assertNotIn("test-key", detail)

    def test_rejected_key_fails(self):
        def fake_urlopen(req, timeout=0):
            raise urllib.error.HTTPError(
                req.full_url, 401, "Unauthorized", None, io.BytesIO(b"no"),
            )

        with patch.dict(os.environ, {"DLM_BACKEND": "native:grok", "XAI_API_KEY": "test-key"}), \
             patch("urllib.request.urlopen", fake_urlopen), \
             patch.object(doctor, "check") as report:
            doctor._check_llm()
        label, status, detail, hint = report.call_args.args
        self.assertEqual(label, "Grok")
        self.assertEqual(status, "fail")
        self.assertIn("401", detail)
        self.assertIn("XAI_API_KEY", hint)
        self.assertNotIn("test-key", detail)

    def test_unreachable_warns(self):
        def fake_urlopen(req, timeout=0):
            raise urllib.error.URLError("offline")

        with patch.dict(os.environ, {"DLM_BACKEND": "grok", "XAI_API_KEY": "test-key"}), \
             patch("urllib.request.urlopen", fake_urlopen), \
             patch.object(doctor, "check") as report:
            doctor._check_llm()
        label, status, detail = report.call_args.args[:3]
        self.assertEqual(label, "Grok")
        self.assertEqual(status, "warn")
        self.assertIn("Cannot reach", detail)
        self.assertIn(XAI_API_BASE, detail)

    def test_http_form_probe_sends_xai_key(self):
        captured = {}

        def fake_urlopen(req, timeout=0):
            captured["url"] = req.full_url
            captured["auth"] = req.get_header("Authorization")
            return _Body(b"{}")

        with patch.dict(os.environ, {
            "DLM_BACKEND": "http:https://api.x.ai/v1",
            "XAI_API_KEY": "test-key",
            "LLM_API_KEY": "",
        }), patch.object(doctor, "LLM_HTTP_API_KEY", ""), \
           patch.object(doctor, "LLM_HTTP_MODEL", "grok-4.7"), \
           patch("urllib.request.urlopen", fake_urlopen), \
           patch.object(doctor, "check") as report:
            doctor._check_llm()
        self.assertEqual(report.call_args.args[1], "ok")
        self.assertEqual(captured["url"], "https://api.x.ai/v1/models")
        self.assertEqual(captured["auth"], "Bearer test-key")


if __name__ == "__main__":
    unittest.main()
