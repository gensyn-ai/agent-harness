"""Config validation tests."""

import textwrap
from pathlib import Path

import pytest

from harness.config import ConfigError, HarnessConfig, load_config

EXAMPLE = Path(__file__).resolve().parents[1] / "configs" / "example.testnet.yaml"


def test_example_config_loads():
    cfg = load_config(EXAMPLE)
    assert isinstance(cfg, HarnessConfig)
    assert cfg.agent.name == "analyst-001"
    assert cfg.mode == "paper"
    assert cfg.scaffold.archetype == "single_market_analyst"
    assert cfg.risk.max_trade_usdc == 5.0


def test_config_hash_is_stable_and_sensitive():
    a = load_config(EXAMPLE)
    b = load_config(EXAMPLE)
    assert a.config_hash() == b.config_hash()
    # a different value changes the hash
    b2 = a.model_copy(update={"mode": "live"})
    assert a.config_hash() != b2.config_hash()


def _write(tmp_path: Path, body: str) -> Path:
    p = tmp_path / "cfg.yaml"
    p.write_text(textwrap.dedent(body))
    return p


def test_unknown_key_rejected(tmp_path):
    p = _write(
        tmp_path,
        """
        agent: {name: a}
        model: {provider: openrouter}
        scaffold: {archetype: single_market_analyst}
        risk: {max_trade_usdc: 5, max_position_per_market_usdc: 20}
        bogus_key: 1
        """,
    )
    with pytest.raises(ConfigError) as exc:
        load_config(p)
    assert "bogus_key" in str(exc.value)


def test_bad_archetype_rejected(tmp_path):
    p = _write(
        tmp_path,
        """
        agent: {name: a}
        model: {provider: openrouter}
        scaffold: {archetype: not_a_real_archetype}
        risk: {max_trade_usdc: 5, max_position_per_market_usdc: 20}
        """,
    )
    with pytest.raises(ConfigError):
        load_config(p)


def test_explicit_market_selection_requires_ids(tmp_path):
    p = _write(
        tmp_path,
        """
        agent: {name: a}
        model: {provider: openrouter}
        scaffold: {archetype: single_market_analyst}
        market_selection: {mode: explicit, market_ids: []}
        risk: {max_trade_usdc: 5, max_position_per_market_usdc: 20}
        """,
    )
    with pytest.raises(ConfigError) as exc:
        load_config(p)
    assert "explicit" in str(exc.value)


def test_malformed_yaml_fails_cleanly(tmp_path):
    p = tmp_path / "broken.yaml"
    p.write_text("agent: {name: a\n  : : :\nthis is not valid yaml")
    with pytest.raises(ConfigError) as exc:
        load_config(p)
    assert "YAML" in str(exc.value) or "parse" in str(exc.value).lower()


def test_missing_required_risk_field(tmp_path):
    p = _write(
        tmp_path,
        """
        agent: {name: a}
        model: {provider: openrouter}
        scaffold: {archetype: single_market_analyst}
        risk: {max_trade_usdc: 5}
        """,
    )
    with pytest.raises(ConfigError) as exc:
        load_config(p)
    assert "max_position_per_market_usdc" in str(exc.value)


def test_model_resolution_from_env():
    cfg = load_config(EXAMPLE)
    # model_identifier is null in the example -> resolves from env
    assert cfg.model.resolve_model_identifier({"OPENROUTER_MODEL": "x/y"}) == "x/y"
    with pytest.raises(ConfigError):
        cfg.model.resolve_model_identifier({})


def test_explicit_model_identifier_wins():
    cfg = load_config(EXAMPLE)
    pinned = cfg.model.model_copy(update={"model_identifier": "anthropic/claude-sonnet-4.5"})
    assert pinned.resolve_model_identifier({"OPENROUTER_MODEL": "x/y"}) == "anthropic/claude-sonnet-4.5"


def test_web_search_defaults_on_and_toggles(tmp_path):
    # Omitted -> on by default.
    p = _write(
        tmp_path,
        """
        agent: {name: a}
        model: {provider: openrouter}
        scaffold: {archetype: single_market_analyst}
        risk: {max_trade_usdc: 5, max_position_per_market_usdc: 20}
        """,
    )
    assert load_config(p).model.web_search is True
    # Explicitly disableable from YAML.
    p2 = _write(
        tmp_path,
        """
        agent: {name: a}
        model: {provider: openrouter, web_search: false}
        scaffold: {archetype: single_market_analyst}
        risk: {max_trade_usdc: 5, max_position_per_market_usdc: 20}
        """,
    )
    assert load_config(p2).model.web_search is False
