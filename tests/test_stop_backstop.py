"""Issue #72: a backstop under the cooperative Stop. Right before every order the
executor asks whether a Stop is recorded and refuses the order if so, even when the
worker loop never looks at its stop switch."""
import pytest

from harness import batch, runner
from harness.api.routers import control
from harness.delphi.mock import MockDelphiClient
from harness.executor import LiveExecutor, PaperExecutor, StopRecorded, VirtualPortfolio
from harness.llm.mock import MockLLMClient
from harness.scaffolds.single_market_analyst import example_buy_decision, example_sell_decision
from harness.store.db import make_engine
from harness.store.repository import Repository
from tests.test_runner_paper import MOCK_MARKET, _paper_config
from tests.test_stop_path import _fake_daemon, ctx  # noqa: F401 — pytest fixture


class _NoTradeClient(MockDelphiClient):
    """Fails the test if anything reaches the wallet."""

    def trade_buy(self, *a, **k):
        raise AssertionError("trade_buy reached the wallet after a Stop")

    def trade_sell(self, *a, **k):
        raise AssertionError("trade_sell reached the wallet after a Stop")


@pytest.mark.parametrize("cls", [PaperExecutor, LiveExecutor])
def test_executor_refuses_buy_and_sell_once_a_stop_is_recorded(cls):
    client = _NoTradeClient()
    market = client.get_market(MOCK_MARKET)
    pf = VirtualPortfolio(starting_cash=100.0)
    pf.apply_buy(market.id, 0, 10.0, 5.0)
    ex = cls(pf, stop_check=lambda: "stop recorded")
    with pytest.raises(StopRecorded):
        ex.buy(client, market, 0, 5.0, 2.0)
    with pytest.raises(StopRecorded):
        ex.sell(client, market, 0, 5.0, 2.0)
    assert pf.position_shares(market.id, 0) == 10.0  # paper book untouched too


def _finalize_mid_think(repo, decision):
    """An LLM call during which a Stop from another process finalizes the run row.
    No stop switch is passed to the run, so its cooperative checks never fire."""

    def _decide(_system, _user):
        rid = next(r.run_id for r in repo.list_runs() if r.status == "running")
        repo.finalize_run(rid, "stopped", error="stopped: user requested stop")
        return decision

    return _decide


@pytest.mark.parametrize("mode", ["paper", "live"])
def test_worker_ignoring_its_switch_cannot_buy_after_a_stop(mode):
    cfg = _paper_config()
    cfg.mode = mode
    repo = Repository(make_engine(":memory:"))
    llm = MockLLMClient(responses=_finalize_mid_think(repo, example_buy_decision(MOCK_MARKET, 0, 5.0)))
    result = runner.run(cfg, client=_NoTradeClient(), llm=llm, repo=repo)

    assert result.status == "stopped"
    assert result.trades == 0
    traj = repo.get_trajectory(result.run_id)
    assert traj["run"]["status"] == "stopped"
    assert traj["trades"] == []
    assert any("order refused" in n for n in result.notes)


def test_worker_ignoring_its_switch_cannot_sell_after_a_stop():
    cfg = _paper_config()
    cfg.risk.max_sells = -1
    repo = Repository(make_engine(":memory:"))
    sell_after_stop = _finalize_mid_think(repo, example_sell_decision(MOCK_MARKET, 0, 50.0))
    calls = []

    def _decide(system, user):
        calls.append(1)
        return example_buy_decision(MOCK_MARKET, 0, 5.0) if len(calls) == 1 else sell_after_stop(system, user)

    llm = MockLLMClient(responses=_decide)
    result = runner.run(cfg, client=MockDelphiClient(), llm=llm, repo=repo)

    assert result.status == "stopped"
    sides = [t["side"] for t in repo.get_trajectory(result.run_id)["trades"]]
    assert sides == ["buy"]  # the sell after the Stop was refused


def test_switch_set_without_a_stop_check_still_refuses_the_order():
    """The job's in-process stop switch, set after the loop's last check (here, during
    the quote), is caught at the order."""
    import threading

    cfg = _paper_config()
    repo = Repository(make_engine(":memory:"))
    stop = threading.Event()

    class _StopDuringQuote(MockDelphiClient):
        def quote_buy(self, *a, **k):
            stop.set()
            return super().quote_buy(*a, **k)

    llm = MockLLMClient(responses=[example_buy_decision(MOCK_MARKET, 0, 5.0)])
    result = runner.run(cfg, client=_StopDuringQuote(), llm=llm, repo=repo, stop_event=stop)
    assert result.status == "stopped"
    assert repo.get_trajectory(result.run_id)["trades"] == []


def test_fleet_stop_files_block_one_agent_and_stop_all_blocks_every_agent(tmp_path):
    db = tmp_path / "batch.db"
    fleet = batch.FleetStop(["a", "b"], db)
    batch.stop_dir(db).mkdir()

    batch.stop_file(db, "a").touch()  # per-agent Stop on "a", not yet polled
    assert fleet.agents["a"].is_set()
    assert not fleet.agents["b"].is_set()

    batch.stop_all_file(db).touch()  # Stop all
    assert all(ev.is_set() for ev in fleet.agents.values())


def test_stop_all_records_a_fleet_wide_stop_for_the_daemon(ctx, monkeypatch):  # noqa: F811
    client, db = ctx
    _fake_daemon(monkeypatch)
    assert client.post("/api/jobs/stop-all").status_code == 200
    assert batch.stop_all_file(db).exists()
    # Redeem stays allowed after a Stop: the stop record only gates agent orders.
    monkeypatch.setattr(control.HttpDelphiClient, "redeem", MockDelphiClient().redeem)
    r = client.post("/api/live/redeem", json={"market_address": MOCK_MARKET})
    assert r.status_code == 200, r.text
