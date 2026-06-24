from harness.delphi.client import DelphiClientProtocol, DelphiError
from harness.executor import VirtualPortfolio


def finalize_paper_pnl(client: DelphiClientProtocol, portfolio: VirtualPortfolio) -> float:
    """Unrealized P&L = (cash + sell-value of open positions) - starting cash."""
    value = portfolio.cash
    for (market_address, outcome_idx), pos in portfolio.positions.items():
        shares = pos["shares"]
        if shares <= 0:
            continue
        try:
            q = client.quote_sell(market_address, outcome_idx, shares)
            value += q.tokens_usdc
        except DelphiError:
            value += pos["cost"]  # fall back to cost basis if the market won't quote
    return round(value - portfolio.starting_cash, 6)
