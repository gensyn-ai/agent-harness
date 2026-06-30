from fastapi.testclient import TestClient

from harness.api.app import create_app
from harness.api.deps import get_llm_client
from harness.llm.base import CompletionResult, LLMAuthError, LLMError
from harness.llm.mock import MockLLMClient


class _RaisingLLM:
    """An LLMClient whose complete() always raises — to exercise the guide's error mapping."""

    def __init__(self, exc: Exception):
        self._exc = exc

    def complete(self, *args, **kwargs) -> CompletionResult:
        raise self._exc

"""
Offline tests for the in-dashboard guide assistant. The LLM dependency is overridden with
MockLLMClient (no network, no key) except where we assert the missing-key 503 path.
"""

DOWN_SIDECAR = "http://127.0.0.1:59999"


def _app(tmp_path, *, auth_token=None):
    return create_app(
        db_path=str(tmp_path / "batch.db"),
        configs_dir=str(tmp_path / "ui"),
        sidecar_base_url=DOWN_SIDECAR,
        auth_token=auth_token,
        dist_dir=None,
    )


def test_guide_chat_returns_reply(tmp_path):
    app = _app(tmp_path)
    mock = MockLLMClient(responses=["Open Configure & Launch to start a run."])
    app.dependency_overrides[get_llm_client] = lambda: mock
    client = TestClient(app)

    r = client.post("/api/guide/chat", json={"messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 200, r.text
    assert r.json()["reply"] == "Open Configure & Launch to start a run."


def test_guide_system_prompt_carries_grounding_and_persona(tmp_path):
    app = _app(tmp_path)
    mock = MockLLMClient(responses=["ok"])
    app.dependency_overrides[get_llm_client] = lambda: mock
    client = TestClient(app)

    client.post("/api/guide/chat", json={"messages": [{"role": "user", "content": "hi"}]})
    system, _user = mock.calls[-1]
    assert "Delphi Agent Dashboard" in system   # the curated grounding doc is included
    assert "cannot click" in system             # the can't-act persona rule is included


def test_guide_flattens_history_and_page(tmp_path):
    app = _app(tmp_path)
    mock = MockLLMClient(responses=["sure"])
    app.dependency_overrides[get_llm_client] = lambda: mock
    client = TestClient(app)

    payload = {
        "messages": [
            {"role": "user", "content": "What is P&L?"},
            {"role": "assistant", "content": "Profit and loss."},
            {"role": "user", "content": "And drawdown?"},
        ],
        "page": "/live",
    }
    r = client.post("/api/guide/chat", json=payload)
    assert r.status_code == 200, r.text
    _system, user = mock.calls[-1]
    assert "currently on the Live page" in user   # "/live" mapped to the page name
    assert "Conversation so far:" in user
    assert "What is P&L?" in user                 # earlier turn preserved
    assert "And drawdown?" in user                # latest turn preserved
    assert user.rstrip().endswith("Assistant:")   # role cue for the model


def test_guide_rejects_empty_or_non_user_tail(tmp_path):
    app = _app(tmp_path)
    app.dependency_overrides[get_llm_client] = lambda: MockLLMClient(responses=["x"])
    client = TestClient(app)

    assert client.post("/api/guide/chat", json={"messages": []}).status_code == 400
    bad = {"messages": [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "yo"}]}
    assert client.post("/api/guide/chat", json=bad).status_code == 400


def test_guide_auth_enforced_when_token_configured(tmp_path):
    app = _app(tmp_path, auth_token="secret")
    app.dependency_overrides[get_llm_client] = lambda: MockLLMClient(responses=["hello"])
    client = TestClient(app)
    body = {"messages": [{"role": "user", "content": "hi"}]}

    assert client.post("/api/guide/chat", json=body).status_code == 401
    ok = client.post("/api/guide/chat", json=body, headers={"X-Dashboard-Token": "secret"})
    assert ok.status_code == 200
    assert ok.json()["reply"] == "hello"


def test_guide_502_on_transient_llm_error(tmp_path):
    # A transient upstream failure must surface as a retryable 502 (not a bare 500), so the
    # UI keeps its inline error + Retry path — matching the report where a retry worked.
    app = _app(tmp_path)
    app.dependency_overrides[get_llm_client] = lambda: _RaisingLLM(LLMError("upstream 503"))
    client = TestClient(app)

    r = client.post("/api/guide/chat", json={"messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 502, r.text


def test_guide_503_on_auth_error(tmp_path):
    # A rejected key is not retryable -> 503 so the UI disables the guide for the session.
    app = _app(tmp_path)
    app.dependency_overrides[get_llm_client] = lambda: _RaisingLLM(LLMAuthError("bad key"))
    client = TestClient(app)

    r = client.post("/api/guide/chat", json={"messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 503, r.text


def test_guide_503_when_no_api_key(tmp_path, monkeypatch):
    # No dependency override: the real get_llm_client runs and must 503 when unconfigured.
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    app = _app(tmp_path)
    client = TestClient(app)

    r = client.post("/api/guide/chat", json={"messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 503, r.text
