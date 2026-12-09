"""Market selection ranking / filter tests."""

from datetime import datetime, timedelta, timezone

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


def _in(**delta) -> str:
    return (datetime.now(timezone.utc) + timedelta(**delta)).strftime("%Y-%m-%dT%H:%M:%SZ")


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
            _m("0xlater", question="A", resolves_at=_in(hours=900)),
            _m("0xsoon", question="B", resolves_at=_in(hours=2)),
            _m("0xmid", question="C", resolves_at=_in(hours=40)),
        ]
    )
    ms = MarketSelectionCfg(order_by="closes_soon", limit=3)
    assert [m.id for m in select_filter_markets(client, ms)] == [
        "0xsoon",
        "0xmid",
        "0xlater",
    ]


# --- Strategies, pool, eligibility, errors (issue #26) ---------------------------------

import httpx  # noqa: E402
import pytest  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from harness.delphi.client import DelphiError, HttpDelphiClient  # noqa: E402
from harness.market_selection import FETCH_CAP, PAGE_SIZE  # noqa: E402


class SpyClient(MockDelphiClient):
    """Mock that records list_markets calls and can fail chosen ones."""

    def __init__(self, markets, fail=None):
        super().__init__(markets)
        self.calls: list[dict] = []
        self._fail = fail or (lambda call: None)

    def list_markets(self, **kw):
        self.calls.append(kw)
        err = self._fail(kw)
        if err is not None:
            raise err
        return super().list_markets(**kw)


def _book(n_long: int = 60, n_short: int = 3) -> list[Market]:
    """`n_long` liquid long-dated markets first (liquidity order), then short day-markets."""
    longs = [_m(f"0xlong{i:03d}", question=f"Long {i}", resolves_at=_in(days=60 + i)) for i in range(n_long)]
    shorts = [
        _m(f"0xshort{i}", category="finance", question=f"Gold today {i}", resolves_at=_in(hours=3 + i))
        for i in range(n_short)
    ]
    return longs + shorts


def test_liquidity_strategy_keeps_old_behaviour_and_misses_short_markets():
    client = SpyClient(_book())
    out = select_filter_markets(client, MarketSelectionCfg(order_by="liquidity", limit=10))
    assert [m.id for m in out] == [f"0xlong{i:03d}" for i in range(10)]
    assert {c["order_by"] for c in client.calls} == {"liquidity"}


def test_mixed_is_default_and_surfaces_short_dated_markets():
    ms = MarketSelectionCfg(limit=10)
    assert ms.order_by == "mixed"
    client = SpyClient(_book())
    out = [m.id for m in select_filter_markets(client, ms)]
    assert len(out) == 10
    # Alternates most-liquid and soonest-closing, deduped.
    assert out[:6] == ["0xlong000", "0xshort0", "0xlong001", "0xshort1", "0xlong002", "0xshort2"]
    assert {c["order_by"] for c in client.calls} == {"liquidity", "settles_at"}


def test_closes_soon_reads_api_settles_at_order():
    client = SpyClient(_book())
    out = select_filter_markets(client, MarketSelectionCfg(order_by="closes_soon", limit=3))
    assert [m.id for m in out] == ["0xshort0", "0xshort1", "0xshort2"]
    assert {c["order_by"] for c in client.calls} == {"settles_at"}


def test_created_strategy_newest_first():
    client = SpyClient(
        [
            _m("0xold", created_at="2026-01-01T00:00:00Z", resolves_at=_in(days=5)),
            _m("0xnew", created_at="2026-10-01T00:00:00Z", resolves_at=_in(days=5)),
            _m("0xnone", resolves_at=_in(days=5)),
        ]
    )
    out = select_filter_markets(client, MarketSelectionCfg(order_by="created", limit=3))
    assert [m.id for m in out] == ["0xnew", "0xold", "0xnone"]
    assert {c["order_by"] for c in client.calls} == {"created"}


def test_excludes_closed_past_and_too_close_to_close():
    client = SpyClient(
        [
            _m("0xok", resolves_at=_in(hours=2)),
            _m("0xnotime"),  # unknown close time: kept, ranked last by closes_soon
            _m("0xpast", resolves_at=_in(hours=-1)),
            _m("0xsoon", resolves_at=_in(minutes=5)),
            _m("0xsettles_past").model_copy(update={"settles_at": _in(hours=-2)}),
            _m("0xclosed", resolves_at=_in(hours=5)).model_copy(update={"status": "awaiting_settlement"}),
        ]
    )
    for order_by in ("mixed", "liquidity", "created", "closes_soon"):
        out = select_filter_markets(client, MarketSelectionCfg(order_by=order_by, limit=10))
        assert {m.id for m in out} == {"0xok", "0xnotime"}, order_by
    out = select_filter_markets(client, MarketSelectionCfg(order_by="closes_soon", limit=10))
    assert [m.id for m in out] == ["0xok", "0xnotime"]


