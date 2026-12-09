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


def test_legacy_max_trades_aliases_to_max_buys(tmp_path):
    p = _write(
        tmp_path,
        """
        agent: {name: a}
        model: {provider: openrouter}
        scaffold: {archetype: single_market_analyst}
        risk: {max_trade_usdc: 5, max_position_per_market_usdc: 20, max_trades: 7}
        """,
    )
    cfg = load_config(p)
    assert cfg.risk.max_buys == 7
    assert cfg.risk.max_sells == -1  # default unlimited exits
    assert cfg.risk.max_open_markets == 8  # sane default concurrent slots


def test_max_open_markets_validates_and_round_trips(tmp_path):
    p = _write(
        tmp_path,
        """
        agent: {name: a}
        model: {provider: openrouter}
        scaffold: {archetype: single_market_analyst}
        risk:
          max_trade_usdc: 5
          max_position_per_market_usdc: 20
          max_open_markets: 4
        """,
    )
    assert load_config(p).risk.max_open_markets == 4


def test_max_buys_wins_over_legacy_max_trades(tmp_path):
    p = _write(
        tmp_path,
        """
        agent: {name: a}
        model: {provider: openrouter}
        scaffold: {archetype: single_market_analyst}
        risk:
          max_trade_usdc: 5
          max_position_per_market_usdc: 20
          max_buys: 4
          max_trades: 99
        """,
    )
    cfg = load_config(p)
    assert cfg.risk.max_buys == 4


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
    cfg = load_config(p)
    assert cfg.model.web_search is True
    assert cfg.model.web_search_max_results == 5
    assert cfg.model.web_search_max_total_results == 10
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


def test_web_search_result_caps_configurable(tmp_path):
    p = _write(
        tmp_path,
        """
        agent: {name: a}
        model:
          provider: openrouter
          web_search_max_results: 8
          web_search_max_total_results: 40
        scaffold: {archetype: single_market_analyst}
        risk: {max_trade_usdc: 5, max_position_per_market_usdc: 20}
        """,
    )
    cfg = load_config(p)
    assert cfg.model.web_search_max_results == 8
    assert cfg.model.web_search_max_total_results == 40
    assert cfg.notices == []


def test_api_validation_rejects_values_outside_the_bounds():
    # #109: the validators are the source of truth; nothing is rewritten silently.
    from pydantic import ValidationError

    from harness.config import MarketSelectionCfg, ModelCfg

    for bad in (
        {"web_search_max_results": 11},
        {"web_search_max_results": 10, "web_search_max_total_results": 3},  # total < per-search
        {"max_tokens": 16001},
        {"web_search_max_calls_per_step": 6},
        {"max_spend_usd": 0},
    ):
        with pytest.raises(ValidationError):
            ModelCfg(**bad)
    with pytest.raises(ValidationError):
        MarketSelectionCfg(limit=26)
    assert MarketSelectionCfg().limit == 15


def test_saved_config_outside_the_bounds_is_clamped_with_a_notice(tmp_path):
    # The post-mortem run's settings, as a file already on disk.
    cfg = load_config(
        _write(
            tmp_path,
            """
            agent: {name: a}
            model:
              provider: openrouter
              web_search_max_results: 20
              web_search_max_total_results: 10
              max_spend_usd: null
            scaffold: {archetype: single_market_analyst, params: {max_steps: 100}}
            market_selection: {limit: 50}
            memory: {enabled: true, shadow_without_journal: true}
            risk: {max_trade_usdc: 5, max_position_per_market_usdc: 20}
            """,
        )
    )
    assert cfg.model.web_search_max_results == 10
    assert cfg.model.web_search_max_total_results == 10
    assert cfg.model.max_spend_usd == 5.0  # null means the default, never "no cap"
    assert cfg.market_selection.limit == 25
    assert cfg.scaffold.params["max_steps"] == 30
    assert cfg.memory.shadow_without_journal is False
    notices = "\n".join(cfg.notices)
    for name in ("web_search_max_results", "market_selection.limit", "max_steps", "shadow_without_journal"):
        assert name in notices


def test_post_mortem_config_is_rejected_by_validation():
    """#109 done-when: `HarnessConfig.model_validate` rejects the bad run's config."""
    from pydantic import ValidationError

    from harness.config import HarnessConfig

    raw = load_config(EXAMPLE).canonical_dict()
    raw["model"].update(web_search_max_results=20, web_search_max_total_results=10)
    raw["memory"].update(enabled=True, shadow_without_journal=True)
    raw["market_selection"]["limit"] = 50
    with pytest.raises(ValidationError) as e:
        HarnessConfig.model_validate(raw)
    text = str(e.value)
    assert "web_search_max_results" in text and "shadow_without_journal" in text and "limit" in text


