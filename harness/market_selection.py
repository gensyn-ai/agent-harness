"""Build the agent's market watchlist from `MarketSelectionCfg`.

Fetches via the Delphi client (per-category and/or paginated), unions keyword
hits from a broader open-market scan, ranks (keyword boost + primary sort),
then truncates to `limit` for the LLM observation.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Iterable

from harness.config import MarketSelectionCfg
from harness.delphi.client import DelphiClientProtocol, Market

# Hard cap on how many markets we pull when re-ranking (keywords / closes_soon /
# multi-category). Keeps sidecar load bounded.
FETCH_CAP = 200
PAGE_SIZE = 50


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


def _parse_ts(raw: str | None) -> float | None:
    if not raw:
        return None
    try:
        # Accept Z suffix and plain ISO.
        s = raw.replace("Z", "+00:00") if raw.endswith("Z") else raw
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return None


def _sdk_order_by(order_by: str) -> str:
    # closes_soon is harness-side; ask the API for a reasonable default pool.
    return "created" if order_by == "created" else "liquidity"


def _absorb(
    by_id: dict[str, Market],
    ranks: dict[str, int],
    batch: list[Market],
    *,
    rank_base: int,
) -> None:
    for i, m in enumerate(batch):
        rank = rank_base + i
        if m.id not in by_id:
            by_id[m.id] = m
            ranks[m.id] = rank
        else:
            ranks[m.id] = min(ranks[m.id], rank)


def _paginate_open(
    client: DelphiClientProtocol,
    *,
    status: str,
    verifiable: bool | None,
    order_by: str,
    with_prices: bool,
    cap: int,
) -> list[Market]:
    """Page through open markets until `cap` or a short page."""
    out: list[Market] = []
    skip = 0
    sdk_order = _sdk_order_by(order_by)
    while len(out) < cap:
        page_limit = min(PAGE_SIZE, cap - len(out))
        batch = client.list_markets(
            status=status,
            category=None,
            verifiable=verifiable,
            limit=page_limit,
            skip=skip,
            order_by=sdk_order,
            with_prices=with_prices,
        )
        if not batch:
            break
        out.extend(batch)
        skip += len(batch)
        if len(batch) < page_limit:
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
    """Keyword hits first, then primary sort, then truncate to `limit`."""

    def sort_key(m: Market) -> tuple:
        hit = 0 if (keywords and market_matches_keywords(m, keywords)) else 1
        if order_by == "closes_soon":
            ts = _parse_ts(m.resolves_at)
            # Soonest first; missing resolve time last.
            primary = (ts is None, ts if ts is not None else 0.0)
        elif order_by == "created":
            ts = _parse_ts(m.created_at)
            # Newest first; missing created last.
            primary = (ts is None, -(ts if ts is not None else 0.0))
        else:
            # liquidity: lower SDK rank = higher liquidity.
            primary = (sdk_ranks.get(m.id, FETCH_CAP),)
        return (hit, primary, m.id.lower())

    ranked = sorted(markets, key=sort_key)
    return ranked[: max(0, limit)]


def select_filter_markets(
    client: DelphiClientProtocol, ms: MarketSelectionCfg
) -> list[Market]:
    """Filter-mode watchlist: categories and/or keyword matches, ranked, truncated.

    - Categories (if set) bound the primary fetch.
    - Keywords (if set) are a hard filter: only question matches are kept. A broader
      open-market scan still pulls keyword hits from outside the selected categories.
    - `verifiable=None` means no verifiable filter (needed for daily price markets).
    """
    verifiable = ms.verifiable
    fetch_n = min(FETCH_CAP, max(ms.limit * 5, ms.limit, PAGE_SIZE))
    by_id: dict[str, Market] = {}
    ranks: dict[str, int] = {}
    sdk_order = _sdk_order_by(ms.order_by)

    if ms.categories:
        for cat in ms.categories:
            batch = client.list_markets(
                status=ms.status,
                category=cat,
                verifiable=verifiable,
                limit=fetch_n,
                order_by=sdk_order,
                with_prices=True,
            )
            _absorb(by_id, ranks, batch, rank_base=0)
    else:
        batch = _paginate_open(
            client,
            status=ms.status,
            verifiable=verifiable,
            order_by=ms.order_by,
            with_prices=True,
            cap=fetch_n,
        )
        _absorb(by_id, ranks, batch, rank_base=0)

    if ms.keywords:
        # Broader scan so keyword markets outside selected categories can enter.
        scanned = _paginate_open(
            client,
            status=ms.status,
            verifiable=verifiable,
            order_by=ms.order_by,
            with_prices=True,
            cap=FETCH_CAP,
        )
        hits = [m for m in scanned if market_matches_keywords(m, ms.keywords)]
        _absorb(by_id, ranks, hits, rank_base=FETCH_CAP)
        # Hard filter: keywords mean "only these", not "also boost these".
        by_id = {
            mid: m
            for mid, m in by_id.items()
            if market_matches_keywords(m, ms.keywords)
        }

    return rank_and_truncate(
        list(by_id.values()),
        keywords=ms.keywords,
        order_by=ms.order_by,
        limit=ms.limit,
        sdk_ranks=ranks,
    )
