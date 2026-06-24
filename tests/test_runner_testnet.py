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