def test_categories_are_queried_per_category_for_every_api_sort():
    client = SpyClient(_book(n_long=5))
    out = select_filter_markets(client, MarketSelectionCfg(categories=["finance"], limit=10))
    assert {m.category for m in out} == {"finance"}
    assert {(c["category"], c["order_by"]) for c in client.calls} == {
        ("finance", "liquidity"),
        ("finance", "settles_at"),
    }


def _unbounded(**kw):
    """A selection above the config's market limit (25): these tests are about paging,
    so the bound is skipped."""
    return MarketSelectionCfg().model_copy(update=kw)


def test_pagination_stops_on_short_page_and_uses_skip():
    client = SpyClient(_book(n_long=60, n_short=0))
    out = select_filter_markets(client, _unbounded(order_by="liquidity", limit=55))
    assert len(out) == 55
    assert [(c["skip"], c["limit"]) for c in client.calls] == [(0, PAGE_SIZE), (PAGE_SIZE, PAGE_SIZE)]


def test_pagination_pages_past_stale_markets_but_stops_at_fetch_cap():
    # The API's settles_at order puts stale "open" markets (past close) first.
    stale = [_m(f"0xstale{i:03d}", resolves_at=_in(hours=-1 - i)) for i in range(120)]
    fresh = [_m("0xfresh", resolves_at=_in(hours=6))]
    client = SpyClient(stale + fresh)
    out = select_filter_markets(client, MarketSelectionCfg(order_by="closes_soon", limit=5))
    assert [m.id for m in out] == ["0xfresh"]
    assert [c["skip"] for c in client.calls] == [0, 50, 100]

    client = SpyClient([_m(f"0xstale{i:03d}", resolves_at=_in(hours=-1)) for i in range(FETCH_CAP + 100)])
    assert select_filter_markets(client, MarketSelectionCfg(order_by="closes_soon", limit=5)) == []
    assert len(client.calls) == FETCH_CAP // PAGE_SIZE


def test_dedupes_across_pages_sorts_and_id_case():
    class Dupes(SpyClient):
        def list_markets(self, **kw):
            self.calls.append(kw)
            if kw["skip"]:
                return []
            same = _m("0xAbC", resolves_at=_in(hours=4))
            # Same market twice in one page and again (lower-cased id) in the other sort.
            if kw["order_by"] == "liquidity":
                return [same, same, _m("0xliq", resolves_at=_in(days=50))]
            return [same.model_copy(update={"id": "0xabc"}), _m("0xsoon", resolves_at=_in(hours=2))]

    out = select_filter_markets(Dupes([]), MarketSelectionCfg(limit=10))
    assert sorted(m.id.lower() for m in out) == ["0xabc", "0xliq", "0xsoon"]


def test_keywords_scan_outside_categories_in_every_sort():
    client = SpyClient(_book(n_long=5))
    ms = MarketSelectionCfg(categories=["crypto"], keywords=["gold"], limit=10)
    out = select_filter_markets(client, ms)
    assert {m.id for m in out} == {"0xshort0", "0xshort1", "0xshort2"}
    assert {(c["category"], c["order_by"]) for c in client.calls} == {
        ("crypto", "liquidity"), (None, "liquidity"), ("crypto", "settles_at"), (None, "settles_at"),
    }


def test_empty_market_list_returns_empty_without_error():
    client = SpyClient([])
    client._markets = {}  # MockDelphiClient([]) falls back to its default markets
    assert select_filter_markets(client, MarketSelectionCfg()) == []
    assert len(client.calls) == 2  # one page per sort, no error


def test_partial_failure_keeps_other_sources():
    def fail(call):
        if call["category"] == "crypto":
            return DelphiError("sdk_error", "upstream 502", 502)

    client = SpyClient(_book(n_long=5), fail=fail)
    out = select_filter_markets(client, MarketSelectionCfg(categories=["crypto", "finance"], limit=10))
    assert {m.category for m in out} == {"finance"}


def test_failure_mid_pagination_keeps_earlier_pages():
    def fail(call):
        if call["skip"] >= PAGE_SIZE:
            return DelphiError("rate_limited", "429", 429)

    client = SpyClient(_book(n_long=80, n_short=0), fail=fail)
    out = select_filter_markets(client, _unbounded(order_by="liquidity", limit=60))
    assert len(out) == PAGE_SIZE


def test_total_failure_raises():
    client = SpyClient(_book(), fail=lambda call: DelphiError("transport_error", "refused"))
    with pytest.raises(DelphiError) as ei:
        select_filter_markets(client, MarketSelectionCfg())
    assert ei.value.code == "transport_error"


def _http_client(handler) -> HttpDelphiClient:
    client = HttpDelphiClient(base_url="http://sidecar")
    client._client = httpx.Client(base_url="http://sidecar", transport=httpx.MockTransport(handler))
    return client


def _raw(mid: str, resolves_at: str | None, **extra) -> dict:
    d = {"id": mid, "status": "open", "category": "crypto", "verifiable": True,
         "metadata": {"question": mid, "outcomes": ["Yes", "No"]}, "resolvesAt": resolves_at}
    d.update(extra)
    return d


