"""Agent-memory (reflection) tests — fully offline.

Seeds filled trades into an in-memory DB, resolves the mock markets, and exercises
settlement backfill + the gated journal-curation LLM call + prompt injection.
"""

from pathlib import Path

from harness import reflection, runner
from harness.config import load_config
from harness.delphi.mock import MockDelphiClient
from harness.llm.mock import MockLLMClient
from harness.scaffolds.single_market_analyst import SingleMarketAnalyst
from harness.store.db import make_engine
from harness.store.repository import Repository
from tests.test_config import EXAMPLE

MARKET = "0x1111111111111111111111111111111111111111"


def _cfg(tmp_path, **mem):
    cfg = load_config(EXAMPLE)
    cfg.model.model_identifier = "test/model"
    cfg.memory.journal_path = str(tmp_path / "agent.journal.md")
    for k, v in mem.items():
        setattr(cfg.memory, k, v)
    return cfg


def _seed_filled_trade(repo, cfg, *, market=MARKET, outcome_idx=0, shares=10.0, fill_usdc=4.0,
                       reasoning="thought it was underpriced"):
    run_id = repo.start_run(cfg, "test/model")
    repo.write_step(
        run_id,
        step_idx=0,
        action_type="buy",
        action_params={"reasoning": reasoning},
        trade={
            "market_address": market,
            "market_question": "Will it happen?",
            "outcome_idx": outcome_idx,
            "outcome_label": "Yes" if outcome_idx == 0 else "No",
            "side": "buy",
            "shares": shares,
            "quoted_usdc": fill_usdc,
            "fill_usdc": fill_usdc,
            "slippage_pct": 2.0,
            "mode": "paper",
            "simulated": True,
            "status": "filled",
        },
    )
    return run_id


def _resolve(client, market, winning_idx):
    client._markets[market].winning_outcome_idx = winning_idx
    client._markets[market].status = "resolved"


# settlement math
def test_settle_marks_winner_and_payout(tmp_path):
    cfg = _cfg(tmp_path)
    repo = Repository(make_engine(":memory:"))
    client = MockDelphiClient()
    _seed_filled_trade(repo, cfg, outcome_idx=0, shares=10.0, fill_usdc=4.0)
    _resolve(client, MARKET, 0)  # outcome 0 wins -> our bet won

    newly = reflection.settle_trades(repo, client, cfg.agent.name)
    assert len(newly) == 1
    t = newly[0]
    assert t.won is True
    assert t.payout_usdc == 10.0  # 10 winning shares * 1 USDC

    # idempotent: nothing left unsettled
    assert reflection.settle_trades(repo, client, cfg.agent.name) == []
    assert repo.get_agent_trades(cfg.agent.name, settled=True)
    assert repo.get_agent_trades(cfg.agent.name, settled=False) == []


def test_settle_marks_loser_zero_payout(tmp_path):
    cfg = _cfg(tmp_path)
    repo = Repository(make_engine(":memory:"))
    client = MockDelphiClient()
    _seed_filled_trade(repo, cfg, outcome_idx=0, shares=10.0, fill_usdc=6.0)
    _resolve(client, MARKET, 1)  # outcome 1 wins -> our outcome-0 bet lost

    newly = reflection.settle_trades(repo, client, cfg.agent.name)
    assert len(newly) == 1
    assert newly[0].won is False
    assert newly[0].payout_usdc == 0.0


def test_unresolved_market_is_not_settled(tmp_path):
    cfg = _cfg(tmp_path)
    repo = Repository(make_engine(":memory:"))
    client = MockDelphiClient()  # default markets have winning_outcome_idx=None
    _seed_filled_trade(repo, cfg)
    assert reflection.settle_trades(repo, client, cfg.agent.name) == []


# reflection gating + journal curation
def test_reflect_makes_no_llm_call_when_nothing_settled(tmp_path):
    cfg = _cfg(tmp_path)
    repo = Repository(make_engine(":memory:"))
    client = MockDelphiClient()
    _seed_filled_trade(repo, cfg)  # market never resolved
    llm = MockLLMClient(responses=["# should not be used"])

    out = reflection.reflect(cfg, client=client, llm=llm, repo=repo)
    assert out.called_llm is False
    assert out.reflected == 0
    assert llm.calls == []
    assert not Path(cfg.memory.journal_path).exists()


