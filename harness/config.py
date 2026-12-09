import hashlib
import json
import os
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

"""
Config layer: YAML -> validated Pydantic `HarnessConfig`.
"""

class ConfigError(Exception):
    """Raised when a config file is missing, unparseable, or fails validation."""


class _Strict(BaseModel):
    """Base model: forbid unknown keys so typos surface immediately."""

    model_config = ConfigDict(extra="forbid")


class AgentCfg(_Strict):
    name: str


class ModelCfg(_Strict):
    # OpenRouter is the only provider. The field stays so older YAML gets a clear error.
    provider: str = "openrouter"
    model_identifier: str | None = None  # None -> resolve from OPENROUTER_MODEL env
    temperature: float = 0.2
    max_tokens: int = Field(16000, ge=1)  # reasoning models burn many tokens before the JSON answer
    api_key_env: str = "OPENROUTER_API_KEY"
    web_search: bool = True  # Let the model reach for web search when an outcome hinges on recent news.
    # OpenRouter openrouter:web_search caps (cost/context seatbelt). Defaults match the
    # historical hardcoded values; raise them in Configure / YAML for deeper research.
    web_search_max_results: int = Field(5, ge=1, le=25)
    web_search_max_total_results: int = Field(10, ge=1, le=100)
    # Optional per-run model spend cap in USD; None = uncapped. Counts only the cost the
    # provider reports.
    max_spend_usd: float | None = Field(None, gt=0)

    @field_validator("provider")
    @classmethod
    def _openrouter_only(cls, v: str) -> str:
        if v != "openrouter":
            raise ValueError(
                f"model.provider '{v}' is no longer supported: direct Anthropic/OpenAI keys were "
                "removed. Use an OpenRouter key and set model.model_identifier to an OpenRouter "
                "id, e.g. 'anthropic/claude-sonnet-4.5' or 'openai/gpt-4o'."
            )
        return v

    def resolve_model_identifier(self, env: dict[str, str] | None = None) -> str:
        """Effective model = model_identifier or env[OPENROUTER_MODEL].

        The RESOLVED string is what gets persisted in the run snapshot (even when
        it came from env) for reproducibility. Raises if neither is set.
        """
        env = os.environ if env is None else env
        resolved = self.model_identifier or env.get("OPENROUTER_MODEL")
        if not resolved:
            raise ConfigError(
                "No model configured: set model.model_identifier in the YAML or the "
                "OPENROUTER_MODEL environment variable."
            )
        return resolved


class ScaffoldCfg(_Strict):
    archetype: str  # validated against the live scaffold REGISTRY
    params: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _archetype_in_registry(self) -> "ScaffoldCfg":
        from harness.scaffolds import REGISTRY
        from harness.scaffolds.prompt_library import load_prompt_archetypes

        load_prompt_archetypes()
        if self.archetype not in REGISTRY:
            raise ValueError(
                f"unknown scaffold archetype '{self.archetype}'. "
                f"Registered archetypes: {sorted(REGISTRY)}"
            )
        return self


# Delphi listMarkets category slugs (API values). UI labels differ slightly —
# e.g. "crypto" displays as "Crypto/Web3" on Delphi.
DELPHI_CATEGORIES = frozenset(
    {
        "crypto",
        "culture",
        "economics",
        "finance",
        "gaming",
        "miscellaneous",
        "politics",
        "sports",
        "tech",
        "weather",
    }
)

# Display names matching the Delphi app category chips.
DELPHI_CATEGORY_LABELS: dict[str, str] = {
    "crypto": "Crypto/Web3",
    "culture": "Culture",
    "economics": "Economics",
    "finance": "Finance",
    "gaming": "Gaming",
    "miscellaneous": "Miscellaneous",
    "politics": "Politics",
    "sports": "Sports",
    "tech": "Tech",
    "weather": "Weather",
}


