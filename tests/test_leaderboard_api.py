"""Leaderboard API (aggregation + read drill-down), offline.

Seeds a DB through the Repository, then drives the leaderboard app with a TestClient: the
leaderboard ranking, per-agent positions, and read drill-down all work.
"""
import textwrap

import pytest
from fastapi.testclient import TestClient

from harness.config import load_config
from harness.leaderboard.app import create_leaderboard_app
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
    # Point the sidecar at a dead port so health probes fail instantly (offline by design).
    return TestClient(create_leaderboard_app(db_path=str(db), sidecar_base_url="http://127.0.0.1:59997"))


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


def test_control_and_competition_routes_are_mounted(client):
    # The leaderboard app is the local-competition host — the control plane + competition
    # gate are served alongside the read surface (guide is dashboard-only and stays absent).
    assert client.get("/api/competition/status").status_code == 200
    assert client.get("/api/archetypes").status_code == 200
    assert client.get("/api/sidecar/status").status_code == 200
    assert client.get("/api/guide/chat").status_code == 404
