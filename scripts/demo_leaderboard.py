"""Offline, deterministic seed for the public leaderboard — no sidecar, LLM, or funds.

uv run python scripts/demo_leaderboard.py --agents 6 --db data/demo/leaderboard.db
uv run --extra dashboard harness leaderboard-serve --db data/demo/leaderboard.db
# then open the leaderboard-ui (npm run dev) or the served dist at http://127.0.0.1:8100
"""
import argparse
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

from harness.config import HarnessConfig
from harness.store.repository import Repository

# Resolved markets (winner known) + one still-open market for live "active positions".
M1 = "0x1111111111111111111111111111111111111111"
M2 = "0x2222222222222222222222222222222222222222"
M3 = "0x3333333333333333333333333333333333333333"
QUESTION = {
    M1: "Will ETH be above $4,000 at resolution?",
    M2: "Will candidate A win the election?",
    M3: "Will the protocol ship mainnet by Q3?",
}
WINNER = {M1: 0, M2: 1}  # M3 is unresolved (open)
M3_SPOT = [0.45, 0.55]

# A pool of distinct competitors (model x archetype). The first N are used. The
# demo presents ONE money model: every agent is mainnet/live (real-money competition),
# so the prepopulated board reads as a single live competition, not a mix.
AGENTS = [
    # (name, model_identifier, archetype, network, mode, color, end_value)
    ("opus-analyst",   "anthropic/claude-opus-4-8", "single_market_analyst", "mainnet", "live", "#d97757", 12450.0),
    ("gpt-risktaker",  "openai/gpt-5.5",            "single_market_analyst", "mainnet", "live", "#10a37f", 11280.0),
    ("deepseek-value", "deepseek/deepseek-v4",      "research_value",        "mainnet", "live", "#4d6bfe", 10640.0),
    ("gemini-planner", "google/gemini-2.5-pro",     "plan_execute",          "mainnet", "live", "#e8a33d",  9820.0),
    ("llama-analyst",  "meta/llama-4-70b",          "single_market_analyst", "mainnet", "live", "#7b6ef6",  9420.0),
    ("mistral-value",  "mistral/mistral-large",     "research_value",        "mainnet", "live", "#ff7000",  9090.0),
    ("grok-planner",   "x-ai/grok-4",               "plan_execute",          "mainnet", "live", "#888888", 10180.0),
    ("qwen-analyst",   "qwen/qwen3-72b",            "single_market_analyst", "mainnet", "live", "#9b59b6", 10960.0),
]

BASELINE = 10_000.0