class MarketSelectionCfg(_Strict):
    mode: Literal["filter", "explicit"] = "filter"
    status: Literal["open"] = "open"
    # Empty = all categories. Multi-select; SDK is queried once per category.
    categories: list[str] = Field(default_factory=list)
    # Case-insensitive substrings of market question. When non-empty, ONLY matching
    # markets are kept (still allowed from outside selected categories via a scan).
    keywords: list[str] = Field(default_factory=list)
    # mixed (default) alternates most-liquid and soonest-closing markets so short-dated
    # markets surface; liquidity / created / closes_soon rank by that one order only.
    order_by: Literal["mixed", "liquidity", "created", "closes_soon"] = "mixed"
    # Optional window: only markets closing within this many hours. None = no window.
    max_hours_to_close: int | None = Field(None, ge=1)
    # None = do not filter. True (default) = verifiable settlement only — daily
    # gold/BTC/price markets are verifiable; legacy non-verifiable markets are excluded.
    verifiable: bool | None = True
    limit: int = Field(20, ge=1, le=100)
    market_ids: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _migrate_legacy_category(cls, data: Any) -> Any:
        """Accept legacy `category: str | null` YAML and fold it into `categories`."""
        if not isinstance(data, dict):
            return data
        out = dict(data)
        legacy = out.pop("category", None)
        if "categories" not in out and legacy:
            out["categories"] = [legacy]
        return out

    @model_validator(mode="after")
    def _explicit_needs_ids(self) -> "MarketSelectionCfg":
        if self.mode == "explicit" and not self.market_ids:
            raise ValueError(
                "market_selection.mode='explicit' requires non-empty market_ids"
            )
        bad = sorted({c for c in self.categories if c not in DELPHI_CATEGORIES})
        if bad:
            raise ValueError(
                f"unknown market_selection.categories {bad}; "
                f"allowed: {sorted(DELPHI_CATEGORIES)}"
            )
        # Normalize keywords: strip empties, preserve order, drop dupes (case-insensitive).
        seen: set[str] = set()
        cleaned: list[str] = []
        for raw in self.keywords:
            kw = (raw or "").strip()
            if not kw:
                continue
            key = kw.lower()
            if key in seen:
                continue
            seen.add(key)
            cleaned.append(kw)
        self.keywords = cleaned
        return self


class RiskCfg(_Strict):
    max_trade_usdc: float = Field(gt=0)
    max_position_per_market_usdc: float = Field(gt=0)
    # Distinct market addresses with positive shares. Unlike max_buys, this is a
    # concurrent exposure limit: fully exiting a market frees its slot.
    max_open_markets: int = Field(8, ge=-1)
    # Separate caps so exits don't eat the "new positions" budget. -1 = unlimited.
    max_buys: int = Field(3, ge=-1)
    max_sells: int = Field(-1, ge=-1)  # default unlimited — don't punish risk reduction
    # Session = one continuous `watch` process. This does not reset between
    # wakes. -1 = unlimited.
    max_session_buys: int = Field(50, ge=-1)
    slippage_pct: float = Field(2.0, ge=0, le=100)
    # Smallest buy the gate lets through. A market with less room than this under its
    # position cap is shown as not buyable.
    min_trade_usdc: float = Field(1.0, ge=0)
    # The portfolio baseline every agent starts from. For paper this seeds the
    # VirtualPortfolio; for real money it's overridden on the Run by a one-time
    # snapshot of the wallet's actual USDC at run start, so
    # % return is comparable across money models. It is not a spend ceiling.
    starting_capital_usdc: float = Field(10_000.0, gt=0)

    @model_validator(mode="before")
    @classmethod
    def _legacy_max_trades(cls, data: Any) -> Any:
        """YAML `max_trades` (pre-split) maps to `max_buys`. Ignored if `max_buys` is set."""
        if not isinstance(data, dict):
            return data
        data = dict(data)
        legacy = data.pop("max_trades", None)
        if "max_buys" not in data and legacy is not None:
            data["max_buys"] = legacy
        return data

    @model_validator(mode="after")
    def _min_trade_fits_caps(self) -> "RiskCfg":
        # Otherwise every buy is rejected as below_minimum / every market shows full.
        for cap in ("max_trade_usdc", "max_position_per_market_usdc"):
            if self.min_trade_usdc > getattr(self, cap):
                raise ValueError(
                    f"risk.min_trade_usdc ({self.min_trade_usdc}) exceeds risk.{cap} "
                    f"({getattr(self, cap)}); no buy could pass the risk gate"
                )
        return self


class PaperCfg(_Strict):
    # The portfolio baseline is risk.starting_capital_usdc; this field is not read
    # by the runner.
    starting_cash_usdc: float = Field(1000.0, gt=0)


class LoggingCfg(_Strict):
    backend: Literal["sqlite", "postgres"] = "sqlite"
    sqlite_path: str = "./data/harness.db"
    export_jsonl: bool = True
    tags: list[str] = Field(default_factory=list)


