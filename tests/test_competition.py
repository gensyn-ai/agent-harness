"""Local-competition control plane — offline, no real processes or sidecar.

Drives the leaderboard app via TestClient. Daemon spawning is faked with an in-memory PID-file
lifecycle (real `daemon.write_pid`/`read_pid`, no `subprocess`), and `sidecar.is_healthy` is
pinned True, so launch/stop/status exercise the whole flow without touching the network.
"""

import pytest
from fastapi.testclient import TestClient

from harness import daemon
from harness.api import credentials, sidecar
from harness.config import HarnessConfig, load_config
from harness.delphi.client import Health
from harness.leaderboard import competition_router, fleet
from harness.leaderboard.app import create_leaderboard_app
from harness.store.repository import Repository

VALID_KEY = "0x" + "ab" * 32
DOWN = "http://127.0.0.1:59997"


def _health(token=20000.0, eth=1.0, network="testnet"):
    return Health(
        ok=True, network=network, wallet_address="0xwallet",
        eth=eth, token=token, token_decimals=6,
    )


def _cfg(name, model="anthropic/claude-opus-4-8", mode="paper", network="testnet"):
    return {
        "agent": {"name": name},
        "network": network,
        "mode": mode,
        "model": {"model_identifier": model},
        "scaffold": {"archetype": "single_market_analyst"},
        "risk": {
            "max_trade_usdc": 5,
            "max_position_per_market_usdc": 20,
            "starting_capital_usdc": 10000,
        },
    }


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    # Credentials store + managed env isolated from the real .env.
    monkeypatch.setattr(credentials, "store_path", lambda: tmp_path / "data" / "credentials.json")
    for name in credentials.ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("DASHBOARD_TOKEN", raising=False)
    # No wallet manifest in the way (default single-sidecar path).
    monkeypatch.delenv("WALLET_MANIFEST", raising=False)
    # Sidecar always "up" so launch doesn't try to spawn node.
    monkeypatch.setattr(sidecar, "is_healthy", lambda base_url: True)

    # Fake the daemon layer: a PID file IS the "running" record (no real process).
    def fake_start(argv, *, pid_file, log_file, label=""):
        daemon.write_pid(pid_file, 424242)
        return 424242

    def fake_stop(pid_file):
        pid = daemon.read_pid(pid_file)
        if pid is None:
            return False, None
        daemon._unlink(pid_file)
        return True, pid

    def fake_status(pid_file):
        pid = daemon.read_pid(pid_file)
        return (pid is not None, pid)

    monkeypatch.setattr(daemon, "start", fake_start)
    monkeypatch.setattr(daemon, "stop", fake_stop)
    monkeypatch.setattr(daemon, "status", fake_status)


@pytest.fixture()
def client(tmp_path):
    app = create_leaderboard_app(
        db_path=str(tmp_path / "leaderboard.db"),
        configs_dir=str(tmp_path / "roster"),
        sidecar_base_url=DOWN,
        dist_dir=None,
    )
    return TestClient(app)


def test_status_starts_in_setup(client):
    r = client.get("/api/competition/status")
    assert r.status_code == 200
    s = r.json()
    assert s["credentials_configured"] is False
    assert s["roster_exists"] is False
    assert s["agents"] == []


def test_credentials_flip_then_launch_and_stop(client, tmp_path):
    # 1. Configure credentials (openrouter + testnet) -> gate opens.
    r = client.post(
        "/api/credentials",
        json={"openrouter_api_key": "or-key", "testnet_api_key": "tk", "testnet_wallet_key": VALID_KEY},
    )
    assert r.status_code == 200
    assert client.get("/api/competition/status").json()["credentials_configured"] is True

    # 2. Launch a 2-agent paper roster.
    r = client.post(
        "/api/competition/launch",
        json={"agents": [_cfg("alpha"), _cfg("beta", model="openai/gpt-5.5")]},
    )
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["roster_exists"] is True
    assert s["settle_mark_running"] is True
    by_name = {a["name"]: a for a in s["agents"]}
    assert by_name["alpha"]["running"] is True
    assert by_name["beta"]["running"] is True

    # Roster persisted as YAML (so a serve restart resumes, not orphans), with the
    # fleet-level network + starting capital stamped onto every agent.
    alpha_path = fleet.config_path(str(tmp_path / "roster"), "alpha")
    assert alpha_path.is_file()
    saved = load_config(alpha_path)
    assert saved.network == "testnet"
    assert saved.risk.starting_capital_usdc == 10000

    # 3. Stop one agent.
    r = client.post("/api/competition/agents/alpha/stop")
    assert r.status_code == 200
    by_name = {a["name"]: a for a in r.json()["agents"]}
    assert by_name["alpha"]["running"] is False
    assert by_name["beta"]["running"] is True

    # 4. Restart it.
    r = client.post("/api/competition/agents/alpha/start")
    assert {a["name"]: a["running"] for a in r.json()["agents"]}["alpha"] is True

    # 5. Stop everything.
    r = client.post("/api/competition/stop")
    s = r.json()
    assert all(a["running"] is False for a in s["agents"])
    assert s["settle_mark_running"] is False
    # Roster files remain -> a relaunch detects an existing competition and skips setup.
    assert s["roster_exists"] is True


