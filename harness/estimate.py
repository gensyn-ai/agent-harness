from statistics import mean
from typing import Any, Optional

from harness.config import ConfigError, HarnessConfig, configured_max_steps
from harness.store.repository import Repository

"""
Launch-time cost estimate (#108): what a run with this config is likely to spend on model
calls, the most it can spend (the hard caps from #100), and which settings make it dear.
"""

# Above this worst case a launch needs an explicit confirmation (dashboard: typed SPEND;
# CLI: --yes-spend).
SPEND_ACK_THRESHOLD_USD = 25.0
# Used until the model has recorded calls of its own. Roughly one decision call with web
# search on a mid-priced model.
DEFAULT_COST_PER_CALL_USD = 0.25
_DEFAULT_HIGH_FACTOR = 4.0


def estimate_cost(
    config: HarnessConfig, *, continuous: bool, repo: Optional[Repository] = None
) -> dict[str, Any]:
    try:
        model = config.model.resolve_model_identifier()
    except ConfigError:
        model = "(no model set)"  # the launch itself reports the missing model
    costs = repo.recent_call_costs(model) if repo is not None else []
    if costs:
        per_call, per_call_high = mean(costs), max(costs)
        basis = f"{len(costs)} recorded calls of {model}"
    else:
        per_call = DEFAULT_COST_PER_CALL_USD
        per_call_high = per_call * _DEFAULT_HIGH_FACTOR
        basis = f"no recorded calls of {model} yet; a default of ${per_call:.2f} per call"

    steps = configured_max_steps(config)
    extra_calls = 1 if config.memory.enabled else 0  # start-of-evaluation reflection
    run_cap = config.model.max_spend_usd
    evaluation = min(run_cap, per_call * (steps + extra_calls))
    evaluation_uncapped = per_call_high * (steps + extra_calls)
    evaluation_worst = min(run_cap, evaluation_uncapped)

    cycles = (config.watch.max_cycles or 1) if continuous else 1
    session_cap = config.watch.max_session_spend_usd if continuous else run_cap
    total = min(session_cap, evaluation * cycles)
    total_uncapped = evaluation_uncapped * cycles
    worst = min(session_cap, evaluation_worst * cycles)

    warnings: list[str] = []
    if continuous and config.memory.enabled:
        warnings.append("Continuous with memory on: every evaluation starts with an extra reflection call.")
    if config.memory.enabled and config.memory.reflection_web_search:
        warnings.append("Reflection uses web search, which adds search results to that call.")
    if config.model.web_search and config.model.web_search_max_results > 5:
        warnings.append(
            f"Web search returns up to {config.model.web_search_max_results} results per search; "
            "each result is billed as input tokens."
        )
    if continuous and config.model.web_search:
        warnings.append("Web search is on for a continuous agent: every evaluation can search again.")
    if steps > 20:
        warnings.append(f"Max steps is {steps}: one evaluation can make that many model calls.")
    if continuous and config.watch.timer_seconds < 1800:
        warnings.append(
            f"The timer wakes the agent every {config.watch.timer_seconds // 60} minutes."
        )
    if total_uncapped > worst * 1.5:
        warnings.append(
            f"Without the spend caps these settings could reach about ${total_uncapped:,.2f}; "
            f"the caps stop it at ${worst:,.2f}."
        )
    return {
        "model": model,
        "basis": basis,
        "per_step_usd": round(per_call, 4),
        "per_step_high_usd": round(per_call_high, 4),
        "per_evaluation_usd": round(evaluation, 2),
        "evaluations": cycles,
        "expected_usd": round(total, 2),
        "worst_case_usd": round(worst, 2),
        "uncapped_usd": round(total_uncapped, 2),
        "run_cap_usd": run_cap,
        "session_cap_usd": session_cap if continuous else None,
        "needs_confirmation": worst > SPEND_ACK_THRESHOLD_USD,
        "confirm_threshold_usd": SPEND_ACK_THRESHOLD_USD,
        "warnings": warnings,
        "advice": (
            "The caps count only the cost OpenRouter reports. Also set a credit limit on "
            "the OpenRouter key (and on the provider key, if you bring your own)."
        ),
    }


def format_estimate(est: dict[str, Any]) -> str:
    """The estimate as CLI text."""
    lines = [
        f"cost estimate ({est['basis']}):",
        f"  about ${est['per_step_usd']:.2f} per step, ${est['per_evaluation_usd']:.2f} per evaluation",
        f"  expected ${est['expected_usd']:.2f} over {est['evaluations']} evaluation(s); "
        f"at most ${est['worst_case_usd']:.2f} (hard cap)",
    ]
    lines += [f"  warning: {w}" for w in est["warnings"]]
    return "\n".join(lines)
