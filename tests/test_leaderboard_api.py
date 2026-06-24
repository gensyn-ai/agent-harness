"""Public leaderboard API + read-only-by-construction posture, offline.

Seeds a DB through the Repository, then drives the dedicated public app with a
TestClient: the leaderboard + read drill-down work; control/live paths are 404
(never mounted), proving the read-only posture without a PUBLIC_READONLY flag.
"""
import textwrap

import pytest
from fastapi.testclient import TestClient

from harness.config import load_config
from harness.leaderboard.app import create_public_app
from harness.store.repository import Repository

MINIMAL = """
agent: {{name: {name}}}
mode: paper
model: {{model_identifier: {model}}}
scaffold: {{archetype: single_market_analyst}}
risk: {{max_trade_usdc: 5, max_position_per_market_usdc: 20, starting_capital_usdc: 10000}}
display: {{label: {label}}}
"""


def _seed(db_path):
    repo = Repository.from_sqlite(db_path)

    def _agent(name, model, label, end_value):
        p = db_path.parent / f"{name}.yaml"
        p.write_text(textwrap.dedent(MINIMAL.format(name=name, model=model, label=label)))
        cfg = load_config(p)
        run_id = repo.start_run(cfg, model, starting_capital_usdc=10_000.0)
        repo.write_step(run_id, step_idx=0, action_type="hold")
        # two snapshots: flat start, then end_value (drives current value + pct)
        repo.write_equity_snapshot(
            run_id, portfolio_value_usdc=10_000.0, cash_usdc=10_000.0,
            positions_value_usdc=0.0, realized_pnl_usdc=0.0, unrealized_pnl_usdc=0.0,
        )
        repo.write_equity_snapshot(
            run_id, portfolio_value_usdc=end_value, cash_usdc=end_value,
            positions_value_usdc=0.0, realized_pnl_usdc=end_value - 10_000.0,
            unrealized_pnl_usdc=0.0,
        )
        return run_id

    alpha = _agent("alpha", "anthropic/claude-opus-4-8", "Alpha", 11_000.0)   # +10%
    beta = _agent("beta", "openai/gpt-5.5", "Beta", 9_000.0)                  # -10%
    return alpha, beta


@pytest.fixture()
def client(tmp_path):
    db = tmp_path / "lb.db"
    _seed(db)
    return TestClient(create_public_app(db_path=str(db)))


def test_leaderboard_ranks_by_pct_return(client):
    rows = client.get("/api/leaderboard").json()
    assert [r["agent_name"] for r in rows] == ["alpha", "beta"]   # +10% before -10%
    assert rows[0]["rank"] == 1 and rows[1]["rank"] == 2
    assert rows[0]["current_value_usdc"] == 11_000.0
    assert rows[0]["pct_return"] == 10.0
    assert rows[1]["pct_return"] == -10.0
    # display fallbacks + avatar mapping from the model id
    assert rows[0]["display"]["label"] == "Alpha"
    assert rows[0]["display"]["avatar"] == "anthropic"
    assert rows[1]["display"]["avatar"] == "openai"
    # series present (two points each)
    assert len(rows[0]["series"]) == 2
    # address hidden by default (no display.show_address opt-in)
    assert rows[0]["wallet_address"] is None


def test_agent_positions_endpoint(client):
    r = client.get("/api/agents/alpha/positions")
    assert r.status_code == 200
    assert isinstance(r.json(), list)
    assert client.get("/api/agents/nobody/positions").status_code == 404


def test_read_drilldown_is_available(client):
    rows = client.get("/api/leaderboard").json()
    run_id = rows[0]["run_id"]
    assert client.get(f"/api/runs/{run_id}").status_code == 200
    assert client.get(f"/api/runs/{run_id}/metrics").status_code == 200


def test_control_and_live_routes_are_not_mounted(client):
    # The public app never mounts these — they must be real 404s, not the SPA shell.
    for path in ("/api/live/wallet", "/api/jobs", "/api/sidecar/status", "/api/guide/chat"):
        assert client.get(path).status_code == 404, path
    # Control write endpoints are never mounted: no POST handler exists, so they can't
    # execute. (404 with no SPA; 405 when the SPA's GET catch-all matches the path —
    # either way the control action is not served.)
    assert client.post("/api/sidecar/start", json={}).status_code in (404, 405)
    assert client.post("/api/configs/validate", json={}).status_code in (404, 405)