def test_spend_caps_are_never_null_and_have_a_server_ceiling(monkeypatch):
    from harness.config import assert_continuous_session_bounds, assert_max_steps_bounds, bounds

    monkeypatch.delenv("HARNESS_ALLOW_INDEFINITE", raising=False)
    monkeypatch.delenv("HARNESS_MAX_RUN_SPEND_USD", raising=False)
    cfg = load_config(EXAMPLE)
    assert cfg.model.max_spend_usd == 5.0 and cfg.watch.max_session_spend_usd == 25.0
    cfg.model.max_spend_usd = 101
    with pytest.raises(ConfigError, match="max_spend_usd must be at most 100"):
        assert_max_steps_bounds(cfg)
    monkeypatch.setenv("HARNESS_MAX_RUN_SPEND_USD", "10")
    cfg.model.max_spend_usd = 11
    with pytest.raises(ConfigError, match="at most 10"):
        assert_max_steps_bounds(cfg)
    assert bounds()["max_spend_usd"]["max"] == 10
    cfg.model.max_spend_usd = 5
    cfg.watch.max_session_spend_usd = 501
    # Not lifted by the server opt-out either.
    monkeypatch.setenv("HARNESS_ALLOW_INDEFINITE", "1")
    with pytest.raises(ConfigError, match="max_session_spend_usd must be at most 500"):
        assert_continuous_session_bounds(cfg)
    assert_continuous_session_bounds(cfg, competition=True)


@pytest.mark.parametrize(
    "field, value, message",
    [
        ("max_cycles", 49, "max_cycles must be at most 48"),
        ("min_wake_interval_seconds", 299, "min_wake_interval_seconds must be at least 300"),
        ("max_idle_evaluations", None, "requires watch.max_idle_evaluations"),
    ],
)
def test_continuous_bounded_settings(monkeypatch, field, value, message):
    from harness.config import assert_continuous_session_bounds

    monkeypatch.delenv("HARNESS_ALLOW_INDEFINITE", raising=False)
    cfg = load_config(EXAMPLE)
    assert_continuous_session_bounds(cfg)
    setattr(cfg.watch, field, value)
    with pytest.raises(ConfigError, match=message):
        assert_continuous_session_bounds(cfg)


def test_daily_cap_is_a_server_setting(monkeypatch):
    from harness.config import daily_spend_cap_usd

    monkeypatch.delenv("HARNESS_DAILY_SPEND_USD", raising=False)
    assert daily_spend_cap_usd() == 50.0
    monkeypatch.setenv("HARNESS_DAILY_SPEND_USD", "120")
    assert daily_spend_cap_usd() == 120.0
    monkeypatch.setenv("HARNESS_DAILY_SPEND_USD", "off")
    assert daily_spend_cap_usd() is None
    monkeypatch.setenv("HARNESS_DAILY_SPEND_USD", "garbage")
    assert daily_spend_cap_usd() == 50.0  # unreadable never means unlimited


def test_legacy_category_migrates_to_categories(tmp_path):
    p = _write(
        tmp_path,
        """
        agent: {name: a}
        model: {provider: openrouter}
        scaffold: {archetype: single_market_analyst}
        market_selection: {category: crypto, limit: 15}
        risk: {max_trade_usdc: 5, max_position_per_market_usdc: 20}
        """,
    )
    ms = load_config(p).market_selection
    assert ms.categories == ["crypto"]
    assert ms.limit == 15
    assert ms.order_by == "mixed"  # new default; liquidity stays selectable
    assert "category" not in ms.model_dump()


def test_market_selection_keywords_and_order_by(tmp_path):
    p = _write(
        tmp_path,
        """
        agent: {name: a}
        model: {provider: openrouter}
        scaffold: {archetype: single_market_analyst}
        market_selection:
          categories: [crypto, economics]
          keywords: [ETH, eth, Bitcoin]
          order_by: closes_soon
          limit: 25
        risk: {max_trade_usdc: 5, max_position_per_market_usdc: 20}
        """,
    )
    ms = load_config(p).market_selection
    assert ms.categories == ["crypto", "economics"]
    assert ms.keywords == ["ETH", "Bitcoin"]  # case-insensitive dedupe of eth
    assert ms.order_by == "closes_soon"
    assert ms.limit == 25


def test_max_hours_to_close_optional_and_validated(tmp_path):
    assert load_config(EXAMPLE).market_selection.max_hours_to_close is None
    body = """
        agent: {name: a}
        model: {provider: openrouter}
        scaffold: {archetype: single_market_analyst}
        market_selection: {max_hours_to_close: %s}
        risk: {max_trade_usdc: 5, max_position_per_market_usdc: 20}
        """
    assert load_config(_write(tmp_path, body % 24)).market_selection.max_hours_to_close == 24
    with pytest.raises(ConfigError):
        load_config(_write(tmp_path, body % 0))


def test_bad_category_rejected(tmp_path):
    p = _write(
        tmp_path,
        """
        agent: {name: a}
        model: {provider: openrouter}
        scaffold: {archetype: single_market_analyst}
        market_selection: {categories: [notacategory]}
        risk: {max_trade_usdc: 5, max_position_per_market_usdc: 20}
        """,
    )
    with pytest.raises(ConfigError) as exc:
        load_config(p)
    assert "categories" in str(exc.value).lower() or "notacategory" in str(exc.value)