def test_launch_stamps_duration_days_on_every_agent(client, tmp_path, monkeypatch):
    # Agents send max_cycles: null and no max_runtime_seconds, like the roster builder.
    monkeypatch.delenv("HARNESS_ALLOW_INDEFINITE", raising=False)
    agents = [_cfg("alpha"), _cfg("beta")]
    for a in agents:
        a["watch"] = {"max_cycles": None}
    r = client.post("/api/competition/launch", json={"agents": agents, "duration_days": 60})
    assert r.status_code == 200, r.text
    for name in ("alpha", "beta"):
        saved = load_config(fleet.config_path(str(tmp_path / "roster"), name))
        assert saved.watch.max_runtime_seconds == 60 * 86400
        assert saved.watch.max_cycles == 60 * 96


def test_launch_defaults_to_3_days(client, tmp_path, monkeypatch):
    monkeypatch.delenv("HARNESS_ALLOW_INDEFINITE", raising=False)
    r = client.post("/api/competition/launch", json={"agents": [_cfg("alpha")]})
    assert r.status_code == 200, r.text
    saved = load_config(fleet.config_path(str(tmp_path / "roster"), "alpha"))
    assert (saved.watch.max_runtime_seconds, saved.watch.max_cycles) == (3 * 86400, 3 * 96)


@pytest.mark.parametrize("days", [0, 61])
def test_launch_refuses_duration_outside_1_to_60(client, days):
    r = client.post("/api/competition/launch", json={"agents": [_cfg("alpha")], "duration_days": days})
    assert r.status_code == 422


def test_competition_daemon_gets_the_competition_limit(tmp_path):
    argv = daemon.foreground_argv("a.yaml")
    assert "--competition" not in argv
    seen = []
    fleet.launch_agent("a.yaml", str(tmp_path / "x.db"), "a", start=lambda argv, **_kw: seen.append(argv))
    assert "--competition" in seen[0]


def test_reset_wipes_everything_back_to_setup(client, tmp_path):
    # Creds + a launched 2-agent roster, plus a seeded run row to prove the DB is wiped.
    client.post("/api/credentials", json={"openrouter_api_key": "or", "testnet_api_key": "tk",
                                          "testnet_wallet_key": VALID_KEY})
    db_path = str(tmp_path / "leaderboard.db")
    repo = Repository.from_sqlite(db_path)
    repo.start_run(HarnessConfig.model_validate(_cfg("seed")), "anthropic/claude-opus-4-8")
    assert repo.list_runs()  # data present before the reset
    repo.engine.dispose()

    r = client.post("/api/competition/launch", json={"agents": [_cfg("alpha"), _cfg("beta")]})
    assert r.status_code == 200, r.text
    assert r.json()["roster_exists"] is True

    # Reset: everything gone, gate back to setup — but credentials survive.
    r = client.post("/api/competition/reset")
    assert r.status_code == 200, r.text
    s = r.json()
    assert s["roster_exists"] is False
    assert s["agents"] == []
    assert s["settle_mark_running"] is False
    assert s["credentials_configured"] is True

    # Roster YAML deleted, DB emptied.
    assert fleet.list_roster(str(tmp_path / "roster")) == []
    repo = Repository.from_sqlite(db_path)
    assert repo.list_runs() == []
    repo.engine.dispose()


def test_reset_on_empty_competition_is_a_noop(client):
    # Resetting before anything exists must not error (idempotent clean slate).
    r = client.post("/api/competition/reset")
    assert r.status_code == 200, r.text
    assert r.json()["roster_exists"] is False


def test_allows_two_live_agents(client, monkeypatch):
    # Multiple strategies may share one wallet; sidecar writes are serialized.
    client.post("/api/credentials", json={"openrouter_api_key": "or", "testnet_api_key": "tk",
                                          "testnet_wallet_key": VALID_KEY})
    monkeypatch.setattr(competition_router, "_wallet_health", lambda _base: _health())
    r = client.post(
        "/api/competition/launch",
        json={"agents": [_cfg("a", mode="live"), _cfg("b", mode="live")]},
    )
    assert r.status_code == 200


