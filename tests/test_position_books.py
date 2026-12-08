"""Unit + API tests for Live position books (attribution, paper filter, sync_status)."""

from __future__ import annotations

from harness import reflection
from harness.api.position_books import (
    _StoreOpen,
    attribute_chain_to_agents,
    build_position_books,
    store_open_by_agent,
)
from harness.api.app import create_app
from harness.config import load_config
from harness.delphi.client import Position
from harness.delphi.mock import MockDelphiClient
from harness.store.db import make_engine
from harness.store.repository import Repository
from fastapi.testclient import TestClient

EXAMPLE = "configs/example.testnet.yaml"
DOWN_SIDECAR = "http://127.0.0.1:59999"


def _cfg(*, name: str, network: str, mode: str):
    cfg = load_config(EXAMPLE)
    cfg.agent.name = name
    cfg.network = network  # type: ignore[assignment]
    cfg.mode = mode  # type: ignore[assignment]
    cfg.model.model_identifier = "m"
    return cfg


def _buy(
    repo: Repository,
    run_id: str,
    *,
    market: str,
    outcome: int,
    shares: float,
    fill: float,
    mode: str,
    step_idx: int = 0,
) -> None:
    repo.write_step(
        run_id,
        step_idx=step_idx,
        observation={},
        action_type="buy",
        action_params={"market_address": market, "outcome_idx": outcome},
        action_result={"status": "filled"},
        trade={
            "market_address": market,
            "outcome_idx": outcome,
            "side": "buy",
            "shares": shares,
            "fill_usdc": fill,
            "mode": mode,
            "simulated": mode == "paper",
            "status": "filled",
        },
    )


def test_attribute_chain_splits_shared_wallet_and_leftover():
    store = {
        ("0xm", 0): [
            _StoreOpen(agent_name="alice", run_ids=["r1"], shares=30.0, cost_usdc=15.0),
            _StoreOpen(agent_name="bob", run_ids=["r2"], shares=20.0, cost_usdc=10.0),
        ]
    }
    chain = [
        Position(
            marketAddress="0xM",
            outcomeIdx=0,
            shares=60.0,
            sharesRaw="60",
            marketStatus="open",
        )
    ]
    rows = attribute_chain_to_agents(chain, store)
    by_agent = {r.agent_name: r for r in rows}
    assert by_agent["alice"].shares == 30.0
    assert by_agent["bob"].shares == 20.0
    assert by_agent[None].shares == 10.0  # leftover unattributed
    assert all(r.source == "chain" and r.mode == "live" for r in rows)


def test_paper_book_filters_by_network_and_mode():
    repo = Repository(make_engine(":memory:"))
    # Paper mainnet
    c1 = _cfg(name="paper-main", network="mainnet", mode="paper")
    r1 = repo.start_run(c1, "m")
    _buy(repo, r1, market="0xA", outcome=0, shares=5.0, fill=2.5, mode="paper")
    # Paper testnet
    c2 = _cfg(name="paper-test", network="testnet", mode="paper")
    r2 = repo.start_run(c2, "m")
    _buy(repo, r2, market="0xB", outcome=1, shares=8.0, fill=4.0, mode="paper")
    # Live mainnet (must not appear in paper book)
    c3 = _cfg(name="live-main", network="mainnet", mode="live")
    r3 = repo.start_run(c3, "m")
    _buy(repo, r3, market="0xC", outcome=0, shares=3.0, fill=1.5, mode="live")

    main_paper = store_open_by_agent(repo, "mainnet", "paper")
    assert set(main_paper.keys()) == {("0xa", 0)}
    assert main_paper[("0xa", 0)][0].agent_name == "paper-main"
    assert main_paper[("0xa", 0)][0].shares == 5.0

    test_paper = store_open_by_agent(repo, "testnet", "paper")
    assert set(test_paper.keys()) == {("0xb", 1)}

    books = build_position_books(
        repo,
        None,
        network="mainnet",
        sidecar_network="testnet",
        chain_positions=None,
    )
    assert books.sync_status == "history_only"
    assert len(books.paper) == 1
    assert books.paper[0].market_address == "0xa"
    assert books.paper[0].mode == "paper"
    assert len(books.live) == 1  # live-main from store
    assert books.live[0].source == "store"
    assert books.live[0].agent_name == "live-main"


def test_build_on_chain_when_sidecar_matches():
    repo = Repository(make_engine(":memory:"))
    c = _cfg(name="trader", network="testnet", mode="live")
    rid = repo.start_run(c, "m", wallet_address="0xW")
    _buy(repo, rid, market="0xM", outcome=0, shares=10.0, fill=5.0, mode="live")

    chain = [
        Position(
            marketAddress="0xM",
            outcomeIdx=0,
            shares=10.0,
            sharesRaw="10",
            marketStatus="open",
        )
    ]
    books = build_position_books(
        repo,
        None,  # no market enrich
        network="testnet",
        sidecar_network="testnet",
        wallet_address="0xW",
        eth=0.1,
        token=50.0,
        chain_positions=chain,
    )
    assert books.sync_status == "on_chain"
    assert books.wallet_address == "0xW"
    assert len(books.live) == 1
    assert books.live[0].source == "chain"
    assert books.live[0].agent_name == "trader"
    assert books.live[0].shares == 10.0


