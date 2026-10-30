"""Credentials endpoints (set / status / generate) — offline, via TestClient.

Monkeypatch `credentials.store_path` to tmp so saves are isolated, and clear the managed
env names so a real `.env` can't make the assertions flaky.
"""

import re

import pytest
from fastapi.testclient import TestClient

from harness.api import credentials
from harness.api.app import create_app

DOWN = "http://127.0.0.1:59997"  # nothing listening
VALID_KEY = "0x" + "cd" * 32


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    monkeypatch.setattr(credentials, "store_path", lambda: tmp_path / "data" / "credentials.json")
    for name in credentials.ENV_NAMES:
        monkeypatch.delenv(name, raising=False)


def _client(tmp_path, auth_token=None):
    app = create_app(
        db_path=str(tmp_path / "batch.db"),
        configs_dir=str(tmp_path / "ui"),
        sidecar_base_url=DOWN,
        auth_token=auth_token,
        dist_dir=None,
    )
    return TestClient(app)


def test_set_flips_configured(tmp_path):
    c = _client(tmp_path)
    r = c.post("/api/credentials", json={"testnet_api_key": "tk", "testnet_wallet_key": VALID_KEY})
    assert r.status_code == 200
    assert r.json()["status"]["testnet_configured"] is True
    # A follow-up status call agrees.
    assert c.get("/api/credentials/status").json()["testnet_configured"] is True


def test_response_has_no_secrets(tmp_path):
    c = _client(tmp_path)
    r = c.post("/api/credentials", json={"testnet_api_key": "supersecret", "testnet_wallet_key": VALID_KEY})
    body = r.text
    assert "supersecret" not in body
    assert VALID_KEY not in body


def test_bad_wallet_key_422(tmp_path):
    c = _client(tmp_path)
    r = c.post("/api/credentials", json={"testnet_wallet_key": "0x123"})
    assert r.status_code == 422


def test_auth_required_when_token_set(tmp_path):
    c = _client(tmp_path, auth_token="t")
    assert c.post("/api/credentials", json={"testnet_api_key": "tk"}).status_code == 401
    ok = c.post("/api/credentials", json={"testnet_api_key": "tk"}, headers={"X-Dashboard-Token": "t"})
    assert ok.status_code == 200
    # The status read is unauthenticated (booleans only).
    assert c.get("/api/credentials/status").status_code == 200


def test_generate_wallet_returns_valid_key_and_does_not_persist(tmp_path):
    c = _client(tmp_path)
    r = c.post("/api/credentials/generate-testnet-wallet")
    assert r.status_code == 200
    assert re.fullmatch(r"0x[0-9a-fA-F]{64}", r.json()["wallet_key"])
    assert credentials.read_store() == {}  # generating never writes the store


def test_mainnet_save_does_not_arm_trading(tmp_path):
    c = _client(tmp_path)
    body = c.post("/api/credentials", json={
        "mainnet_api_key": "mk", "mainnet_wallet_key": VALID_KEY,
    }).json()["status"]
    assert body["mainnet_configured"] is True
    assert body["mainnet_allowed"] is False  # creds alone don't arm real money
    armed = c.post("/api/credentials", json={"allow_mainnet": True}).json()["status"]
    assert armed["mainnet_allowed"] is True


def test_test_credentials_probes_provided_key(tmp_path, monkeypatch):
    from harness.delphi.preflight import PreflightOutcome

    seen = {}

    def fake_probe(base, key):
        seen["base"], seen["key"] = base, key
        return PreflightOutcome("ok", "accepted")

    monkeypatch.setattr("harness.delphi.preflight._http_probe", fake_probe)
    c = _client(tmp_path)
    r = c.post("/api/credentials/test", json={"network": "mainnet", "api_key": "typed-key"})
    assert r.status_code == 200
    body = r.json()
    assert body == {"network": "mainnet", "ok": True, "status": "ok", "detail": "accepted"}
    assert seen["key"] == "typed-key"  # tests the value being typed, not env
    assert "api.delphi.fyi" in seen["base"]


def test_test_credentials_invalid_key(tmp_path, monkeypatch):
    from harness.delphi.preflight import PreflightOutcome

    monkeypatch.setattr(
        "harness.delphi.preflight._http_probe",
        lambda b, k: PreflightOutcome("invalid", "the Delphi API rejected the key (403)"),
    )
    c = _client(tmp_path)
    body = c.post("/api/credentials/test", json={"network": "testnet", "api_key": "bad"}).json()
    assert body["ok"] is False and body["status"] == "invalid"


def test_test_credentials_falls_back_to_stored_key(tmp_path, monkeypatch):
    from harness.delphi.preflight import PreflightOutcome

    monkeypatch.setenv("TESTNET_API_KEY", "stored-key")
    seen = {}

    def fake_probe(base, key):
        seen["key"] = key
        return PreflightOutcome("ok", "ok")

    monkeypatch.setattr("harness.delphi.preflight._http_probe", fake_probe)
    c = _client(tmp_path)
    # no api_key in body -> uses the configured/stored one
    c.post("/api/credentials/test", json={"network": "testnet"})
    assert seen["key"] == "stored-key"


def test_test_credentials_not_configured_without_key(tmp_path):
    c = _client(tmp_path)
    body = c.post("/api/credentials/test", json={"network": "testnet"}).json()
    assert body["ok"] is False and body["status"] == "not_configured"


