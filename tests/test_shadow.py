"""Same-moment with/without-journal decisions: recording in the runner, then scoring."""

from pathlib import Path

from harness import runner, shadow
from harness.delphi.mock import MockDelphiClient
from harness.llm.mock import MockLLMClient
from harness.scaffolds.single_market_analyst import example_buy_decision
from harness.store.db import make_engine
from harness.store.repository import Repository
from tests.test_reflection import MARKET, _cfg

HOLD = '{"action": "hold", "reasoning": "no edge"}'


def _journal_aware_llm():
    # Buys only when the prompt carries the journal; otherwise holds.
    return MockLLMClient(
        responses=lambda _s, user: (
            example_buy_decision(MARKET, 0, 5.0, {0: 0.8, 1: 0.2})
            if "trading journal" in user
            else '{"action":"hold","reasoning":"no edge","market_address":"%s","estimates":{"0":0.5,"1":0.5}}'
            % MARKET
        )
    )


def _shadow_cfg(tmp_path, *, shadow_on=True, noise_rate=0.0):
    cfg = _cfg(tmp_path, shadow_without_journal=shadow_on, shadow_noise_rate=noise_rate)
    cfg.logging.export_jsonl = False
    cfg.scaffold.params["max_steps"] = 1
    Path(cfg.memory.journal_path).write_text("# Lessons\n- Back strong favourites.")
    return cfg


def test_shadow_decision_is_recorded_but_never_executed(tmp_path):
    cfg = _shadow_cfg(tmp_path)
    repo = Repository(make_engine(":memory:"))
    llm = _journal_aware_llm()
    result = runner.run(cfg, client=MockDelphiClient(), llm=llm, repo=repo)

    assert result.status == "completed" and result.trades == 1  # the with-journal buy executed
    step = repo.get_trajectory(result.run_id)["steps"][0]
    sh = step["action_params_json"]["shadow_without_journal"]
    assert sh["action"] == "hold" and "error" not in sh
    users = [u for _, u in llm.calls]
    assert sum("trading journal" in u for u in users) == 1 and len(users) == 2


def test_no_shadow_when_disabled_or_journal_empty(tmp_path):
    for shadow_on, journal in ((False, "# Lessons\n- x"), (True, "")):
        cfg = _shadow_cfg(tmp_path, shadow_on=shadow_on)
        Path(cfg.memory.journal_path).write_text(journal)
        repo = Repository(make_engine(":memory:"))
        llm = MockLLMClient(responses=[HOLD])
        result = runner.run(cfg, client=MockDelphiClient(), llm=llm, repo=repo)
        step = repo.get_trajectory(result.run_id)["steps"][0]
        assert "shadow_without_journal" not in (step["action_params_json"] or {})
        assert len(llm.calls) == 1


def test_summary_counts_disagreement_and_scores_both_sides_at_the_quote(tmp_path):
    cfg = _shadow_cfg(tmp_path)
    repo = Repository(make_engine(":memory:"))
    client = MockDelphiClient()
    runner.run(cfg, client=client, llm=_journal_aware_llm(), repo=repo)

    before = shadow.summarize(repo, cfg.agent.name)
    assert before.compared == 1 and before.memory_only_traded == 1 and before.scored == 0

    trade = repo.get_agent_trades(cfg.agent.name, status="filled")[0]
    repo.update_trade_settlement(
        trade.trade_id, market_settled=True, winning_outcome_idx=0, won=True, payout_usdc=10.0
    )
    after = shadow.summarize(repo, cfg.agent.name)
    step = repo.get_trajectory(trade.run_id)["steps"][0]
    price = next(m for m in step["observation_json"]["markets"] if m["id"] == MARKET)["spot_prices"][0]
    assert after.scored == 1
    assert after.with_pnl_usdc == round(5.0 / price - 5.0, 6)  # hypothetical at the observed quote
    assert after.without_pnl_usdc == 0.0                        # held
    assert after.paired_brier_n == 1
    assert after.with_brier < after.without_brier                # 0.8 on the winner beats 0.5
    assert after.disagreements[0].kind == shadow.MEMORY_ONLY
    assert after.disagreements[0].with_journal.startswith("BUY")


def test_classify():
    c = shadow.Choice
    buy = c(action="buy", market_address="0xA", outcome_idx=0)
    assert shadow.classify(buy, buy) == shadow.SAME
    assert shadow.classify(c(action="hold"), c(action="hold")) == shadow.SAME
    assert shadow.classify(buy, c(action="buy", market_address="0xa", outcome_idx=1)) == shadow.DIFFERENT_TRADE
    assert shadow.classify(c(action="hold"), buy) == shadow.SHADOW_ONLY
