"""Regression tests for replacing Phi-3 with Qwen3 as the active Ollama fallback."""
from __future__ import annotations

import json
import logging
from unittest.mock import MagicMock, patch

from backend.app.ai.providers import (
    AIProviderError,
    FallbackRouter,
    GeminiProvider,
    OllamaProvider,
    OpenAIProvider,
    build_fallback_chain,
)


def test_qwen3_is_default_ollama_model_and_configurable(monkeypatch):
    monkeypatch.delenv("OLLAMA_MODEL", raising=False)
    assert OllamaProvider.DEFAULT_MODEL == "qwen3:4b-q4_K_M"
    provider = OllamaProvider()
    assert provider.model_name == "qwen3:4b-q4_K_M"

    monkeypatch.setenv("OLLAMA_MODEL", "qwen3:8b")
    custom = OllamaProvider()
    assert custom.model_name == "qwen3:8b"


def test_ollama_provider_sets_think_false_for_qwen3():
    provider = OllamaProvider(model_name="qwen3:4b-q4_K_M")
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "response": json.dumps({"narrative_text": "Lantern light flickers across the mist."}),
        "eval_count": 24,
    }

    captured_payload = {}

    class DummyClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def post(self, url, json=None):
            captured_payload.update(json or {})
            return mock_resp

    with patch("backend.app.ai.providers.httpx.Client", DummyClient):
        text, tokens = provider.generate("Describe the shrine.")

    assert "Lantern light" in text
    assert tokens == 24
    assert captured_payload["model"] == "qwen3:4b-q4_K_M"
    assert captured_payload.get("think") is False
    assert provider.last_response_metadata["request_attempted"] is True


def test_fallback_chain_routes_gemini_to_openai_to_qwen3(monkeypatch, caplog):
    monkeypatch.setenv("GEMINI_API_KEY", "test-gem")
    monkeypatch.setenv("OPENAI_API_KEY", "test-oai")
    monkeypatch.setenv("OLLAMA_MODEL", "qwen3:4b-q4_K_M")
    monkeypatch.setenv("AI_FALLBACK_PROVIDERS", "gemini,openai,ollama")

    with patch("backend.app.ai.providers._is_ollama_reachable", return_value=True):
        chain = build_fallback_chain(task_type="narrative")

    assert len(chain) == 3
    assert isinstance(chain[0], GeminiProvider)
    assert isinstance(chain[1], OpenAIProvider)
    assert isinstance(chain[2], OllamaProvider)
    assert chain[2].model_name == "qwen3:4b-q4_K_M"

    chain[0].generate = MagicMock(side_effect=AIProviderError("Gemini 503"))
    chain[1].generate = MagicMock(side_effect=AIProviderError("OpenAI 429"))
    chain[2].generate = MagicMock(return_value=('{"narrative_text": "Qwen3 continuation"}', 32))

    router = FallbackRouter(providers=chain, total_deadline_seconds=10.0)
    with caplog.at_level(logging.INFO):
        out, tokens = router.generate("Continue the scene")

    assert "Qwen3 continuation" in out
    assert tokens == 32
    assert any("OllamaProvider" in rec.message and "qwen3:4b-q4_K_M" in rec.message for rec in caplog.records)


def test_fallback_chain_respects_provider_allowlist(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-gem")
    monkeypatch.setenv("OPENAI_API_KEY", "test-oai")
    monkeypatch.setenv("OLLAMA_MODEL", "qwen3:4b-q4_K_M")
    monkeypatch.setenv("AI_FALLBACK_PROVIDERS", "ollama")

    with patch("backend.app.ai.providers._is_ollama_reachable", return_value=True):
        chain = build_fallback_chain()

    assert len(chain) == 1
    assert isinstance(chain[0], OllamaProvider)


def test_image_generation_never_routes_to_ollama(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("OLLAMA_MODEL", "qwen3:4b-q4_K_M")

    from backend.app.services.image_generation_service import generate_scene_image

    with patch("backend.app.ai.providers.OllamaProvider.generate") as mock_ollama:
        resp = generate_scene_image(location="Misty Shrine", genre="Mystery")

    mock_ollama.assert_not_called()
    assert resp.image_status == "fallback"


def test_ollama_latency_defaults_and_client_pooling():
    from backend.app.ai.providers import _get_shared_ollama_client

    assert OllamaProvider.DEFAULT_NUM_CTX == 2048
    assert OllamaProvider.DEFAULT_NUM_PREDICT == 384
    assert 1 <= OllamaProvider.DEFAULT_NUM_THREAD <= 6
    c1 = _get_shared_ollama_client()
    c2 = _get_shared_ollama_client()
    assert c1 is not None
    assert c1 is c2


def test_ollama_narrative_timeout_and_router_deadline_support_slow_local_generation(monkeypatch):
    from backend.app.ai.providers import get_default_provider

    monkeypatch.setenv("GEMINI_API_KEY", "test-gem")
    monkeypatch.setenv("OPENAI_API_KEY", "test-oai")
    monkeypatch.setenv("OLLAMA_MODEL", "qwen3:4b-q4_K_M")
    monkeypatch.setenv("AI_FALLBACK_PROVIDERS", "gemini,openai,ollama")
    monkeypatch.delenv("OLLAMA_TIMEOUT", raising=False)

    assert OllamaProvider.DEFAULT_TIMEOUT >= 200.0

    with patch("backend.app.ai.providers._is_ollama_reachable", return_value=True):
        router = get_default_provider(task_type="narrative")

    assert isinstance(router, FallbackRouter)
    assert router.total_deadline_seconds is not None
    assert router.total_deadline_seconds >= 220.0
    ollama_providers = [p for p in router.providers if isinstance(p, OllamaProvider)]
    assert len(ollama_providers) == 1
    assert ollama_providers[0].timeout >= 200.0


def test_ollama_probe_recovers_after_brief_failure_ttl(monkeypatch):
    from backend.app.ai import providers as prov

    prov._OLLAMA_PROBE_CACHE.clear()
    calls = {"count": 0}

    class FakeResp:
        def __init__(self, status_code: int) -> None:
            self.status_code = status_code

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url):
            calls["count"] += 1
            if calls["count"] == 1:
                raise RuntimeError("Ollama still starting")
            return FakeResp(200)

    t = {"now": 100.0}
    monkeypatch.setattr(prov.httpx, "Client", FakeClient)
    monkeypatch.setattr(prov.time, "monotonic", lambda: t["now"])

    assert prov._is_ollama_reachable("http://127.0.0.1:11434") is False
    # After 2.5s (> 2.0s fail TTL), probe should retry instead of staying cached for 20s
    t["now"] = 102.5
    assert prov._is_ollama_reachable("http://127.0.0.1:11434") is True
    assert calls["count"] == 2
