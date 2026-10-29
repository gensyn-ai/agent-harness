import httpx
import openai
import pytest
from types import SimpleNamespace

from pydantic import ValidationError

from harness.config import ModelCfg
from harness.llm.base import LLMAuthError
from harness.llm.openrouter_client import client_for

"""
#43: a run's `model.provider` picks OpenRouter (default, unchanged) or a direct Anthropic/OpenAI
endpoint with the user's own key. Offline: the SDK's create() is monkeypatched.
"""

KEY = "sk-ant-secret-0123456789abcd"


def _resp():
    msg = SimpleNamespace(content='{"action":"hold"}', model_dump=lambda: {}, model_extra={},
                          annotations=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=None, model="m")


def _capture(monkeypatch, c, raises=None):
    seen = {}

    def fake_create(**kwargs):
        seen.update(kwargs)
        if raises is not None:
            raise raises
        return _resp()

    monkeypatch.setattr(c._client.chat.completions, "create", fake_create)
    return seen


def test_openrouter_stays_the_default():
    cfg = ModelCfg()
    assert cfg.provider == "openrouter"
    assert cfg.api_key_env == "OPENROUTER_API_KEY"
    assert cfg.resolve_model_identifier({"OPENROUTER_MODEL": "x/y"}) == "x/y"


@pytest.mark.parametrize("provider,env", [("anthropic", "ANTHROPIC_API_KEY"), ("openai", "OPENAI_API_KEY")])
def test_direct_provider_reads_its_own_key(provider, env):
    assert ModelCfg(provider=provider, model_identifier="m").api_key_env == env
    # A custom env var name in the YAML is respected.
    assert ModelCfg(provider=provider, model_identifier="m", api_key_env="MY_KEY").api_key_env == "MY_KEY"


def test_direct_provider_never_falls_back_to_openrouter_model():
    # OPENROUTER_MODEL is an OpenRouter id: a direct provider must name its model.
    with pytest.raises(ValidationError):
        ModelCfg(provider="anthropic")


def test_anthropic_client_hits_anthropic_without_openrouter_extras(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    c = client_for(ModelCfg(provider="anthropic", model_identifier="anthropic/claude-sonnet-4-5"))
    assert str(c._client.base_url).startswith("https://api.anthropic.com/v1")
    seen = _capture(monkeypatch, c)
    out = c.complete("s", "u", model_identifier="anthropic/claude-sonnet-4-5", web_search=True)
    assert seen["model"] == "claude-sonnet-4-5"      # OpenRouter-style prefix stripped
    assert seen["extra_body"] is None                 # no provider pin, no openrouter:web_search
    assert out.usage["web_search_unsupported"] is True


def test_openai_client_hits_openai(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    c = client_for(ModelCfg(provider="openai", model_identifier="gpt-4o"))
    assert str(c._client.base_url).startswith("https://api.openai.com/v1")
    seen = _capture(monkeypatch, c)
    c.complete("s", "u", model_identifier="gpt-4o")
    assert seen["model"] == "gpt-4o"


def test_openrouter_client_unchanged(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    c = client_for(ModelCfg(model_identifier="anthropic/claude-sonnet-4.5"))
    assert str(c._client.base_url).startswith("https://openrouter.ai/api/v1")
    seen = _capture(monkeypatch, c)
    c.complete("s", "u", model_identifier="anthropic/claude-sonnet-4.5", web_search=True)
    assert seen["model"] == "anthropic/claude-sonnet-4.5"
    assert seen["extra_body"]["provider"]["only"] == ["anthropic"]
    assert seen["extra_body"]["tools"][0]["type"] == "openrouter:web_search"


def test_api_key_is_redacted_from_errors(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    c = client_for(ModelCfg(provider="openai", model_identifier="gpt-4o"))
    req = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
    err = openai.AuthenticationError(f"Incorrect API key provided: {KEY}",
                                     response=httpx.Response(401, request=req), body=None)
    _capture(monkeypatch, c, raises=err)
    with pytest.raises(LLMAuthError) as e:
        c.complete("s", "u", model_identifier="gpt-4o")
    assert KEY not in str(e.value)