def test_finance_and_tech_categories_allowed(tmp_path):
    p = _write(
        tmp_path,
        """
        agent: {name: a}
        model: {provider: openrouter}
        scaffold: {archetype: single_market_analyst}
        market_selection: {categories: [finance, crypto, tech], keywords: [gold], verifiable: true}
        risk: {max_trade_usdc: 5, max_position_per_market_usdc: 20}
        """,
    )
    ms = load_config(p).market_selection
    assert ms.categories == ["finance", "crypto", "tech"]
    assert ms.verifiable is True
    assert ms.keywords == ["gold"]


def test_omitted_watch_and_risk_session_fields_use_sane_defaults(tmp_path):
    p = _write(
        tmp_path,
        """
        agent: {name: a}
        model: {provider: openrouter}
        scaffold: {archetype: single_market_analyst}
        risk: {max_trade_usdc: 5, max_position_per_market_usdc: 20}
        """,
    )
    cfg = load_config(p)
    assert cfg.watch.max_cycles == 24
    assert cfg.watch.max_runtime_seconds == 43200
    assert cfg.watch.min_wake_interval_seconds == 900
    assert cfg.watch.allow_indefinite is False
    assert cfg.risk.max_open_markets == 8
    assert cfg.risk.max_session_buys == 50


def test_server_opt_out_permits_unbounded_continuous(monkeypatch):
    from harness.config import assert_continuous_session_bounds

    monkeypatch.setenv("HARNESS_ALLOW_INDEFINITE", "1")
    cfg = load_config(EXAMPLE)
    cfg.mode = "live"
    cfg.mainnet_ack = True
    cfg.watch.max_cycles = None
    cfg.watch.max_runtime_seconds = None
    cfg.risk.max_open_markets = -1
    assert_continuous_session_bounds(cfg)


def test_config_allow_indefinite_no_longer_opts_out(monkeypatch):
    from harness.config import assert_continuous_session_bounds

    monkeypatch.delenv("HARNESS_ALLOW_INDEFINITE", raising=False)
    cfg = load_config(EXAMPLE)
    cfg.watch.allow_indefinite = True
    cfg.watch.max_cycles = None
    with pytest.raises(ConfigError, match="HARNESS_ALLOW_INDEFINITE"):
        assert_continuous_session_bounds(cfg)


@pytest.mark.parametrize("mode", ["paper", "live"])
@pytest.mark.parametrize("missing", ["max_cycles", "max_runtime_seconds"])
def test_continuous_needs_both_limits(monkeypatch, mode, missing):
    from harness.config import assert_continuous_session_bounds

    monkeypatch.delenv("HARNESS_ALLOW_INDEFINITE", raising=False)
    cfg = load_config(EXAMPLE)
    cfg.mode = mode
    cfg.mainnet_ack = True
    setattr(cfg.watch, missing, None)
    with pytest.raises(ConfigError, match=f"{mode} continuous requires watch.{missing}"):
        assert_continuous_session_bounds(cfg)


def test_continuous_runtime_is_at_most_24h(monkeypatch):
    from harness.config import assert_continuous_session_bounds

    monkeypatch.delenv("HARNESS_ALLOW_INDEFINITE", raising=False)
    cfg = load_config(EXAMPLE)
    cfg.watch.max_runtime_seconds = 24 * 3600
    assert_continuous_session_bounds(cfg)
    cfg.watch.max_runtime_seconds = 24 * 3600 + 1
    with pytest.raises(ConfigError, match="at most 86400"):
        assert_continuous_session_bounds(cfg)


@pytest.mark.parametrize("steps", [-1, 0, 31])
def test_max_steps_outside_1_to_30_is_refused_even_with_the_server_opt_out(monkeypatch, steps):
    from harness.config import assert_continuous_session_bounds

    monkeypatch.setenv("HARNESS_ALLOW_INDEFINITE", "1")
    cfg = load_config(EXAMPLE)
    cfg.scaffold.params["max_steps"] = steps
    with pytest.raises(ConfigError, match="max_steps must be 1-30"):
        assert_continuous_session_bounds(cfg)


def test_max_steps_defaults_to_10():
    from harness.config import configured_max_steps

    cfg = load_config(EXAMPLE)
    cfg.scaffold.params.pop("max_steps", None)
    assert configured_max_steps(cfg) == 10


def test_cadence_is_stored_in_the_config():
    cfg = load_config(EXAMPLE)
    assert cfg.watch.cadence is None
    before = cfg.config_hash()
    cfg.watch.cadence = "continuous"
    assert cfg.config_hash() != before
    assert cfg.canonical_dict()["watch"]["cadence"] == "continuous"


@pytest.mark.parametrize("provider", ["anthropic", "openai"])
def test_direct_provider_rejected_with_clear_message(tmp_path, provider):
    p = _write(
        tmp_path,
        f"""
        agent: {{name: a}}
        model: {{provider: {provider}, model_identifier: x}}
        scaffold: {{archetype: single_market_analyst}}
        risk: {{max_trade_usdc: 5, max_position_per_market_usdc: 20}}
        """,
    )
    with pytest.raises(ConfigError) as exc:
        load_config(p)
    assert "no longer supported" in str(exc.value) and "OpenRouter" in str(exc.value)
