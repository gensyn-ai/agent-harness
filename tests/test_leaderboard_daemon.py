"""Settle + mark daemon — fully offline with MockDelphiClient + a fake clock.

Mirrors how watcher.watch is tested: inject the client, a fake sleep, max_cycles,
and/or a stop_event. No sidecar, no network, no funds.
"""
import textwrap
import threading

from harness.config import load_config
from harness.delphi.client import Market
from harness.delphi.mock import MockDelphiClient
from harness.leaderboard import daemon as lb
from harness.store.db import make_engine
from harness.store.repository import Repository

RESOLVED = "0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"  # winning_outcome_idx = 0
OPEN = "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"      # still open, spot [0.5, 0.5]

MINIMAL = """
agent: {name: alpha}
mode: paper
model: {}
scaffold: {archetype: single_market_analyst}
risk: {max_trade_usdc: 5, max_position_per_market_usdc: 20, starting_capital_usdc: 10000}
"""


def _client():
    markets = [
        Market(
            id=RESOLVED, status="resolved", category="crypto", question="Q1",
            outcomes=["Yes", "No"], spot_prices=[1.0, 0.0], implied_probabilities=[1.0, 0.0],
            winning_outcome_idx=0, verifiable=False, market_url=None, prompt_context=None,
        ),
        Market(
            id=OPEN, status="open", category="crypto", question="Q2",
            outcomes=["Yes", "No"], spot_prices=[0.5, 0.5], implied_probabilities=[0.5, 0.5],
            verifiable=False, market_url=None, prompt_context=None,
        ),
    ]
    return MockDelphiClient(markets=markets)


def _seed_run(repo, tmp_path):
    p = tmp_path / "c.yaml"
    p.write_text(textwrap.dedent(MINIMAL))
    cfg = load_config(p)
    run_id = repo.start_run(cfg, "test/model", starting_capital_usdc=10_000.0)
    # Trade A: a win waiting to settle (10 shares of the resolved market, cost 4).
    repo.write_step(run_id, step_idx=0, action_type="buy", trade={
        "market_address": RESOLVED, "outcome_idx": 0, "side": "buy",
        "shares": 10.0, "fill_usdc": 4.0, "mode": "paper", "status": "filled",
    })
    # Trade B: an open position (20 shares of the open market, cost 10).
    repo.write_step(run_id, step_idx=1, action_type="buy", trade={
        "market_address": OPEN, "outcome_idx": 0, "side": "buy",
        "shares": 20.0, "fill_usdc": 10.0, "mode": "paper", "status": "filled",
    })
    return run_id


def test_tick_settles_and_marks(tmp_path):
    repo = Repository(make_engine(":memory:"))
    run_id = _seed_run(repo, tmp_path)
    client = _client()

    counts = lb.tick(repo, client)
    assert counts["settled"] == 1          # the resolved win flips in once
    assert counts["marked"] == 1

    # Trade A settled as a win with payout ~= shares (1 USDC/share).
    trades = {t.market_address: t for t in repo.get_trades_for_run(run_id)}
    assert trades[RESOLVED].market_settled is True
    assert trades[RESOLVED].won is True
    assert abs((trades[RESOLVED].payout_usdc or 0) - 10.0) < 1e-6
    assert trades[OPEN].market_settled in (None, False)  # still open

    # Snapshot: cash = 10000 - (4+10) + 10 = 9996; open value = 20*0.5 = 10;
    # portfolio = 10006; realized = (10 - 4) = 6.
    series = repo.get_equity_series(run_id)
    assert len(series) == 1
    snap = series[-1]
    assert abs(snap["cash_usdc"] - 9996.0) < 1e-6
    assert abs(snap["positions_value_usdc"] - 10.0) < 1e-6
    assert abs(snap["portfolio_value_usdc"] - 10006.0) < 1e-6
    assert abs(snap["realized_pnl_usdc"] - 6.0) < 1e-6


def test_settlement_is_idempotent(tmp_path):
    repo = Repository(make_engine(":memory:"))
    _seed_run(repo, tmp_path)
    client = _client()
    assert lb.tick(repo, client)["settled"] == 1   # settles once
    assert lb.tick(repo, client)["settled"] == 0   # NULL->True dedup: never again


def test_mark_dedups_unchanged_but_records_changes(tmp_path):
    # The daemon must not append an identical snapshot every tick (unbounded growth).
    # It writes only when the marked value actually changes.
    repo = Repository(make_engine(":memory:"))
    run_id = _seed_run(repo, tmp_path)
    client = _client()

    lb.tick(repo, client)
    assert len(repo.get_equity_series(run_id)) == 1   # initial mark
    lb.tick(repo, client)
    assert len(repo.get_equity_series(run_id)) == 1   # nothing moved -> deduped

    # A new fill shifts cash/positions -> a fresh snapshot is recorded.
    repo.write_step(run_id, step_idx=2, action_type="buy", trade={
        "market_address": OPEN, "outcome_idx": 0, "side": "buy",
        "shares": 5.0, "fill_usdc": 2.5, "mode": "paper", "status": "filled",
    })
    lb.tick(repo, client)
    assert len(repo.get_equity_series(run_id)) == 2


def test_run_loop_respects_max_cycles_and_stop_event(tmp_path):
    repo = Repository(make_engine(":memory:"))
    run_id = _seed_run(repo, tmp_path)
    client = _client()
    sleeps: list[float] = []

    n = lb.run_loop(
        repo=repo, client=client, sleep=lambda s: sleeps.append(s),
        interval_s=30, max_cycles=3,
    )
    assert n == 3
    # Cycle 1 marks; cycles 2-3 compute an identical value (constant mock spot, nothing
    # newly settled) and are deduped, so only ONE snapshot is recorded (bounds growth).
    assert len(repo.get_equity_series(run_id)) == 1
    # max_cycles exits without a trailing sleep after the final cycle.
    assert len(sleeps) == 2

    # A pre-set stop_event makes the loop exit before doing any work.
    ev = threading.Event()
    ev.set()
    assert lb.run_loop(repo=repo, client=client, max_cycles=5, stop_event=ev) == 0