def test_api_books_history_only_when_sidecar_down(tmp_path):
    db = str(tmp_path / "books.db")
    repo = Repository.from_sqlite(db)
    c = _cfg(name="hist", network="mainnet", mode="live")
    c.logging.sqlite_path = db
    rid = repo.start_run(c, "m")
    _buy(repo, rid, market="0xMain", outcome=0, shares=4.0, fill=2.0, mode="live")
    repo.finalize_run(rid, "completed", pnl=0.0)
    repo.engine.dispose()

    app = create_app(
        db_path=db,
        configs_dir=str(tmp_path / "ui"),
        sidecar_base_url=DOWN_SIDECAR,
        dist_dir=None,
    )
    client = TestClient(app)
    r = client.get("/api/live/books", params={"network": "mainnet"})
    assert r.status_code == 200
    body = r.json()
    assert body["network"] == "mainnet"
    assert body["sync_status"] == "history_only"
    assert body["sidecar_network"] is None
    assert len(body["live"]) == 1
    assert body["live"][0]["source"] == "store"
    assert body["live"][0]["agent_name"] == "hist"
    # paper empty on mainnet
    assert body["paper"] == []

    bad = client.get("/api/live/books")
    assert bad.status_code == 422


def _round_trip_then_rebuy(repo, m):
    rid = repo.start_run(_cfg(name="trader", network="mainnet", mode="live"), "m")
    _buy(repo, rid, market=m, outcome=0, shares=10.0, fill=5.0, mode="live")
    repo.write_step(
        rid,
        step_idx=1,
        observation={},
        action_type="sell",
        trade={
            "market_address": m,
            "outcome_idx": 0,
            "side": "sell",
            "shares": 10.0,
            "fill_usdc": 6.0,
            "mode": "live",
            "simulated": False,
            "status": "filled",
            "market_settled": True,
            "payout_usdc": 5.0,
        },
    )
    reflection.settle_trades(repo, MockDelphiClient(), "trader")  # closes the exited buy
    _buy(repo, rid, market=m, outcome=0, shares=4.0, fill=2.0, mode="live", step_idx=2)


def test_rebuy_after_round_trip_stays_in_positions():
    """#22: a buy on a market the agent already exited must not be settled away by the old sell."""
    m = "0x1111111111111111111111111111111111111111"
    repo = Repository(make_engine(":memory:"))
    _round_trip_then_rebuy(repo, m)
    reflection.settle_trades(repo, MockDelphiClient(), "trader")  # runs on every wake

    books = build_position_books(repo, None, network="mainnet", sidecar_network="testnet")
    assert [(r.market_address, r.shares) for r in books.live] == [(m, 4.0)]


def test_rebuy_wrongly_closed_by_old_settle_is_reopened():
    m = "0x1111111111111111111111111111111111111111"
    repo = Repository(make_engine(":memory:"))
    _round_trip_then_rebuy(repo, m)
    rebuy = repo.get_agent_trades("trader", settled=False)[0]
    # What the pre-fix settle pass wrote for the re-buy.
    repo.update_trade_settlement(
        rebuy.trade_id, market_settled=True, winning_outcome_idx=None, won=None, payout_usdc=2.0
    )
    reflection.settle_trades(repo, MockDelphiClient(), "trader")

    books = build_position_books(repo, None, network="mainnet", sidecar_network="testnet")
    assert [(r.market_address, r.shares) for r in books.live] == [(m, 4.0)]


def test_resolution_settled_buy_is_not_reopened():
    m = "0x1111111111111111111111111111111111111111"
    repo = Repository(make_engine(":memory:"))
    rid = repo.start_run(_cfg(name="trader", network="mainnet", mode="live"), "m")
    _buy(repo, rid, market=m, outcome=0, shares=10.0, fill=5.0, mode="live")
    buy = repo.get_agent_trades("trader", settled=False)[0]
    repo.update_trade_settlement(
        buy.trade_id, market_settled=True, winning_outcome_idx=1, won=False, payout_usdc=0.0
    )
    reflection.settle_trades(repo, MockDelphiClient(), "trader")

    assert repo.get_agent_trades("trader", settled=False) == []
    books = build_position_books(repo, None, network="mainnet", sidecar_network="testnet")
    assert books.live == []


def test_partial_sale_reduces_holding_in_position_books():
    """#121: a sell settled at fill time (market still open) must still net against its buy."""
    m = "0x1111111111111111111111111111111111111111"
    repo = Repository(make_engine(":memory:"))
    rid = repo.start_run(_cfg(name="trader", network="mainnet", mode="live"), "m")
    _buy(repo, rid, market=m, outcome=0, shares=12.5, fill=5.0, mode="live")
    repo.write_step(
        rid,
        step_idx=1,
        observation={},
        action_type="sell",
        trade={
            "market_address": m,
            "outcome_idx": 0,
            "side": "sell",
            "shares": 2.5,
            "fill_usdc": 1.0,
            "mode": "live",
            "simulated": False,
            "status": "filled",
            "market_settled": True,
            "payout_usdc": 1.0,
        },
    )

    books = build_position_books(repo, None, network="mainnet", sidecar_network="testnet")
    assert [(r.market_address, r.shares) for r in books.live] == [(m, 10.0)]
