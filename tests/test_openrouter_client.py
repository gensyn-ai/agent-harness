import httpx
import openai
import pytest

from harness.llm.base import LLMAuthError, LLMError, LLMRateLimitError
from harness.llm.openrouter_client import DEFAULT_MAX_RETRIES, OpenRouterClient

"""
Offline unit tests for OpenRouterClient's error wrapping: SDK/transport failures must surface
as the provider-agnostic LLMError / LLMAuthError so call sites (e.g. the guide endpoint) can
map them to retryable HTTP statuses instead of leaking a raw SDK exception as a 500.
"""

REQ = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")


def _client(monkeypatch, raises=None, returns=None):
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    c = OpenRouterClient()

    def fake_create(*args, **kwargs):
        if raises is not None:
            raise raises
        return returns

    monkeypatch.setattr(c._client.chat.completions, "create", fake_create)
    return c


def _complete(c):
    return c.complete("sys", "usr", model_identifier="openai/gpt-4o-mini")


def test_auth_error_becomes_llm_auth_error(monkeypatch):
    err = openai.AuthenticationError("bad key", response=httpx.Response(401, request=REQ), body=None)
    c = _client(monkeypatch, raises=err)
    with pytest.raises(LLMAuthError):
        _complete(c)


def test_rate_limit_becomes_llm_rate_limit_error(monkeypatch):
    # A 429 surviving the SDK retries must map to the distinct (still LLMError-subclass) type
    # so continuous agents can treat it as a transient skipped wake.
    err = openai.RateLimitError("slow down", response=httpx.Response(429, request=REQ), body=None)
    c = _client(monkeypatch, raises=err)
    with pytest.raises(LLMRateLimitError):
        _complete(c)
    assert issubclass(LLMRateLimitError, LLMError)


def test_default_max_retries_above_sdk_default(monkeypatch):
    monkeypatch.delenv("OPENROUTER_MAX_RETRIES", raising=False)
    c = _client(monkeypatch)
    assert c._client.max_retries == DEFAULT_MAX_RETRIES


def test_max_retries_env_override(monkeypatch):
    monkeypatch.setenv("OPENROUTER_MAX_RETRIES", "9")
    c = _client(monkeypatch)
    assert c._client.max_retries == 9


def test_max_retries_invalid_env_falls_back(monkeypatch):
    monkeypatch.setenv("OPENROUTER_MAX_RETRIES", "not-a-number")
    c = _client(monkeypatch)
    assert c._client.max_retries == DEFAULT_MAX_RETRIES


def test_transport_error_becomes_llm_error(monkeypatch):
    c = _client(monkeypatch, raises=httpx.ConnectError("connection refused"))
    with pytest.raises(LLMError):
        _complete(c)


def test_auth_error_is_an_llm_error_subclass():
    # Call sites may catch the broad LLMError; auth must still match it.
    assert issubclass(LLMAuthError, LLMError)
