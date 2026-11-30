"""Model selection: GENEDOC_MODEL picks the provider; each provider gets only the settings it understands.

The OpenRouter round trip runs against a mocked chat-completions endpoint: a streamed reasoning delta and a
tool call, then a streamed answer. It checks what we send (tools, reasoning effort, routing, usage) and that
tool calls and text arrive over AG-UI as they do with the offline model.
"""

import json

import pytest
from fastapi.testclient import TestClient

from conftest import needs_hpo

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"


@pytest.fixture
def use_model(monkeypatch):
    from genedoc import config

    def set_model(name: str):
        monkeypatch.setattr(config.settings, "model", name)
    return set_model


@pytest.mark.parametrize("name, expected, provider", [
    ("claude-opus-5-5", "anthropic:claude-opus-5-5", "anthropic"),
    ("anthropic:claude-sonnet-5-5", "anthropic:claude-sonnet-5-5", "anthropic"),
    ("openrouter:anthropic/claude-opus-5.5", "openrouter:anthropic/claude-opus-5.5", "openrouter"),
    ("openrouter:google/gemini-3.8-flash", "openrouter:google/gemini-3.8-flash", "openrouter"),
    ("test", "test", "test"),
])
def test_model_name_and_provider(use_model, name, expected, provider):
    from genedoc.agent import agent
    use_model(name)
    assert agent.model_name() == expected and agent.provider() == provider


def test_anthropic_settings_only_for_anthropic(use_model):
    from genedoc.agent import agent
    use_model("claude-opus-5-5")
    s = agent.model_settings()
    assert s["anthropic_thinking"] == {"type": "adaptive"} and s["max_tokens"] == 32_000
    assert not any(k.startswith("openrouter_") for k in s)

    use_model("openrouter:anthropic/claude-opus-5.5")
    s = agent.model_settings()
    assert not any(k.startswith("anthropic_") for k in s)
    assert s["openrouter_reasoning"] == {"effort": "high"} and s["max_tokens"] == 32_000
    assert s["openrouter_provider"] == {"require_parameters": True, "data_collection": "deny"}
    assert s["openrouter_usage"] == {"include": True}

    use_model("openrouter:google/gemini-3.8-flash")
    assert "max_tokens" not in agent.model_settings()  # model's own default output limit

    use_model("openai:gpt-5.5")
    assert not any(k.startswith(("anthropic_", "openrouter_")) for k in agent.model_settings())


def _sse(*chunks: dict):
    import httpx2
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    return httpx2.Response(200, text=body, headers={"content-type": "text/event-stream"})


def _chunk(delta: dict, finish: str | None = None, usage: dict | None = None) -> dict:
    c = {"id": "gen-1", "object": "chat.completion.chunk", "created": 1, "model": "anthropic/claude-opus-5.5",
         "provider": "Anthropic", "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
    if usage:
        c["usage"] = usage
    return c


@needs_hpo
def test_agui_run_through_openrouter(use_model, monkeypatch):
    from pydantic_ai.models.openrouter import OpenRouterModel
    from pydantic_ai.providers.openrouter import OpenRouterProvider
    import genedoc.main

    use_model("openrouter:anthropic/claude-opus-5.5")
    sent = []

    def completions(request):
        body = json.loads(request.content)
        sent.append(body)
        usage = {"prompt_tokens": 1000, "completion_tokens": 50, "total_tokens": 1050, "cost": 0.0123}
        if len(sent) == 1:
            return _sse(
                _chunk({"role": "assistant", "content": "", "reasoning": "Erst den Fall lesen."}),
                _chunk({"tool_calls": [{"index": 0, "id": "call_1", "type": "function",
                                        "function": {"name": "get_case", "arguments": "{}"}}]}),
                _chunk({}, "tool_calls", usage))
        return _sse(_chunk({"role": "assistant", "content": "Fall gelesen."}), _chunk({}, "stop", usage))

    def mocked(request):
        assert str(request.url) == OPENROUTER_URL
        assert request.headers["authorization"] == "Bearer sk-or-test-not-a-real-key"
        return completions(request)

    # The OpenAI SDK sends through httpx2, which respx does not patch: hand the provider a mocked client.
    import httpx2
    http = httpx2.AsyncClient(transport=httpx2.MockTransport(mocked))
    monkeypatch.setattr(genedoc.main, "model", lambda: OpenRouterModel(
        "anthropic/claude-opus-5.5", provider=OpenRouterProvider(api_key="sk-or-test-not-a-real-key", http_client=http)))
    app = genedoc.main.app
    with TestClient(app) as client:
        cid = client.post("/api/cases", json={"title": "or", "clinical_text": "Steatorrhoe"}).json()["id"]
        body = {"threadId": "t1", "runId": "r1", "state": {}, "tools": [], "context": [], "forwardedProps": {},
                "messages": [{"id": "m1", "role": "user", "content": "Fall ansehen"}]}
        with client.stream("POST", f"/api/agent/{cid}", json=body, headers={"Accept": "text/event-stream"}) as r:
            assert r.status_code == 200
            events = [json.loads(line[6:]) for line in r.iter_lines() if line.startswith("data: ")]

    types = [e["type"] for e in events]
    assert types[0] == "RUN_STARTED" and types[-1] == "RUN_FINISHED", events
    assert "TOOL_CALL_START" in types and "TOOL_CALL_RESULT" in types and "TEXT_MESSAGE_CONTENT" in types
    assert any(e["type"].startswith(("REASONING", "THINKING")) for e in events)

    first = sent[0]
    assert first["model"] == "anthropic/claude-opus-5.5" and first["stream"] is True
    assert first["reasoning"] == {"effort": "high"} and first["usage"] == {"include": True}
    assert first["provider"] == {"require_parameters": True, "data_collection": "deny"}
    assert {t["function"]["name"] for t in first["tools"]} >= {"get_case", "propose_hpo_terms", "save_candidates"}
    # Second request carries the tool result back.
    assert any(m.get("role") == "tool" and m.get("tool_call_id") == "call_1" for m in sent[1]["messages"])
