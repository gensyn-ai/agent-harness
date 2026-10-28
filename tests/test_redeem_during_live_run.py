"""Issue #21: redeem/liquidate work while a live run is in progress. The sidecar already
serializes every wallet write; the harness only refuses a market that is still open for
trading (the only kind a live agent can trade), and the sidecar stop/switch lock holds."""
import pytest

from harness.api.routers import control
from harness.delphi.client import DelphiError
from harness.delphi.mock import MockDelphiClient
from tests.test_stop_path import _seed_running_live_run, ctx  # noqa: F401

MOCK = MockDelphiClient()
MARKET = MOCK.list_markets()[0]


@pytest.fixture
def live(ctx, monkeypatch):  # noqa: F811
    client, db = ctx
    _seed_running_live_run(db)
    assert control._live_active(db)
    calls = []
    monkeypatch.setattr(control.HttpDelphiClient, "redeem",
                        lambda self, m: calls.append("redeem") or MOCK.redeem(m))
    monkeypatch.setattr(control.HttpDelphiClient, "liquidate",
                        lambda self, m, idx: calls.append("liquidate") or MOCK.liquidate(m, idx))
    return client, monkeypatch, calls


def _market_status(monkeypatch, status):
    monkeypatch.setattr(control.HttpDelphiClient, "get_market",
                        lambda self, mid, **k: MARKET.model_copy(update={"status": status}))


def test_redeem_and_liquidate_succeed_while_a_live_run_is_in_progress(live):
    client, monkeypatch, calls = live
    _market_status(monkeypatch, "resolved")
    r = client.post("/api/live/redeem", json={"market_address": MARKET.id})
    assert r.status_code == 200, r.text
    _market_status(monkeypatch, "expired")
    r = client.post("/api/live/liquidate",
                    json={"market_address": MARKET.id, "outcome_indices": [0, 1]})
    assert r.status_code == 200, r.text
    assert calls == ["redeem", "liquidate"]


def test_a_market_live_agents_can_still_trade_is_refused_without_a_tx(live):
    client, monkeypatch, calls = live
    _market_status(monkeypatch, "open")
    r = client.post("/api/live/redeem", json={"market_address": MARKET.id})
    assert r.status_code == 409 and "still open" in r.text
    r = client.post("/api/live/liquidate",
                    json={"market_address": MARKET.id, "outcome_indices": [0]})
    assert r.status_code == 409
    assert calls == []


def test_market_lookup_failure_falls_through_to_the_sidecar(live):
    client, monkeypatch, calls = live

    def _gone(self, mid, **k):
        raise DelphiError("not_found", "market not found", 404)

    monkeypatch.setattr(control.HttpDelphiClient, "get_market", _gone)
    r = client.post("/api/live/redeem", json={"market_address": MARKET.id})
    assert r.status_code == 200, r.text
    assert calls == ["redeem"]


def test_sidecar_stop_is_still_refused_while_live(live):
    client, _, _ = live
    r = client.post("/api/sidecar/stop")
    assert r.status_code == 409 and "live run is in progress" in r.text
