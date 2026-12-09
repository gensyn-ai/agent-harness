"""Build the agent's market watchlist from `MarketSelectionCfg`.

Fetches open markets via the Delphi client in the API sort order(s) the strategy
needs (per category, paginated), drops markets that are closed or about to close,
dedupes, ranks (keyword boost + strategy), then truncates to `limit` for the LLM
observation.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from itertools import chain, zip_longest
from typing import Callable, Iterable

from harness.config import MarketSelectionCfg
from harness.delphi.client import DelphiClientProtocol, DelphiError, Market
from harness.settlement import market_closes_at, parse_market_time

logger = logging.getLogger(__name__)

# Per (category, API sort) we page until `limit` usable markets, a short page, or
# FETCH_CAP raw markets. Keeps sidecar load bounded.
FETCH_CAP = 200
PAGE_SIZE = 50
# A market closing sooner than this can't realistically be researched and traded
# before it shuts, so it is not shown.
MIN_TIME_TO_CLOSE = timedelta(minutes=15)

# API `orderBy` values (SDK ListMarketsParams) each strategy reads from.
# closes_soon/mixed need the API's own settles_at order: re-sorting a liquidity
# page by close time never reaches short-dated markets with little liquidity.
_API_SORTS = {
    "liquidity": ("liquidity",),
    "created": ("created",),
    "closes_soon": ("settles_at",),
    "mixed": ("liquidity", "settles_at"),
}


def market_matches_keywords(market: Market, keywords: Iterable[str]) -> bool:
    """True if any keyword is a case-insensitive substring of the question."""
    hay = (market.question or "").lower()
    if not hay:
        return False
    for raw in keywords:
        kw = (raw or "").strip().lower()
        if kw and kw in hay:
            return True
    return False


def is_tradeable(market: Market, now: datetime) -> bool:
    """Open, and not closing (or already closed) within MIN_TIME_TO_CLOSE."""
    if (market.status or "open").lower() != "open":
        return False
    closes_at = market_closes_at(market)
    return closes_at is None or closes_at > now + MIN_TIME_TO_CLOSE


def closes_within(market: Market, now: datetime, max_hours: int | None) -> bool:
    """Inside the Max time to close window. No window: always. Unknown close time: never."""
    if max_hours is None:
        return True
    closes_at = market_closes_at(market)
    return closes_at is not None and closes_at <= now + timedelta(hours=max_hours)


def _fetch(
    client: DelphiClientProtocol,
    *,
    category: str | None,
    api_sort: str,
    ms: MarketSelectionCfg,
    keep: Callable[[Market], bool],
    errors: list[DelphiError],
) -> list[Market]:
    """Page one (category, sort) until `ms.limit` kept markets, a short page, or FETCH_CAP.

    A failed page ends this source but keeps what earlier pages returned; the error
    is collected so the caller can tell "nothing open" from "nothing reachable".
    """
    # ponytail: stale "open" markets past their close sort first under settles_at and
    # each costs a raw row; past FETCH_CAP of them closes_soon comes back empty and mixed
    # falls back to liquidity. Raise the cap if Delphi's status lag ever gets that long.
    out: list[Market] = []
    skip = 0
    while len(out) < ms.limit and skip < FETCH_CAP:
        try:
            batch = client.list_markets(
                status=ms.status,
                category=category,
                verifiable=ms.verifiable,
                limit=PAGE_SIZE,
                skip=skip,
                order_by=api_sort,
                with_prices=True,
            )
        except DelphiError as e:
            logger.warning(
                "market selection: list_markets(category=%s, order_by=%s, skip=%d) failed: %s",
                category, api_sort, skip, e,
            )
            errors.append(e)
            break
        out.extend(m for m in batch if keep(m))
        raw = getattr(batch, "raw_count", len(batch))  # rows the API sent, parsed or not
        skip += raw
        if raw < PAGE_SIZE:
            break
    return out


def rank_and_truncate(
    markets: list[Market],
    *,
    keywords: list[str],
    order_by: str,
    limit: int,
    sdk_ranks: dict[str, int],
) -> list[Market]:
    """Keyword hits first, then the strategy's order, then truncate to `limit`.

    `sdk_ranks` is each market's position in the API's liquidity order (lower =
    more liquid); markets the liquidity fetch never returned rank last.
    """

    def hit(m: Market) -> int:
        return 0 if (keywords and market_matches_keywords(m, keywords)) else 1

    def by_liquidity(m: Market) -> tuple:
        return (hit(m), sdk_ranks.get(m.id.lower(), 2 * FETCH_CAP), m.id.lower())

    def by_close(m: Market) -> tuple:
        closes = market_closes_at(m)
        # Soonest first; missing close time last.
        return (hit(m), closes is None, closes.timestamp() if closes else 0.0, m.id.lower())

    if order_by == "mixed":
        # Alternate most-liquid and soonest-closing so neither crowds out the other.
        out: list[Market] = []
        seen: set[str] = set()
        # Only markets the liquidity fetch returned have a liquidity rank; the rest
        # still appear through the close-time list.
        liquid = sorted((m for m in markets if m.id.lower() in sdk_ranks), key=by_liquidity)
        pairs = zip_longest(liquid, sorted(markets, key=by_close))
        for m in chain.from_iterable(pairs):
            if m is not None and m.id.lower() not in seen:
                seen.add(m.id.lower())
                out.append(m)
        return out[: max(0, limit)]
    if order_by == "closes_soon":
        key = by_close
    elif order_by == "created":
        def key(m: Market) -> tuple:
            created = parse_market_time(m.created_at)
            # Newest first; missing created last.
            return (hit(m), created is None, -created.timestamp() if created else 0.0, m.id.lower())
    else:
        key = by_liquidity
    return sorted(markets, key=key)[: max(0, limit)]


def select_filter_markets(
    client: DelphiClientProtocol, ms: MarketSelectionCfg
) -> list[Market]:
    """Filter-mode watchlist: categories and/or keyword matches, ranked, truncated.

    - Categories (if set) bound the primary fetch, one query per category.
    - Keywords (if set) are a hard filter: only question matches are kept. A broader
      all-category scan still pulls keyword hits from outside the selected categories.
    - `verifiable=None` means no verifiable filter (needed for daily price markets).
    - Closed markets and ones closing within MIN_TIME_TO_CLOSE are dropped.
    - With `max_hours_to_close` set, markets closing after that window are dropped.
    - Raises the first DelphiError only if every fetch failed and nothing came back.
    """
    now = datetime.now(timezone.utc)

    def keep(m: Market) -> bool:
        if not is_tradeable(m, now) or not closes_within(m, now, ms.max_hours_to_close):
            return False
        return not ms.keywords or market_matches_keywords(m, ms.keywords)

    sources: list[str | None] = list(ms.categories) or [None]
    if ms.keywords and ms.categories:
        sources.append(None)  # keyword hits outside the selected categories

    by_id: dict[str, Market] = {}
    ranks: dict[str, int] = {}
    errors: list[DelphiError] = []
    for api_sort in _API_SORTS[ms.order_by]:
        for category in sources:
            batch = _fetch(
                client, category=category, api_sort=api_sort, ms=ms, keep=keep, errors=errors
            )
            # Keyword hits from outside the selected categories rank behind in-category ones.
            base = FETCH_CAP if category is None and ms.categories else 0
            for i, m in enumerate(batch, start=base):
                mid = m.id.lower()
                by_id.setdefault(mid, m)
                if api_sort == "liquidity":
                    ranks[mid] = min(ranks.get(mid, i), i)

    if not by_id and errors:
        raise errors[0]

    return rank_and_truncate(
        list(by_id.values()),
        keywords=ms.keywords,
        order_by=ms.order_by,
        limit=ms.limit,
        sdk_ranks=ranks,
    )