class MemoryCfg(_Strict):
    """Agent learning: reflect on settled trades (won/lost) and curate a journal.
    """

    enabled: bool = False                             # experimental, opt-in: extra LLM spend
    journal_path: str | None = None                  # default: <db dir>/journal/<agent_name>.journal.md
    min_trade_usdc: float = Field(0.0, ge=0)         # "significant": only reflect on fills >= this
    max_chars: int = Field(4000, ge=200)            # bound the journal; curate/prune to fit
    max_trades_per_reflection: int = Field(20, ge=1)  # cap resolved markets (cases) per reflection
    # Reflection may web-search the market's data sources for the settled figure, so it can
    # compare what the agent believed with what actually decided the market.
    reflection_web_search: bool = True
    # Experimental: on each decision, also ask the same prompt WITHOUT the journal (in
    # parallel, never executed) so the journal's effect is measured on the same moment.
    # Doubles decision-call spend while the journal is non-empty.
    shadow_without_journal: bool = False
    # Share of compared decisions that get a SECOND no-journal answer, measuring how often
    # two answers disagree from sampling randomness alone (the comparison's noise floor).
    shadow_noise_rate: float = Field(0.2, ge=0.0, le=1.0)
    # Start this agent from another agent's journal (by agent name, default journal
    # location under the same db dir). Copied once, only while this agent has no journal.
    seed_from: str | None = None


# Settings added after configs were already fingerprinted. Left out of the hash while at
# their default so existing configs keep their identity (and their fleet history).
_HASH_OMIT_IF_DEFAULT: dict[str, tuple[str, ...]] = {
    "memory": ("reflection_web_search", "shadow_without_journal", "shadow_noise_rate", "seed_from"),
    "model": ("max_spend_usd",),
    "watch": ("position_review_seconds", "cadence"),
}


class WatchCfg(_Strict):
    """Continuous (daemon) mode knobs. All defaulted, so `harness run` is unaffected.

    Only consulted by `harness watch`; a one-shot `harness run` ignores it entirely.
    """

    poll_interval_seconds: int = Field(60, ge=1)         # how often to re-check prices
    price_move_points: float = Field(0.10, gt=0, le=1)   # absolute prob-point swing that wakes a run
    timer_seconds: int = Field(43200, ge=1)              # heartbeat re-eval (default 12h)
    # While the agent holds a position, re-check it this often (null = off; #50).
    position_review_seconds: int | None = Field(1800, ge=1)
    evaluate_on_start: bool = True                       # run once immediately on launch
    max_cycles: int | None = Field(24, ge=1)             # stop after N evaluations (None = forever)
    max_runtime_seconds: int | None = Field(43200, ge=1)  # wall-clock cap for the session
    min_wake_interval_seconds: int = Field(900, ge=0)    # cooldown between evaluations
    # Ignored: kept only so saved configs still load. The opt-out is the server's
    # HARNESS_ALLOW_INDEFINITE environment variable now (#141).
    allow_indefinite: bool = False
    # How the run was launched. None = not recorded (older configs, CLI). The launch form
    # writes it, so it no longer has to read `max_cycles: null` as "continuous" (#143).
    cadence: Literal["one-shot", "timed", "continuous"] | None = None


class DisplayCfg(_Strict):
    """Cosmetic identity for the public leaderboard. All optional with
    deterministic fallbacks, so an un-decorated config still renders correctly.
    Never required for correctness.
    """

    label: str | None = None              # display name (falls back to agent.name)
    color: str | None = None              # hex line color (falls back to a deterministic hash)
    avatar: str | None = None             # logo key/url (falls back to model->provider logo)
    show_address: bool = False            # opt-in to expose the wallet address publicly


def is_live_mode(mode: str | None) -> bool:
    """True if `mode` denotes a real on-chain trade rather than paper simulation.
    """
    return mode == "live"


DEFAULT_MAX_STEPS = 10
MAX_STEPS_LIMIT = 30
MAX_CONTINUOUS_RUNTIME_SECONDS = 24 * 3600
# Competitions launched by the leaderboard's competition router may run up to 60 days.
MAX_COMPETITION_RUNTIME_SECONDS = 60 * 86400


def configured_max_steps(config: "HarnessConfig") -> int:
    """Effective per-evaluation step cap; omitted params default to 10, not unlimited."""
    raw = config.scaffold.params.get("max_steps", DEFAULT_MAX_STEPS)
    try:
        return int(raw)
    except (TypeError, ValueError):
        return DEFAULT_MAX_STEPS


def server_allows_indefinite() -> bool:
    """The server-side opt-out (#141): only the operator's environment can turn it on."""
    return os.environ.get("HARNESS_ALLOW_INDEFINITE", "").strip().lower() in ("1", "true", "yes")


def assert_max_steps_bounds(config: "HarnessConfig") -> None:
    """Refuse a launch whose max_steps is outside 1-30 (#142). No opt-out."""
    steps = configured_max_steps(config)
    if not 1 <= steps <= MAX_STEPS_LIMIT:
        raise ConfigError(f"scaffold.params.max_steps must be 1-{MAX_STEPS_LIMIT}, got {steps}")


