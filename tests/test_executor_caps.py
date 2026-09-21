"""Regression: the size cap must bound the *realized* fill, not just the request.

shares = size_usdc / spot` over-sizes on the convex AMM, so a deep-out-of-the-money buy booked ~3x the cap. The default mock quotes linearly, which
is why this never surfaced; here we drive it with `price_impact > 0` (convex quote, like the real AMM) and assert both executors keep the quoted fill within the cap.
"""

import pytest

from harness import executor, runner
from harness.config import load_config
from harness.delphi.mock import MockDelphiClient
from harness.executor import VirtualPortfolio
from harness.llm.mock import MockLLMClient
from harness.scaffolds.single_market_analyst import example_buy_decision
from harness.store.db import make_engine
from harness.store.repository import Repository
from tests.test_config import EXAMPLE

MOCK_MARKET = "0x1111111111111111111111111111111111111111"
CAP = 5.0
# impact tuned so the naive `size/spot` order overshoots ~3x.
IMPACT = 0.16


def test_open_market_slots_are_unique_and_free_only_after_every_outcome_exits():
    portfolio = VirtualPortfolio(starting_cash=100.0)
    portfolio.apply_buy(MOCK_MARKET, 0, shares=2.0, cost=1.0)
    portfolio.apply_buy(MOCK_MARKET, 1, shares=3.0, cost=1.0)
    assert portfolio.open_market_ids() == {MOCK_MARKET.lower()}

    portfolio.apply_sell(MOCK_MARKET, 0, shares=2.0, proceeds=1.0)
    assert portfolio.open_market_ids() == {MOCK_MARKET.lower()}

    portfolio.apply_sell(MOCK_MARKET, 1, shares=3.0, proceeds=1.0)
    assert portfolio.open_market_ids() == set()


def test_paper_fill_capped_under_price_impact():
    client = MockDelphiClient(price_impact=IMPACT)
    market = client.get_market(MOCK_MARKET)
    spot = market.spot_prices[0]  # 0.40

    # sanity: the unfixed sizing (size/spot shares) really does blow past the cap.
    naive_cost = client.quote_buy(MOCK_MARKET, 0, CAP / spot).tokens_usdc
    assert naive_cost > 2 * CAP  # convex curve is active

    ex = executor.PaperExecutor(VirtualPortfolio(starting_cash=1000.0))
    fill = ex.buy(client, market, 0, CAP, slippage_pct=1.0)

    assert fill.ok
    assert fill.fill_usdc <= CAP + 1e-9  # realized spend within the cap
    assert fill.shares < CAP / spot  # the order was shrunk, not naive
    # the virtual bankroll was charged exactly the realized fill
    assert abs(ex.portfolio.cash - (1000.0 - fill.fill_usdc)) < 1e-9


def test_testnet_fill_capped_under_price_impact():
    client = MockDelphiClient(price_impact=IMPACT)
    market = client.get_market(MOCK_MARKET)

    ex = executor.LiveExecutor()
    fill = ex.buy(client, market, 0, CAP, slippage_pct=1.0)

    assert fill.ok
    assert fill.simulated is False
    assert fill.tx_hash is not None
    # mock trade_buy books the (impact-aware) quote as the fill — within the cap.
    assert fill.fill_usdc <= CAP + 1e-9
    assert fill.shares < CAP / market.spot_prices[0]


def test_virtual_portfolio_keys_case_insensitive():
    """The SDK returns EIP-55 checksummed (mixed-case) market ids, but store-derived seeds
    lowercase theirs. The portfolio must key both the same, or a seeded live position would
    be invisible to a raw `market.id` lookup on real mainnet (mock ids are lowercase, so
    this would never surface in the rest of the suite)."""
    checksummed = "0xAbC0000000000000000000000000000000000001"

    # apply_buy with a checksummed id is found by either casing.
    p = VirtualPortfolio(starting_cash=100.0)
    p.apply_buy(checksummed, 0, shares=10.0, cost=4.0)
    assert p.market_invested(checksummed) == 4.0
    assert p.market_invested(checksummed.lower()) == 4.0
    assert p.position_shares(checksummed, 0) == 10.0
    assert p.position_shares(checksummed.lower(), 0) == 10.0

    # a store-seeded (lowercase) position is found by the checksummed id used at lookup.
    p2 = VirtualPortfolio(starting_cash=100.0)
    p2.positions[(checksummed.lower(), 1)] = {"shares": 2.0, "cost": 1.0}
    p2.invested[checksummed.lower()] = 1.0
    assert p2.position_shares(checksummed, 1) == 2.0
    assert p2.market_invested(checksummed) == 1.0


def test_paper_sell_exits_position_and_credits_cash():
    client = MockDelphiClient()
    market = client.get_market(MOCK_MARKET)
    ex = executor.PaperExecutor(VirtualPortfolio(starting_cash=1000.0))
    buy = ex.buy(client, market, 0, CAP, slippage_pct=1.0)
    assert buy.ok
    cash_after_buy = ex.portfolio.cash
    sell = ex.sell(client, market, 0, 100.0, slippage_pct=1.0)  # full exit
    assert sell.ok
    assert ex.portfolio.position_shares(MOCK_MARKET, 0) == 0.0
    assert ex.portfolio.cash == pytest.approx(cash_after_buy + sell.fill_usdc)
    assert sell.cost_basis_usdc == pytest.approx(buy.fill_usdc)
    assert sell.fill_usdc < buy.fill_usdc  # sell spread


def test_paper_run_keeps_fill_within_cap_under_impact():
    # Full loop, paper, one buy, convex AMM.
    cfg = load_config(EXAMPLE)
    cfg.model.model_identifier = "test/model"
    cfg.logging.export_jsonl = False
    cfg.scaffold.params["max_steps"] = 2
    assert cfg.risk.max_trade_usdc == CAP

    repo = Repository(make_engine(":memory:"))
    client = MockDelphiClient(price_impact=IMPACT)
    llm = MockLLMClient(
        responses=[
            example_buy_decision(MOCK_MARKET, 0, CAP),
            '{"action":"hold","reasoning":"done"}',
        ]
    )
    result = runner.run(cfg, client=client, llm=llm, repo=repo)

    assert result.status == "completed"
    assert result.trades == 1
    trade = repo.get_trajectory(result.run_id)["trades"][0]
    assert trade["fill_usdc"] <= CAP + 1e-9