def test_http_rate_limit_on_one_sort_falls_back_to_the_other():
    """End to end through the real HTTP client: sidecar 429 on settles_at, liquidity still served."""
    seen: list[str | None] = []

    def handler(req: httpx.Request) -> httpx.Response:
        order = req.url.params.get("orderBy")
        seen.append(order)
        if order == "settles_at":
            return httpx.Response(429, json={"error": {"code": "rate_limited", "message": "slow down"}})
        return httpx.Response(200, json={"markets": [_raw("0xliq", _in(days=30))]})

    out = select_filter_markets(_http_client(handler), MarketSelectionCfg(limit=5))
    assert [m.id for m in out] == ["0xliq"]
    assert seen == ["liquidity", "settles_at"]


def test_http_null_markets_and_rows_missing_fields():
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.params.get("orderBy") == "liquidity":
            return httpx.Response(200, json={"markets": None})
        return httpx.Response(200, json={"markets": [
            {"status": "open"},  # no id: skipped
            "garbage",
            _raw("0xbare", None, metadata=None),  # no question/outcomes/close time
            _raw("0xbadidx", _in(hours=1), winningOutcomeIdx="x"),  # unparseable: skipped
            _raw("0xsoon", _in(hours=3)),
        ]})

    out = select_filter_markets(_http_client(handler), MarketSelectionCfg(limit=5))
    assert [m.id for m in out] == ["0xsoon", "0xbare"]


def test_http_malformed_row_on_a_full_page_does_not_end_pagination():
    skips: list[str | None] = []

    def handler(req: httpx.Request) -> httpx.Response:
        skip = req.url.params.get("skip")
        skips.append(skip)
        if skip == "0":
            rows = ["garbage"] + [_raw(f"0xa{i}", _in(hours=i + 1)) for i in range(49)]
        else:
            rows = [_raw("0xlast", _in(days=2))]
        return httpx.Response(200, json={"markets": rows})

    out = select_filter_markets(
        _http_client(handler), _unbounded(order_by="closes_soon", limit=60)
    )
    assert skips == ["0", "50"]
    assert "0xlast" in [m.id for m in out]


def test_order_by_validation():
    for ok in ("mixed", "liquidity", "created", "closes_soon"):
        assert MarketSelectionCfg(order_by=ok).order_by == ok
    with pytest.raises(ValidationError):
        MarketSelectionCfg(order_by="volume")
    with pytest.raises(ValidationError):
        MarketSelectionCfg(limit=0)


def test_http_non_object_payload_is_an_error_not_an_empty_list():
    client = _http_client(lambda req: httpx.Response(200, json=["not", "an", "object"]))
    with pytest.raises(DelphiError) as ei:
        select_filter_markets(client, MarketSelectionCfg())
    assert ei.value.code == "bad_response"


def test_out_of_category_keyword_hits_rank_behind_in_category():
    client = SpyClient(
        [
            _m("0xaafin", category="finance", question="BTC miners stock", resolves_at=_in(days=9)),
            _m("0xcry", category="crypto", question="BTC above 100k", resolves_at=_in(days=9)),
        ]
    )
    ms = MarketSelectionCfg(categories=["crypto"], keywords=["btc"], order_by="liquidity", limit=1)
    assert [m.id for m in select_filter_markets(client, ms)] == ["0xcry"]


def test_explicit_mode_also_drops_markets_about_to_close():
    from harness.config import HarnessConfig
    from harness.scaffolds.base import get_scaffold

    client = MockDelphiClient(
        [_m("0xok", resolves_at=_in(hours=3)), _m("0xlate", resolves_at=_in(minutes=5))]
    )
    cfg = HarnessConfig.model_validate(
        {
            "agent": {"name": "t"},
            "model": {"provider": "openrouter"},
            "scaffold": {"archetype": "single_market_analyst"},
            "risk": {"max_trade_usdc": 5, "max_position_per_market_usdc": 20},
            "market_selection": {"mode": "explicit", "market_ids": ["0xok", "0xlate"]},
        }
    )
    assert [m.id for m in get_scaffold(cfg).select_markets(client)] == ["0xok"]


def test_max_hours_to_close_drops_markets_outside_the_window():
    client = SpyClient(
        [
            _m("0xin", resolves_at=_in(hours=5)),
            _m("0xout", resolves_at=_in(days=3)),
            _m("0xnotime"),  # unknown close time cannot be shown to be inside the window
        ]
    )
    for order_by in ("mixed", "liquidity", "created", "closes_soon"):
        ms = MarketSelectionCfg(order_by=order_by, limit=10, max_hours_to_close=24)
        assert [m.id for m in select_filter_markets(client, ms)] == ["0xin"], order_by
    unbounded = select_filter_markets(client, MarketSelectionCfg(limit=10))
    assert {m.id for m in unbounded} == {"0xin", "0xout", "0xnotime"}
