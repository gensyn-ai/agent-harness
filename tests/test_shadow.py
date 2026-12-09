"""With/without-journal comparison: the runner no longer makes it (#111); runs that
recorded one are still scored."""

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


def _shadow_cfg(tmp_path):
    cfg = _cfg(tmp_path)
    cfg.logging.export_jsonl = False
    cfg.scaffold.params["max_steps"] = 1
    Path(cfg.memory.journal_path).write_text("# Lessons\n- Back strong favourites.")
    return cfg


def _run_with_recorded_shadow(cfg, repo, client=None):
    """A run plus a no-journal answer on its step, as runs from before #111 recorded it.
    The runner no longer makes that call, so the row is written here."""
    from sqlmodel import Session

    from harness.store.models import Step

    result = runner.run(cfg, client=client or MockDelphiClient(), llm=_journal_aware_llm(), repo=repo)
    step_id = repo.get_trajectory(result.run_id)["steps"][0]["step_id"]
    with Session(repo.engine) as s:
        step = s.get(Step, step_id)
        step.action_params_json = {
            **step.action_params_json,
            "shadow_without_journal": {
                "action": "hold", "market_address": MARKET, "outcome_idx": None,
                "size_usdc": None, "estimates": {"0": 0.5, "1": 0.5}, "reasoning": "no edge",
                "usage": {"total_tokens": 15},
            },
        }
        s.add(step)
        s.commit()
    return result


def test_shadow_setting_is_refused():
    # #111: the comparison made up to three model calls per step.
    import pytest

    from harness.config import MemoryCfg

    with pytest.raises(ValueError, match="disabled"):
        MemoryCfg(enabled=True, shadow_without_journal=True)


def test_runner_never_makes_a_shadow_call_even_if_the_flag_is_forced_on(tmp_path):
    cfg = _shadow_cfg(tmp_path)
    cfg.memory.shadow_without_journal = True  # assignment skips validation
    cfg.memory.shadow_noise_rate = 1.0
    repo = Repository(make_engine(":memory:"))
    llm = _journal_aware_llm()
    result = runner.run(cfg, client=MockDelphiClient(), llm=llm, repo=repo)

    assert result.status == "completed" and result.trades == 1
    step = repo.get_trajectory(result.run_id)["steps"][0]
    assert "shadow_without_journal" not in step["action_params_json"]
    assert "shadow_noise" not in step["action_params_json"]
    assert len(llm.calls) == 1


def test_summary_counts_disagreement_and_scores_both_sides_at_the_quote(tmp_path):
    cfg = _shadow_cfg(tmp_path)
    repo = Repository(make_engine(":memory:"))
    client = MockDelphiClient()
    _run_with_recorded_shadow(cfg, repo, client)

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
