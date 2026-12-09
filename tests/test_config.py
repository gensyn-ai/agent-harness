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
          web_search_max_results: 15
          web_search_max_total_results: 40
        scaffold: {archetype: single_market_analyst}
        risk: {max_trade_usdc: 5, max_position_per_market_usdc: 20}
        """,
    )
    cfg = load_config(p)
    assert cfg.model.web_search_max_results == 15
    assert cfg.model.web_search_max_total_results == 40


def test_web_search_result_caps_reject_out_of_range(tmp_path):
    with pytest.raises(ConfigError):
        load_config(
            _write(
                tmp_path,
                """
                agent: {name: a}
                model: {provider: openrouter, web_search_max_results: 99}
                scaffold: {archetype: single_market_analyst}
                risk: {max_trade_usdc: 5, max_position_per_market_usdc: 20}
                """,
            )
        )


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


def test_allow_indefinite_permits_unbounded_continuous():
    from harness.config import assert_continuous_session_bounds

    cfg = load_config(EXAMPLE)
    cfg.mode = "live"
    cfg.mainnet_ack = True
    cfg.watch.allow_indefinite = True
    cfg.watch.max_cycles = None
    cfg.watch.max_runtime_seconds = None
    cfg.scaffold.params["max_steps"] = -1
    cfg.risk.max_open_markets = -1
    assert_continuous_session_bounds(cfg)


def test_live_continuous_without_stop_is_refused():
    from harness.config import assert_continuous_session_bounds

    cfg = load_config(EXAMPLE)
    cfg.mode = "live"
    cfg.mainnet_ack = True
    cfg.watch.allow_indefinite = False
    cfg.watch.max_cycles = None
    cfg.watch.max_runtime_seconds = None
    with pytest.raises(ConfigError, match="live continuous"):
        assert_continuous_session_bounds(cfg)


def test_paper_continuous_without_stop_is_refused():
    from harness.config import assert_continuous_session_bounds

    cfg = load_config(EXAMPLE)
    cfg.mode = "paper"
    cfg.watch.allow_indefinite = False
    cfg.watch.max_cycles = None
    cfg.watch.max_runtime_seconds = None
    with pytest.raises(ConfigError, match="paper continuous requires a finite stop"):
        assert_continuous_session_bounds(cfg)


def test_paper_continuous_with_only_a_cycle_limit_is_accepted():
    from harness.config import assert_continuous_session_bounds

    cfg = load_config(EXAMPLE)
    cfg.mode = "paper"
    cfg.watch.max_cycles = 6
    cfg.watch.max_runtime_seconds = None
    assert_continuous_session_bounds(cfg)


def test_live_continuous_with_only_a_time_limit_is_accepted():
    from harness.config import assert_continuous_session_bounds

    cfg = load_config(EXAMPLE)
    cfg.network = "mainnet"
    cfg.mode = "live"
    cfg.mainnet_ack = True
    cfg.watch.max_cycles = None
    cfg.watch.max_runtime_seconds = 8 * 3600
    assert_continuous_session_bounds(cfg)


def test_live_continuous_unlimited_steps_need_the_flag():
    from harness.config import assert_continuous_session_bounds

    cfg = load_config(EXAMPLE)
    cfg.mode = "live"
    cfg.scaffold.params["max_steps"] = -1
    with pytest.raises(ConfigError, match="max_steps"):
        assert_continuous_session_bounds(cfg)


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
