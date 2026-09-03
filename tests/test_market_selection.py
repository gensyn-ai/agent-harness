"""Market selection ranking / filter tests."""

from harness.config import MarketSelectionCfg
from harness.delphi.client import Market
from harness.delphi.mock import MockDelphiClient
from harness.market_selection import (
    market_matches_keywords,
    rank_and_truncate,
    select_filter_markets,
)


def _m(
    mid: str,
    *,
    category: str = "crypto",
    question: str = "Q?",
    resolves_at: str | None = None,
    created_at: str | None = None,
    verifiable: bool = True,
) -> Market:
    return Market(
        id=mid,
        status="open",
        category=category,
        question=question,
        outcomes=["Yes", "No"],
        spot_prices=[0.5, 0.5],
        implied_probabilities=[0.5, 0.5],
        resolves_at=resolves_at,
        created_at=created_at,
        verifiable=verifiable,
    )


def test_keyword_match_is_case_insensitive_substring():
    m = _m("0x1", question="Will Ethereum ETF inflows spike?")
    assert market_matches_keywords(m, ["eth"]) is True  # substring of Ethereum
    assert market_matches_keywords(m, ["ETF"]) is True
    assert market_matches_keywords(m, ["bitcoin"]) is False


def test_rank_keyword_boost_then_closes_soon():
    markets = [
        _m("0xa", question="Sports final", resolves_at="2027-01-01T00:00:00Z"),
        _m("0xb", question="ETH daily close", resolves_at="2026-12-31T00:00:00Z"),
        _m("0xc", question="Gold weekly", resolves_at="2026-06-01T00:00:00Z"),
    ]
    out = rank_and_truncate(
        markets,
        keywords=["ETH"],
        order_by="closes_soon",
        limit=3,
        sdk_ranks={"0xa": 0, "0xb": 1, "0xc": 2},
    )
    # Keyword hit first, then remaining by soonest resolve.
    assert [m.id for m in out] == ["0xb", "0xc", "0xa"]


def test_rank_liquidity_uses_sdk_rank_and_truncates():
    markets = [_m(f"0x{i}", question=f"Q{i}") for i in range(5)]
    ranks = {m.id: i for i, m in enumerate(markets)}
    out = rank_and_truncate(
        markets,
        keywords=[],
        order_by="liquidity",
        limit=2,
        sdk_ranks=ranks,
    )
    assert [m.id for m in out] == ["0x0", "0x1"]


def test_select_multi_category_merge():
    client = MockDelphiClient(
        [
            _m("0xcrypto", category="crypto", question="BTC price tomorrow?"),
            _m("0xpol", category="politics", question="Election 2028?"),
            _m("0xecon", category="economics", question="Fed rate cut?"),
        ]
    )
    ms = MarketSelectionCfg(categories=["crypto", "economics"], limit=10)
    ids = {m.id for m in select_filter_markets(client, ms)}
    assert ids == {"0xcrypto", "0xecon"}


def test_select_keywords_are_hard_filter_with_out_of_category_hits():
    client = MockDelphiClient(
        [
            _m("0xcrypto", category="crypto", question="Solana TVL?"),
            _m(
                "0xsports",
                category="sports",
                question="Will ETH team win the 2026 esports cup?",
            ),
        ]
    )
    ms = MarketSelectionCfg(categories=["crypto"], keywords=["ETH"], limit=10)
    ids = [m.id for m in select_filter_markets(client, ms)]
    # Keywords restrict the pool: Solana drops; out-of-category ETH hit remains.
    assert ids == ["0xsports"]


def test_select_without_keywords_keeps_category_pool():
    client = MockDelphiClient(
        [
            _m("0xcrypto", category="crypto", question="Solana TVL?"),
            _m("0xalien", category="miscellaneous", question="Will aliens visit?"),
        ]
    )
    ms = MarketSelectionCfg(categories=["crypto"], limit=10)
    assert {m.id for m in select_filter_markets(client, ms)} == {"0xcrypto"}


def test_select_includes_verifiable_when_unfiltered():
    client = MockDelphiClient(
        [
            _m("0xgold", category="finance", question="Will Gold exceed $4000?"),
        ]
    )
    # Mark verifiable on the market object
    client._markets["0xgold"] = client._markets["0xgold"].model_copy(update={"verifiable": True})
    ms = MarketSelectionCfg(categories=["finance"], keywords=["gold"], limit=10, verifiable=True)
    ids = [m.id for m in select_filter_markets(client, ms)]
    assert ids == ["0xgold"]


def test_select_closes_soon_ordering():
    client = MockDelphiClient(
        [
            _m("0xlater", question="A", resolves_at="2027-06-01T00:00:00Z"),
            _m("0xsoon", question="B", resolves_at="2026-04-01T00:00:00Z"),
            _m("0xmid", question="C", resolves_at="2026-09-01T00:00:00Z"),
        ]
    )
    ms = MarketSelectionCfg(order_by="closes_soon", limit=3)
    assert [m.id for m in select_filter_markets(client, ms)] == [
        "0xsoon",
        "0xmid",
        "0xlater",
    ]
