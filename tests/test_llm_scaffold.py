"""LLM parsing + scaffold tests."""

from harness.config import load_config
from harness.llm.base import Decision, parse_decision
from harness.scaffolds import REGISTRY, get_scaffold
from harness.scaffolds.single_market_analyst import example_buy_decision
from tests.test_config import EXAMPLE


def test_parse_plain_json():
    d = parse_decision('{"action":"hold","reasoning":"nope"}')
    assert isinstance(d, Decision) and d.action == "hold"


def test_parse_buy_requires_target():
    # buy without market_address -> invalid -> None
    assert parse_decision('{"action":"buy"}') is None
    ok = parse_decision(
        '{"action":"buy","market_address":"0x1","outcome_idx":0,"size_usdc":5}'
    )
    assert ok is not None and ok.action == "buy" and ok.size_usdc == 5


def test_parse_json_with_prose_and_fences():
    raw = 'Sure! Here is my decision:\n```json\n{"action":"hold","reasoning":"x"}\n```\nThanks.'
    d = parse_decision(raw)
    assert d is not None and d.action == "hold"


def test_parse_garbage_returns_none():
    assert parse_decision("I think we should hold today.") is None
    assert parse_decision("") is None


def test_parse_json_with_brace_inside_reasoning_string():
    # The balanced-span fallback must not miscount braces inside string values.
    raw = (
        'Here is my call:\n'
        '{"action":"buy","reasoning":"buy if p > {x} and edge in {0.1,0.2}",'
        '"market_address":"0x1","outcome_idx":0,"size_usdc":5} -- done'
    )
    d = parse_decision(raw)
    assert d is not None and d.action == "buy" and d.size_usdc == 5
    assert "{x}" in d.reasoning


def test_parse_buy_tolerates_malformed_estimates():
    # `estimates` is non-load-bearing capture — a malformed value must NEVER make an
    # otherwise-valid buy fail to parse (which would force a hold).
    base = '{"action":"buy","market_address":"0x1","outcome_idx":0,"size_usdc":5,%s}'

    # array aligned to outcome index -> coerced to {idx: prob}
    d = parse_decision(base % '"estimates":[0.7,0.3]')
    assert d is not None and d.action == "buy" and d.estimates == {0: 0.7, 1: 0.3}

    # percent strings -> coerced
    d = parse_decision(base % '"estimates":{"0":"70%","1":"30%"}')
    assert d is not None and d.estimates == {0: 0.7, 1: 0.3}

    # non-index keys dropped -> empty -> None, but still a valid buy
    d = parse_decision(base % '"estimates":{"yes":0.7}')
    assert d is not None and d.action == "buy" and d.estimates is None

    # wholly unusable value dropped -> still a valid buy
    d = parse_decision(base % '"estimates":"lots"')
    assert d is not None and d.action == "buy" and d.estimates is None

    # well-formed string-keyed object still works
    d = parse_decision(base % '"estimates":{"0":0.7,"1":0.3}')
    assert d is not None and d.estimates == {0: 0.7, 1: 0.3}


def test_registry_has_single_archetype():
    assert "single_market_analyst" in REGISTRY


def test_scaffold_build_prompt_mentions_market():
    cfg = load_config(EXAMPLE)
    scaffold = get_scaffold(cfg)
    obs = {
        "markets": [
            {
                "id": "0xabc",
                "question": "Will it rain?",
                "outcomes": ["Yes", "No"],
                "implied_probabilities": [0.4, 0.6],
                "spot_prices": [0.4, 0.6],
            }
        ],
        "portfolio": {"cash_usdc": 1000.0},
        "budget_usdc": 5.0,
        "risk": {"max_trade_usdc": 5.0, "max_position_per_market_usdc": 20.0},
    }
    prompt = scaffold.build_prompt(obs)
    assert "0xabc" in prompt.user
    assert "edge_threshold" in prompt.user
    # the scaffold's own parse_decision works
    d = scaffold.parse_decision(example_buy_decision("0xabc", 0, 5.0))
    assert d is not None and d.action == "buy"
