"""Boundary DTO + mock tests."""

import httpx
import pytest

from harness.delphi.client import DelphiClientProtocol, DelphiError, HttpDelphiClient, Market
from harness.delphi.mock import MockDelphiClient


def _resp(status: int, body: bytes, content_type: str = "application/json") -> httpx.Response:
    req = httpx.Request("GET", "http://127.0.0.1:8787/markets")
    return httpx.Response(status, headers={"content-type": content_type}, content=body, request=req)


def test_handle_success_with_non_json_body_raises_delphi_error():
    """A 2xx whose body isn't valid JSON must surface an attributable DelphiError, not let a
    raw json.JSONDecodeError escape and crash the run (regression: a blank/truncated sidecar
    body produced 'JSONDecodeError: Expecting value: line N column 1')."""
    client = HttpDelphiClient(base_url="http://127.0.0.1:9")
    blank = ("\n" * 164 + " ").encode()  # whitespace-only -> the bug's exact decode error
    with pytest.raises(DelphiError) as ei:
        client._handle(_resp(200, blank))
    assert ei.value.code == "bad_response"
    assert ei.value.status == 200
    assert "/markets" in ei.value.message

    with pytest.raises(DelphiError):  # truncated JSON, same path
        client._handle(_resp(200, b'{"markets": [{"id": "0x1"},'))


def test_handle_success_and_error_branches_unchanged():
    client = HttpDelphiClient(base_url="http://127.0.0.1:9")
    assert client._handle(_resp(200, b'{"ok": true}')) == {"ok": True}

    with pytest.raises(DelphiError) as ei:  # structured sidecar error
        client._handle(_resp(400, b'{"error":{"code":"MarketNotOpen","message":"closed"}}'))
    assert ei.value.code == "MarketNotOpen"

    with pytest.raises(DelphiError) as ei:  # non-JSON error body
        client._handle(_resp(500, b"<html>boom</html>", content_type="text/html"))
    assert ei.value.code == "http_error"


def test_market_from_raw_extracts_metadata():
    raw = {
        "id": "0xabc",
        "status": "open",
        "category": "crypto",
        "metadata": {
            "question": "Will it rain?",
            "outcomes": ["Yes", "No"],
            "model": {"prompt_context": "weather"},
        },
        "spotPrices": [0.3, 0.7],
        "spotImpliedProbabilities": [0.3, 0.7],
        "winningOutcomeIdx": None,
        "verifiable": False,
        "marketUrl": "https://x",
    }
    m = Market.from_raw(raw)
    assert m.id == "0xabc"
    assert m.question == "Will it rain?"
    assert m.outcomes == ["Yes", "No"]
    assert m.spot_prices == [0.3, 0.7]
    assert m.prompt_context == "weather"
    assert m.winning_outcome_idx is None


def test_mock_conforms_to_protocol():
    client: DelphiClientProtocol = MockDelphiClient()
    h = client.health()
    assert h.ok and h.token_decimals == 6
    markets = client.list_markets(limit=5)
    assert len(markets) >= 1
    q = client.quote_buy(markets[0].id, 0, shares=10.0)
    # cost = 10 shares * 0.40 price
    assert abs(q.tokens_usdc - 4.0) < 1e-9
    assert q.side == "buy"


def test_mock_redeem_and_liquidate_conform():
    client: DelphiClientProtocol = MockDelphiClient()
    mid = client.list_markets()[0].id

    r = client.redeem(mid)
    assert r.transaction_hash.startswith("0x")
    assert r.market_address == mid
    assert r.tokens_out_usdc > 0 and r.token_decimals == 6

    liq = client.liquidate(mid, [0, 1])
    assert liq.transaction_hash.startswith("0x")
    assert liq.outcome_indices == [0, 1]
    assert len(liq.shares_in) == 2 and len(liq.shares_in_raw) == 2
    assert liq.total_tokens_out_usdc > 0


def test_mock_subgraph_trades_conforms():
    client: DelphiClientProtocol = MockDelphiClient()
    trades = client.subgraph_trades("0xabc", first=10)
    assert len(trades) == 2
    assert {t.side for t in trades} == {"buy", "sell"}
    assert trades[0].timestamp >= trades[1].timestamp  # newest first
    assert trades[0].tx_hash.startswith("0x") and trades[0].tokens_usdc > 0
    # paging
    assert len(client.subgraph_trades("0xabc", first=1)) == 1
    assert len(client.subgraph_trades("0xabc", first=10, skip=2)) == 0


def test_mock_quote_sell_has_spread():
    client = MockDelphiClient()
    mid = client.list_markets()[0].id
    buy = client.quote_buy(mid, 0, 10.0)
    sell = client.quote_sell(mid, 0, 10.0)
    assert sell.tokens_usdc < buy.tokens_usdc  # sell side is worse (spread)


def test_mock_list_markets_honors_status_and_verifiable():
    markets = [
        Market(id="0xopen", status="open", verifiable=False, outcomes=["Yes", "No"]),
        Market(id="0xclosed", status="closed", verifiable=False, outcomes=["Yes", "No"]),
        Market(id="0xveri", status="open", verifiable=True, outcomes=["Yes", "No"]),
    ]
    client = MockDelphiClient(markets=markets)
    open_ids = {m.id for m in client.list_markets(status="open")}
    assert open_ids == {"0xopen", "0xveri"}  # the closed one is filtered out
    non_verifiable = {m.id for m in client.list_markets(status="open", verifiable=False)}
    assert non_verifiable == {"0xopen"}  # status AND verifiable both applied


def test_http_list_markets_passes_order_by_and_skip(monkeypatch):
    client = HttpDelphiClient(base_url="http://127.0.0.1:9")
    captured: dict = {}

    def fake_get(path, params=None):
        captured["path"] = path
        captured["params"] = params
        return {"markets": []}

    monkeypatch.setattr(client, "_get", fake_get)
    client.list_markets(
        status="open",
        category="crypto",
        limit=20,
        skip=40,
        order_by="created",
        with_prices=True,
    )
    assert captured["path"] == "/markets"
    assert captured["params"]["orderBy"] == "created"
    assert captured["params"]["skip"] == 40
    assert captured["params"]["limit"] == 20
    assert captured["params"]["category"] == "crypto"
    assert captured["params"]["prices"] == "1"


def test_http_list_markets_omits_closes_soon_order_by(monkeypatch):
    """closes_soon is harness-side; must not be forwarded as SDK orderBy."""
    client = HttpDelphiClient(base_url="http://127.0.0.1:9")
    captured: dict = {}

    def fake_get(path, params=None):
        captured["params"] = params
        return {"markets": []}

    monkeypatch.setattr(client, "_get", fake_get)
    client.list_markets(order_by="closes_soon")
    assert "orderBy" not in captured["params"]