def test_reflect_writes_curated_journal(tmp_path):
    cfg = _cfg(tmp_path)
    repo = Repository(make_engine(":memory:"))
    client = MockDelphiClient()
    _seed_filled_trade(repo, cfg, outcome_idx=0, shares=10.0, fill_usdc=4.0)
    _resolve(client, MARKET, 1)  # lost
    llm = MockLLMClient(responses=["# Journal\n- Lost a crypto bet; shade estimates down."])

    out = reflection.reflect(cfg, client=client, llm=llm, repo=repo)
    assert out.called_llm is True and out.reflected == 1
    assert len(llm.calls) == 1
    # the reflection prompt carried the original reasoning + the realized outcome
    _, user = llm.calls[0]
    assert "underpriced" in user and "LOST" in user
    assert Path(cfg.memory.journal_path).read_text() == "# Journal\n- Lost a crypto bet; shade estimates down."


def test_reflect_strips_code_fences_and_caps_length(tmp_path):
    cfg = _cfg(tmp_path, max_chars=12)
    repo = Repository(make_engine(":memory:"))
    client = MockDelphiClient()
    _seed_filled_trade(repo, cfg)
    _resolve(client, MARKET, 0)
    llm = MockLLMClient(responses=["```markdown\n# A very long journal body that exceeds the cap\n```"])

    reflection.reflect(cfg, client=client, llm=llm, repo=repo)
    text = Path(cfg.memory.journal_path).read_text()
    assert not text.startswith("```")
    assert text.startswith("# A very lon")
    assert len(text) <= 12


def test_below_significance_threshold_settles_but_does_not_reflect(tmp_path):
    cfg = _cfg(tmp_path, min_trade_usdc=5.0)
    repo = Repository(make_engine(":memory:"))
    client = MockDelphiClient()
    _seed_filled_trade(repo, cfg, fill_usdc=4.0)  # below the 5.0 significance bar
    _resolve(client, MARKET, 0)
    llm = MockLLMClient(responses=["# unused"])

    out = reflection.reflect(cfg, client=client, llm=llm, repo=repo)
    assert out.settled == 1            # still backfilled in the DB
    assert out.reflected == 0
    assert llm.calls == []             # but no curation call
    assert repo.get_agent_trades(cfg.agent.name, settled=True)[0].won is True


# prompt injection
def test_journal_injected_into_prompt_when_present(tmp_path):
    cfg = _cfg(tmp_path)
    scaffold = SingleMarketAnalyst(cfg)
    obs = {"markets": [], "portfolio": {}, "budget_usdc": 100.0, "risk": {},
           "journal": "- Avoid politics longshots."}
    prompt = scaffold.build_prompt(obs)
    assert "trading journal" in prompt.user
    assert "Avoid politics longshots." in prompt.user


def test_no_journal_keeps_prompt_clean(tmp_path):
    cfg = _cfg(tmp_path)
    scaffold = SingleMarketAnalyst(cfg)
    obs = {"markets": [], "portfolio": {}, "budget_usdc": 100.0, "risk": {}}
    prompt = scaffold.build_prompt(obs)
    assert "trading journal" not in prompt.user


# end-to-end: reflection runs at the start of a run and feeds the decision
def test_run_reflects_then_injects_journal(tmp_path):
    cfg = _cfg(tmp_path)
    cfg.logging.export_jsonl = False
    cfg.scaffold.params["max_steps"] = 1  # one decision after reflection (hold continues, so 2 would call LLM twice)
    repo = Repository(make_engine(":memory:"))
    client = MockDelphiClient()
    _seed_filled_trade(repo, cfg, outcome_idx=0, shares=10.0, fill_usdc=4.0)
    _resolve(client, MARKET, 0)  # a past win to learn from

    JOURNAL = "# Lessons\n- Crypto 'above $X' markets: my edges are real, keep sizing."
    # call 0 = reflection (curate journal); call 1 = the decision (hold)
    llm = MockLLMClient(responses=[JOURNAL, '{"action":"hold","reasoning":"no edge now"}'])

    result = runner.run(cfg, client=client, llm=llm, repo=repo)
    assert result.status == "completed"
    # journal was written by the pre-run reflection...
    assert Path(cfg.memory.journal_path).read_text() == JOURNAL
    # ...and injected into the decision prompt (the 2nd LLM call's user message)
    assert len(llm.calls) == 2
    _, decision_user = llm.calls[1]
    assert "Crypto 'above $X'" in decision_user


def test_run_with_no_history_is_unchanged(tmp_path):
    # default-on memory must be a no-op with no settled trades: no LLM reflection call.
    cfg = _cfg(tmp_path)
    cfg.logging.export_jsonl = False
    cfg.scaffold.params["max_steps"] = 1
    repo = Repository(make_engine(":memory:"))
    client = MockDelphiClient()
    llm = MockLLMClient(responses=['{"action":"hold","reasoning":"nothing"}'])

    result = runner.run(cfg, client=client, llm=llm, repo=repo)
    assert result.status == "completed"
    assert len(llm.calls) == 1  # only the decision call; no reflection call
    assert not Path(cfg.memory.journal_path).exists()