def test_test_credentials_unknown_network_422(tmp_path):
    c = _client(tmp_path)
    assert c.post("/api/credentials/test", json={"network": "devnet"}).status_code == 422


def test_test_openrouter_key(tmp_path, monkeypatch):
    seen = {}

    def fake_check(key, **kw):
        seen["key"] = key
        return ("ok", "OpenRouter accepted the key")

    monkeypatch.setattr("harness.llm.openrouter_client.check_openrouter_key", fake_check)
    c = _client(tmp_path)
    body = c.post("/api/credentials/test", json={"network": "openrouter", "api_key": "sk-or-x"}).json()
    assert body == {"network": "openrouter", "ok": True, "status": "ok",
                    "detail": "OpenRouter accepted the key"}
    assert seen["key"] == "sk-or-x"


def test_test_openrouter_invalid(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "harness.llm.openrouter_client.check_openrouter_key",
        lambda key, **kw: ("invalid", "OpenRouter rejected the key (401)"),
    )
    c = _client(tmp_path)
    body = c.post("/api/credentials/test", json={"network": "openrouter", "api_key": "bad"}).json()
    assert body["ok"] is False and body["status"] == "invalid"


def test_test_openrouter_not_configured(tmp_path):
    c = _client(tmp_path)  # no OPENROUTER_API_KEY in env (cleared by isolate fixture)
    body = c.post("/api/credentials/test", json={"network": "openrouter"}).json()
    assert body["ok"] is False and body["status"] == "not_configured"


def test_check_openrouter_key_probe(monkeypatch):
    from harness.llm import openrouter_client

    class _Resp:
        def __init__(self, code):
            self.status_code = code

    monkeypatch.setattr(openrouter_client.httpx, "get", lambda *a, **k: _Resp(200))
    assert openrouter_client.check_openrouter_key("k")[0] == "ok"
    monkeypatch.setattr(openrouter_client.httpx, "get", lambda *a, **k: _Resp(401))
    assert openrouter_client.check_openrouter_key("k")[0] == "invalid"

    def boom(*a, **k):
        raise openrouter_client.httpx.ConnectError("down")

    monkeypatch.setattr(openrouter_client.httpx, "get", boom)
    assert openrouter_client.check_openrouter_key("k")[0] == "unreachable"


def test_save_direct_provider_keys(tmp_path):
    c = _client(tmp_path)
    r = c.post("/api/credentials", json={"anthropic_api_key": "sk-ant-secret", "openai_api_key": "sk-oa-secret"})
    assert r.status_code == 200
    status = r.json()["status"]
    assert status["anthropic_configured"] is True and status["openai_configured"] is True
    assert status["openrouter_configured"] is False
    assert "sk-ant-secret" not in r.text and "sk-oa-secret" not in r.text


@pytest.mark.parametrize("provider,url,header,value", [
    ("anthropic", "https://api.anthropic.com/v1/models", "x-api-key", "typed"),
    ("openai", "https://api.openai.com/v1/models", "Authorization", "Bearer typed"),
])
def test_test_direct_provider_key(tmp_path, monkeypatch, provider, url, header, value):
    from harness.llm import openrouter_client

    seen = {}

    class _Resp:
        status_code = 200

    def fake_get(u, headers, **kw):
        seen["url"], seen["headers"] = u, headers
        return _Resp()

    monkeypatch.setattr(openrouter_client.httpx, "get", fake_get)
    c = _client(tmp_path)
    body = c.post("/api/credentials/test", json={"network": provider, "api_key": "typed"}).json()
    assert body["network"] == provider and body["ok"] is True and body["status"] == "ok"
    assert seen["url"] == url
    assert seen["headers"][header] == value


def test_test_direct_provider_invalid(tmp_path, monkeypatch):
    from harness.llm import openrouter_client

    class _Resp:
        status_code = 401

    monkeypatch.setattr(openrouter_client.httpx, "get", lambda *a, **k: _Resp())
    c = _client(tmp_path)
    body = c.post("/api/credentials/test", json={"network": "openai", "api_key": "bad"}).json()
    assert body["ok"] is False and body["status"] == "invalid"
    assert body["detail"] == "OpenAI rejected the key (401)"


def test_test_direct_provider_falls_back_to_stored_key(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "stored-key")
    seen = {}

    def fake_check(provider, key, **kw):
        seen["provider"], seen["key"] = provider, key
        return ("ok", "Anthropic accepted the key")

    monkeypatch.setattr("harness.llm.openrouter_client.check_provider_key", fake_check)
    c = _client(tmp_path)
    c.post("/api/credentials/test", json={"network": "anthropic"})
    assert seen == {"provider": "anthropic", "key": "stored-key"}


def test_test_direct_provider_not_configured(tmp_path):
    c = _client(tmp_path)
    body = c.post("/api/credentials/test", json={"network": "anthropic"}).json()
    assert body["ok"] is False and body["status"] == "not_configured"
    assert body["detail"] == "no Anthropic API key to test"


def test_startup_loads_persisted_creds(tmp_path):
    # Persist via the module, then a fresh app's startup load must repopulate the env.
    credentials.save_credentials(testnet_api_key="tk", testnet_wallet_key=VALID_KEY)
    import os
    for name in ("TESTNET_API_KEY", "TESTNET_WALLET_PRIVATE_KEY"):
        os.environ.pop(name, None)
    c = _client(tmp_path)  # create_app() calls load_into_environ()
    assert c.get("/api/credentials/status").json()["testnet_configured"] is True