# Prepopulated history spans 3 days at a fine cadence, so the accelerated-time replay
# in the UI is smooth and the bursts are visible.
SPAN = timedelta(days=3)
CADENCE_MIN = 30
N = int(SPAN.total_seconds() // 60 // CADENCE_MIN) + 1  # 145 points (~3 days @ 30 min)
N_BURSTS = 6  # a few sudden momentum moves across the 3 days


def _make_config(spec) -> HarnessConfig:
    name, model, archetype, network, mode, color, _end = spec
    return HarnessConfig.model_validate({
        "agent": {"name": name},
        "network": network,
        "mode": mode,
        # paper config validates on either network; we never trade here (seed only).
        "mainnet_ack": mode == "live" and network == "mainnet",
        "model": {"model_identifier": model},
        "scaffold": {"archetype": archetype, "params": {"edge_threshold": 0.08}},
        "risk": {"max_trade_usdc": 5, "max_position_per_market_usdc": 20, "starting_capital_usdc": BASELINE},
        "display": {"label": name, "color": color},
    })


def _observation(market: str, spot: list[float]) -> dict:
    return {
        "mode": "paper",
        "markets": [{
            "id": market, "question": QUESTION[market], "outcomes": ["Yes", "No"],
            "implied_probabilities": spot, "spot_prices": spot,
        }],
    }


def _plan(idx: int):
    """Deterministic per-agent plan: 2 settled bets + 1 open position.

    Returns list of (market, outcome_idx, estimate, fill_usdc, shares, settle)."""
    a = idx % 2
    b = (idx + 1) % 2
    return [
        (M1, a, 0.78 - 0.03 * a, 5.0, 9.0, True),          # win iff a == WINNER[M1] (=0)
        (M2, 1 - b, 0.71 + 0.02 * b, 4.0, 7.0, True),      # mixed win/loss by index
        (M3, 0, 0.60, 4.0, 8.0, False),                    # OPEN -> active position, marked at M3_SPOT
    ]


def _seed_agent(repo: Repository, spec, idx: int, now: datetime) -> str:
    cfg = _make_config(spec)
    end_value = spec[6]
    wallet = "0x" + f"{idx + 1:040x}"
    run_id = repo.start_run(cfg, spec[1], wallet_address=wallet, starting_capital_usdc=BASELINE)

    # Trades + steps (some settled, one open).
    for i, (market, oidx, est, fill, shares, settle) in enumerate(_plan(idx)):
        spot = M3_SPOT if market == M3 else ([1.0, 0.0] if WINNER.get(market) == 0 else [0.0, 1.0])
        repo.write_step(
            run_id, step_idx=i,
            observation=_observation(market, spot if settle else M3_SPOT),
            prompt={"system": "demo", "user": "demo"},
            llm_response_raw='{"action":"buy"}',
            action_type="buy",
            action_params={
                "market_address": market, "outcome_idx": oidx, "size_usdc": fill,
                "reasoning": f"edge on outcome {oidx} of {QUESTION[market][:40]}…",
                "estimates": {str(oidx): est, str(1 - oidx): round(1 - est, 3)},
            },
            action_result={"status": "filled", "shares": shares, "fill_usdc": fill},
            trade={
                "market_address": market, "market_question": QUESTION[market],
                "outcome_idx": oidx, "outcome_label": ["Yes", "No"][oidx], "side": "buy",
                "shares": shares, "quoted_usdc": fill, "fill_usdc": fill,
                "mode": cfg.mode, "simulated": cfg.mode == "paper", "status": "filled",
            },
        )
        if settle:
            widx = WINNER[market]
            won = oidx == widx
            t = repo.get_trades_for_run(run_id)[-1]
            repo.update_trade_settlement(
                t.trade_id, market_settled=True, winning_outcome_idx=widx,
                won=won, payout_usdc=round(shares if won else 0.0, 6),
            )

    # 3-day mark-to-market series: a drift line from BASELINE to end_value, plus
    # mean-reverting (AR-1) jitter and a few sharp bursts — sudden prediction-market
    # momentum moves that spike then partially revert. Endpoints are pinned for a clean
    # start/finish. The long window + fine cadence make a smooth accelerated-time replay.
    rng = random.Random(1000 + idx)
    burst_idxs = set(rng.sample(range(6, N - 5), N_BURSTS))  # away from the pinned ends
    dev = 0.0
    for k in range(N):
        frac = k / (N - 1)
        drift = BASELINE + (end_value - BASELINE) * frac
        dev = dev * 0.7 + rng.uniform(-55, 55)  # AR(1): jitter that decays back to the line
        if k in burst_idxs:
            dev += rng.choice((-1, 1)) * rng.uniform(350, 700)  # sudden momentum shock
        value = round(max(100.0, drift + (0.0 if k in (0, N - 1) else dev)), 2)
        pnl = value - BASELINE
        repo.write_equity_snapshot(
            run_id,
            portfolio_value_usdc=value,
            cash_usdc=round(value * 0.7, 2),
            positions_value_usdc=round(value * 0.3, 2),
            realized_pnl_usdc=round(pnl * 0.4, 2),
            unrealized_pnl_usdc=round(pnl * 0.6, 2),
            ts=now - SPAN + timedelta(minutes=CADENCE_MIN * k),
        )

    repo.finalize_run(run_id, "running", pnl=round(end_value - BASELINE, 2))
    return run_id


def main() -> int:
    p = argparse.ArgumentParser(description="Seed the leaderboard demo DB (offline).")
    p.add_argument("--agents", type=int, default=6, help="number of competing agents (default 6)")
    p.add_argument("--db", default="data/demo/leaderboard.db", help="new DB file to seed (must not exist)")
    args = p.parse_args()

    if args.agents < 1:
        print("--agents must be >= 1")
        return 2
    if args.agents > len(AGENTS):
        print(f"note: only {len(AGENTS)} distinct agent specs defined; capping at that.")
    count = min(args.agents, len(AGENTS))

    db_file = Path(args.db)
    db_file.parent.mkdir(parents=True, exist_ok=True)
    try:
        db_file.touch(exist_ok=False)
    except FileExistsError:
        p.error(f"{db_file} already exists. To seed a new preview, delete it or choose a new --db path.")

    try:
        repo = Repository.from_sqlite(args.db)
        now = datetime.now(timezone.utc)
        print("=" * 72)
        print(f"Seeding leaderboard demo: {count} agents, ~3-day mark-to-market series -> {args.db}")
        print("=" * 72)
        for idx in range(count):
            spec = AGENTS[idx]
            rid = _seed_agent(repo, spec, idx, now)
            print(f"  {spec[0]:16s} [{spec[2]:22s}] {spec[3]}/{spec[4]:5s} end=${spec[6]:,.0f} run={rid[:8]}…")
    except BaseException:
        db_file.unlink(missing_ok=True)  # only ever a file this run created
        raise

    print("\nNow serve the public leaderboard:")
    print(f"  uv run --extra dashboard harness leaderboard-serve --db {args.db}")
    print("  open http://127.0.0.1:8100  (or run the leaderboard-ui dev server)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
