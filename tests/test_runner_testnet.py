"""Live-mode wiring tests — offline, NO real broadcast.

These exercise the live code path (funding gate + LiveExecutor recording a tx_hash)
using the mock client's synthetic hash, on both testnet and mainnet. They are NOT a
substitute for the real funded run, which produces a genuine transaction_hash.
"""

import pytest

from harness import runner
from harness.config import load_config
from harness.delphi.mock import MockDelphiClient
from harness.llm.mock import MockLLMClient
from harness.scaffolds.single_market_analyst import example_buy_decision
from harness.store.db import make_engine
from harness.store.repository import Repository
from tests.test_config import EXAMPLE

MOCK_MARKET = "0x1111111111111111111111111111111111111111"


def _live_config(*, network: str = "testnet", mainnet_ack: bool = False):
    cfg = load_config(EXAMPLE)
    cfg.model.model_identifier = "test/model"
    cfg.network = network
    cfg.mode = "live"
    cfg.mainnet_ack = mainnet_ack
    cfg.logging.export_jsonl = False
    cfg.scaffold.params["max_steps"] = 3
    return cfg


def test_live_aborts_when_unfunded():
    cfg = _live_config()
    repo = Repository(make_engine(":memory:"))
    client = MockDelphiClient(eth=0.0, token=0.0)  # unfunded
    llm = MockLLMClient(responses=[example_buy_decision(MOCK_MARKET, 0, 5.0)])
    with pytest.raises(runner.FundingError):
        runner.run(cfg, client=client, llm=llm, repo=repo)


def test_live_buy_records_tx_hash():
    cfg = _live_config()
    repo = Repository(make_engine(":memory:"))
    client = MockDelphiClient(eth=1.0, token=100.0)  # "funded"
    llm = MockLLMClient(
        responses=[
            example_buy_decision(MOCK_MARKET, 0, 5.0),
            '{"action":"hold","reasoning":"done"}',
        ]
    )
    result = runner.run(cfg, client=client, llm=llm, repo=repo)
    assert result.status == "completed"
    assert result.mode == "live"
    assert result.trades == 1

    traj = repo.get_trajectory(result.run_id)
    trade = traj["trades"][0]
    assert trade["mode"] == "live"
    assert trade["simulated"] is False
    assert trade["tx_hash"] is not None and trade["tx_hash"].startswith("0x")
    assert trade["status"] == "filled"
    # the step also carries the tx hash
    buy_step = next(s for s in traj["steps"] if s["action_type"] == "buy")
    assert buy_step["tx_hash"] == trade["tx_hash"]


def test_mainnet_live_requires_ack():
    """A mainnet live run refuses to start without mainnet_ack — before any trade."""
    cfg = _live_config(network="mainnet", mainnet_ack=False)
    repo = Repository(make_engine(":memory:"))
    client = MockDelphiClient(eth=1.0, token=100.0, network="mainnet")
    llm = MockLLMClient(responses=[example_buy_decision(MOCK_MARKET, 0, 5.0)])
    with pytest.raises(runner.MainnetAckError):
        runner.run(cfg, client=client, llm=llm, repo=repo)


def test_mainnet_live_with_ack_records_tx_hash():
    cfg = _live_config(network="mainnet", mainnet_ack=True)
    repo = Repository(make_engine(":memory:"))
    client = MockDelphiClient(eth=1.0, token=100.0, network="mainnet")
    llm = MockLLMClient(
        responses=[
            example_buy_decision(MOCK_MARKET, 0, 5.0),
            '{"action":"hold","reasoning":"done"}',
        ]
    )
    result = runner.run(cfg, client=client, llm=llm, repo=repo)
    assert result.status == "completed"
    assert result.trades == 1
    trade = repo.get_trajectory(result.run_id)["trades"][0]
    assert trade["mode"] == "live"
    assert trade["simulated"] is False
    assert trade["tx_hash"] is not None


MOCK_MARKET_2 = "0x2222222222222222222222222222222222222222"


def test_live_seeds_held_position_into_observation_and_cap():
    """A live agent woken with an existing on-chain position SEES it in the prompt and the
    per-market cap COUNTS it — no blind re-buy past max_position_per_market_usdc. (The chain
    carries no cost basis, so the held position is reconstructed from the store.)"""
    cfg = _live_config()
    cfg.memory.enabled = False  # isolate from settlement/reflection
    repo = Repository(make_engine(":memory:"))
    client = MockDelphiClient(eth=1.0, token=100.0)

    # Wake 1: buy 5 USDC of the market (a fresh agent seeds nothing).
    r1 = runner.run(
        cfg,
        client=client,
        llm=MockLLMClient(
            responses=[
                example_buy_decision(MOCK_MARKET, 0, 5.0),
                '{"action":"hold","reasoning":"done"}',
            ]
        ),
        repo=repo,
    )
    assert r1.trades == 1
    held_cost = repo.get_trajectory(r1.run_id)["trades"][0]["fill_usdc"]

    # Wake 2 (same agent + store = a later wake): tighten the per-market cap to exactly what
    # is already held, then try to add more. Pre-fix, the empty live portfolio reported
    # current_position=0 and this buy would go through; now it is rejected.
    cfg.risk.max_position_per_market_usdc = held_cost
    r2 = runner.run(
        cfg,
        client=client,
        llm=MockLLMClient(
            responses=[
                example_buy_decision(MOCK_MARKET, 0, 5.0),
                '{"action":"hold","reasoning":"done"}',
            ]
        ),
        repo=repo,
    )
    assert r2.trades == 0  # blocked by the per-market cap that now sees the held position

    traj = repo.get_trajectory(r2.run_id)
    held = next(
        m for m in traj["steps"][0]["observation_json"]["markets"]
        if m["id"].lower() == MOCK_MARKET
    )
    assert held["position"], "a woken live agent should see its existing position"
    rejected = next(t for t in traj["trades"] if t["status"] == "rejected")
    assert "max_position_per_market_usdc" in (rejected["error"] or "")