def test_network_and_capital_are_fleet_level(client, tmp_path):
    # Network + starting capital are decided per fleet and stamped onto every agent,
    # overriding whatever each per-agent dict carried — so the race is fair and single-chain.
    client.post("/api/credentials", json={"openrouter_api_key": "or", "mainnet_api_key": "mk",
                                          "mainnet_wallet_key": VALID_KEY})
    r = client.post(
        "/api/competition/launch",
        json={
            "agents": [_cfg("a", network="testnet"), _cfg("b", network="testnet")],
            "network": "mainnet",
            "starting_capital_usdc": 25000,
        },
    )
    assert r.status_code == 200, r.text
    for name in ("a", "b"):
        saved = load_config(fleet.config_path(str(tmp_path / "roster"), name))
        assert saved.network == "mainnet"          # fleet override beats the per-agent testnet
        assert saved.risk.starting_capital_usdc == 25000
        assert saved.paper.starting_cash_usdc == 25000


def test_blocks_live_agent_below_starting_capital(client, monkeypatch):
    # Fair-start guard: the live wallet must hold at least the fleet starting capital.
    client.post("/api/credentials", json={"openrouter_api_key": "or", "testnet_api_key": "tk",
                                          "testnet_wallet_key": VALID_KEY})
    monkeypatch.setattr(competition_router, "_wallet_health", lambda base: _health(token=50.0))
    r = client.post(
        "/api/competition/launch",
        json={"agents": [_cfg("live1", mode="live"), _cfg("paper1")],
              "starting_capital_usdc": 10000},
    )
    assert r.status_code == 400
    assert "starting capital" in r.text.lower()
    # Blocked up front — no roster persisted, nothing launched.
    assert client.get("/api/competition/status").json()["agents"] == []


def test_blocks_live_agent_without_gas(client, monkeypatch):
    client.post("/api/credentials", json={"openrouter_api_key": "or", "testnet_api_key": "tk",
                                          "testnet_wallet_key": VALID_KEY})
    monkeypatch.setattr(competition_router, "_wallet_health",
                        lambda base: _health(token=20000.0, eth=0.0))
    r = client.post(
        "/api/competition/launch",
        json={"agents": [_cfg("live1", mode="live")], "starting_capital_usdc": 10000},
    )
    assert r.status_code == 400
    assert "gas" in r.text.lower()


def test_allows_live_agent_with_sufficient_funding(client, monkeypatch):
    client.post("/api/credentials", json={"openrouter_api_key": "or", "testnet_api_key": "tk",
                                          "testnet_wallet_key": VALID_KEY})
    monkeypatch.setattr(competition_router, "_wallet_health",
                        lambda base: _health(token=12000.0, eth=1.0))
    r = client.post(
        "/api/competition/launch",
        json={"agents": [_cfg("live1", mode="live"), _cfg("paper1")],
              "starting_capital_usdc": 10000},
    )
    assert r.status_code == 200, r.text
    assert {a["name"] for a in r.json()["agents"]} == {"live1", "paper1"}


def test_paper_only_roster_skips_funding_preflight(client, monkeypatch):
    # No live agent -> the wallet is never read (paper needs no funds).
    client.post("/api/credentials", json={"openrouter_api_key": "or", "testnet_api_key": "tk",
                                          "testnet_wallet_key": VALID_KEY})

    def _boom(base):
        raise AssertionError("funding preflight must not run for a paper-only roster")

    monkeypatch.setattr(competition_router, "_wallet_health", _boom)
    r = client.post("/api/competition/launch", json={"agents": [_cfg("p1"), _cfg("p2")]})
    assert r.status_code == 200, r.text


def test_start_unknown_agent_404(client):
    r = client.post("/api/competition/agents/ghost/start")
    assert r.status_code == 404


def test_credentials_gate_accepts_openrouter_key(monkeypatch):
    status = {"openrouter_configured": True, "testnet_configured": True}
    monkeypatch.setattr(credentials, "configured_status", lambda: status)
    assert competition_router._credentials_configured()


def test_credentials_gate_needs_llm_key_and_network(monkeypatch):
    monkeypatch.setattr(credentials, "configured_status", lambda: {"testnet_configured": True})
    assert not competition_router._credentials_configured()
    monkeypatch.setattr(credentials, "configured_status", lambda: {"openrouter_configured": True})
    assert not competition_router._credentials_configured()
