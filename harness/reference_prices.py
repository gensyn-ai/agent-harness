import re
from datetime import datetime, timezone
from typing import Any, Callable, Optional
from urllib.parse import unquote, urlparse

import httpx

from harness.delphi.client import Market

"""
Current reference prices for the instrument a market settles on (#27).

Delphi gives the outcome-share prices but not the underlying (e.g. ZEC-USD for "Will Zcash
close above $863?"). Without it the model guessed from training data. This reads the
market's own data_sources: a Yahoo Finance quote page or a CoinGecko coin URL becomes a
call to that site's JSON price endpoint. Anything else is reported as missing, so the
prompt can say so instead of the model guessing.
"""

# A source quote older than this is shown as STALE, with its age, not as the current price.
MAX_REFERENCE_AGE_S = 3600
_TIMEOUT_S = 8.0
_YAHOO = re.compile(r"(?:^|\.)finance\.yahoo\.com$")
_YAHOO_PATH = re.compile(r"^/(?:quote|v8/finance/chart)/([^/?#]+)")
# API coin ids only: website slugs (coingecko.com/en/coins/xrp) are not always API ids.
_GECKO_PATH = re.compile(r"^/api/v3/coins/([a-z0-9-]+)$")
# Ticker characters only, so a crafted data source can't inject text or rewrite the request.
_SYMBOL = re.compile(r"^[A-Z0-9.^=_-]{1,32}$")


def _get(url: str, **kw: Any) -> Any:
    resp = httpx.get(url, timeout=_TIMEOUT_S, headers={"User-Agent": "Mozilla/5.0"}, **kw)
    resp.raise_for_status()
    return resp.json()


def _yahoo(symbol: str, get: Callable[..., Any]) -> tuple[float, str, int]:
    meta = get(f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}",
               params={"range": "1d", "interval": "1d"})["chart"]["result"][0]["meta"]
    return float(meta["regularMarketPrice"]), meta.get("currency") or "", int(meta["regularMarketTime"])


def _coingecko(coin: str, get: Callable[..., Any]) -> tuple[float, str, int]:
    row = get("https://api.coingecko.com/api/v3/simple/price",
              params={"ids": coin, "vs_currencies": "usd", "include_last_updated_at": "true"})[coin]
    return float(row["usd"]), "USD", int(row["last_updated_at"])


def _parse_source(url: str) -> Optional[tuple[str, str]]:
    """(provider, symbol) for a data source the harness can price, else None."""
    u = urlparse(url)
    host = (u.hostname or "").lower()
    if _YAHOO.search(host) and (m := _YAHOO_PATH.match(u.path)):
        symbol = unquote(m.group(1)).upper()
        return ("yahoo", symbol) if _SYMBOL.match(symbol) else None
    if host == "api.coingecko.com" and (m := _GECKO_PATH.match(u.path)):
        return "coingecko", m.group(1)
    return None


def describe(ref: dict[str, Any]) -> str:
    """'ZEC-USD = 963.12 USD' for a priced reference (full precision, no rounding)."""
    return f"{ref['symbol']} = {ref['price']} {ref.get('currency') or ''}".rstrip()


def reference_price(
    market: Market, *, now: Optional[datetime] = None, get: Optional[Callable[..., Any]] = None
) -> dict[str, Any]:
    """Latest price of the market's settlement instrument, with status
    ok | stale | error | missing. Never raises: a failed fetch is reported, not hidden.
    Tries each priceable data source in turn; reports the last error if none answers."""
    get = get or _get
    now = now or datetime.now(timezone.utc)
    failed: Optional[dict[str, Any]] = None
    for url in market.data_sources:
        parsed = _parse_source(url)
        if parsed is None:
            continue
        provider, symbol = parsed
        out: dict[str, Any] = {"source": url, "provider": provider, "symbol": symbol}
        try:
            price, currency, ts = (_yahoo if provider == "yahoo" else _coingecko)(symbol, get)
            as_of = datetime.fromtimestamp(ts, timezone.utc)
        except Exception as e:  # network, HTTP status, bad payload or out-of-range timestamp
            failed = {**out, "status": "error", "error": f"{type(e).__name__}: {e}"[:200]}
            continue
        age_s = max(0, int((now - as_of).total_seconds()))
        return {
            **out,
            "status": "stale" if age_s > MAX_REFERENCE_AGE_S else "ok",
            "price": price,
            "currency": currency,
            "as_of": as_of.isoformat(timespec="seconds"),
            "age_s": age_s,
        }
    return failed or {"status": "missing"}