def test_live_observes_held_market_outside_selection():
    """A market the agent holds is observed even when it falls outside the scaffold's
    selection, so the agent can assess it instead of being blind to it."""
    cfg = _live_config()
    cfg.memory.enabled = False
    repo = Repository(make_engine(":memory:"))
    client = MockDelphiClient(eth=1.0, token=100.0)

    # Wake 1: select + buy ONLY market 2.
    cfg.market_selection.mode = "explicit"
    cfg.market_selection.market_ids = [MOCK_MARKET_2]
    r1 = runner.run(
        cfg,
        client=client,
        llm=MockLLMClient(
            responses=[
                example_buy_decision(MOCK_MARKET_2, 0, 5.0),
                '{"action":"hold","reasoning":"done"}',
            ]
        ),
        repo=repo,
    )
    assert r1.trades == 1

    # Wake 2: selection now covers only market 1 — but the agent still holds market 2.
    cfg.market_selection.market_ids = [MOCK_MARKET]
    r2 = runner.run(
        cfg,
        client=client,
        llm=MockLLMClient(responses=['{"action":"hold","reasoning":"none"}']),
        repo=repo,
    )
    markets = repo.get_trajectory(r2.run_id)["steps"][0]["observation_json"]["markets"]
    ids = {m["id"].lower() for m in markets}
    assert MOCK_MARKET_2 in ids, "held market should be observed even when unselected"
    held = next(m for m in markets if m["id"].lower() == MOCK_MARKET_2)
    assert held["position"]


def test_network_mismatch_still_detected():
    """Config says mainnet but the sidecar is on testnet → NetworkMismatchError."""
    cfg = _live_config(network="mainnet", mainnet_ack=True)
    repo = Repository(make_engine(":memory:"))
    client = MockDelphiClient(eth=1.0, token=100.0, network="testnet")
    llm = MockLLMClient(responses=['{"action":"hold","reasoning":"done"}'])
    with pytest.raises(runner.NetworkMismatchError):
        runner.run(cfg, client=client, llm=llm, repo=repo)


def test_mainnet_ack_checked_before_funding():
    """Ordering matters: an UNFUNDED mainnet live run without ack must raise the loud
    MainnetAckError (real-money refusal), not a generic FundingError."""
    cfg = _live_config(network="mainnet", mainnet_ack=False)
    repo = Repository(make_engine(":memory:"))
    client = MockDelphiClient(eth=0.0, token=0.0, network="mainnet")  # unfunded
    llm = MockLLMClient(responses=['{"action":"hold","reasoning":"done"}'])
    with pytest.raises(runner.MainnetAckError):
        runner.run(cfg, client=client, llm=llm, repo=repo)


def test_mainnet_paper_needs_no_funds():
    """Paper never calls /trade, so mainnet paper must run fine on an unfunded wallet."""
    cfg = _live_config(network="mainnet", mainnet_ack=False)
    cfg.mode = "paper"
    repo = Repository(make_engine(":memory:"))
    client = MockDelphiClient(eth=0.0, token=0.0, network="mainnet")  # unfunded
    llm = MockLLMClient(
        responses=[example_buy_decision(MOCK_MARKET, 0, 5.0), '{"action":"hold","reasoning":"done"}']
    )
    result = runner.run(cfg, client=client, llm=llm, repo=repo)
    assert result.status == "completed"


def test_mainnet_large_trade_emits_advisory_warning():
    cfg = _live_config(network="mainnet", mainnet_ack=True)
    cfg.risk.max_trade_usdc = 10.0  # > MAINNET_WARN_USDC (5.0)
    repo = Repository(make_engine(":memory:"))
    client = MockDelphiClient(eth=1.0, token=100.0, network="mainnet")
    llm = MockLLMClient(responses=['{"action":"hold","reasoning":"done"}'])
    result = runner.run(cfg, client=client, llm=llm, repo=repo)
    assert any("WARNING: mainnet live run" in n for n in result.notes)


def test_mainnet_trade_at_threshold_does_not_warn():
    cfg = _live_config(network="mainnet", mainnet_ack=True)
    cfg.risk.max_trade_usdc = runner.MAINNET_WARN_USDC  # exactly at the bar -> no warning
    repo = Repository(make_engine(":memory:"))
    client = MockDelphiClient(eth=1.0, token=100.0, network="mainnet")
    llm = MockLLMClient(responses=['{"action":"hold","reasoning":"done"}'])
    result = runner.run(cfg, client=client, llm=llm, repo=repo)
    assert not any("WARNING: mainnet live run" in n for n in result.notes)