def assert_continuous_session_bounds(
    config: "HarnessConfig", *, max_runtime_seconds: int = MAX_CONTINUOUS_RUNTIME_SECONDS
) -> None:
    """Refuse a continuous session that would run unbounded without an explicit opt-in.

    YAML may still load unlimited values (saved library files stay readable). Every
    continuous launch path calls this so a sep_15-style week-long burn cannot start.
    max_steps must be 1-30 always; the other limits can be lifted only by the server's
    HARNESS_ALLOW_INDEFINITE, never by the config.
    """
    assert_max_steps_bounds(config)
    if server_allows_indefinite():
        return
    opt_out = "(or set HARNESS_ALLOW_INDEFINITE on the server)"
    watch = config.watch
    problems: list[str] = []
    if config.risk.max_open_markets < 0:
        problems.append(f"risk.max_open_markets=-1 {opt_out}")
    if is_live_mode(config.mode) and watch.min_wake_interval_seconds <= 0:
        problems.append(f"watch.min_wake_interval_seconds=0 on a live continuous agent {opt_out}")
    # The session spend cap (#140) waits on the hard spend caps in #100.
    if watch.max_cycles is None:
        problems.append(f"{config.mode} continuous requires watch.max_cycles {opt_out}")
    if watch.max_runtime_seconds is None:
        problems.append(f"{config.mode} continuous requires watch.max_runtime_seconds {opt_out}")
    elif watch.max_runtime_seconds > max_runtime_seconds:
        problems.append(
            f"watch.max_runtime_seconds must be at most {max_runtime_seconds} "
            f"({max_runtime_seconds // 3600}h) {opt_out}"
        )
    if problems:
        raise ConfigError("continuous session is unbounded:\n  - " + "\n  - ".join(problems))


class HarnessConfig(_Strict):
    agent: AgentCfg
    # The chain. The TS sidecar must be on the same network (else NetworkMismatchError).
    network: Literal["testnet", "mainnet"] = "testnet"
    # Execution axis, orthogonal to `network`: paper = simulated fills; live = real tx.
    # The four states are network × mode (e.g. "mainnet" + "live" = REAL MONEY).
    mode: Literal["paper", "live"] = "paper"
    # Real-money acknowledgement: a mainnet live run refuses to start unless this is true
    # (set deliberately in YAML, or by the dashboard's typed-MAINNET confirmation).
    mainnet_ack: bool = False
    # Leaderboard only: a wallet label resolved (via the git-ignored wallet manifest)
    # to a dedicated sidecar base_url so N agents can trade live concurrently, each on its
    # own wallet. None = today's single-shared-sidecar behaviour (the default everywhere else).
    wallet: str | None = None
    model: ModelCfg
    scaffold: ScaffoldCfg
    market_selection: MarketSelectionCfg = Field(default_factory=MarketSelectionCfg)
    risk: RiskCfg
    paper: PaperCfg = Field(default_factory=PaperCfg)
    logging: LoggingCfg = Field(default_factory=LoggingCfg)
    watch: WatchCfg = Field(default_factory=WatchCfg)
    memory: MemoryCfg = Field(default_factory=MemoryCfg)
    display: DisplayCfg = Field(default_factory=DisplayCfg)

    def canonical_dict(self) -> dict[str, Any]:
        """Deterministic, JSON-serializable view of the validated config."""
        return self.model_dump(mode="json")

    def config_hash(self) -> str:
        """sha256 of the canonical JSON — stable across runs of the same config."""
        d = self.canonical_dict()
        for section, keys in _HASH_OMIT_IF_DEFAULT.items():
            block = d.get(section) or {}
            fields = type(getattr(self, section)).model_fields
            for k in keys:
                if k in block and block[k] == fields[k].default:
                    del block[k]
        canonical = json.dumps(d, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _format_validation_error(path: Path, err: ValidationError) -> str:
    lines = [f"Invalid config: {path}"]
    for e in err.errors():
        loc = ".".join(str(p) for p in e["loc"]) or "<root>"
        lines.append(f"  - {loc}: {e['msg']}")
    return "\n".join(lines)


def load_config(path: str | Path) -> HarnessConfig:
    """Load + validate a YAML config. Raises ConfigError with a readable message."""
    p = Path(path)
    if not p.exists():
        raise ConfigError(f"Config file not found: {p}")
    try:
        raw = yaml.safe_load(p.read_text())
    except yaml.YAMLError as e:
        raise ConfigError(f"Could not parse YAML in {p}:\n  {e}") from e
    if raw is None:
        raise ConfigError(f"Config file is empty: {p}")
    if not isinstance(raw, dict):
        raise ConfigError(f"Config root must be a mapping, got {type(raw).__name__}: {p}")
    try:
        return HarnessConfig.model_validate(raw)
    except ValidationError as e:
        raise ConfigError(_format_validation_error(p, e)) from e
