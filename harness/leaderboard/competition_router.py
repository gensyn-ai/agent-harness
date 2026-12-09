import time
from pathlib import Path
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, ValidationError

from harness import batch, wallets
from harness.api import credentials, sidecar
from harness.api.deps import Settings, get_settings, require_auth
from harness.config import (
    MAX_COMPETITION_RUNTIME_SECONDS,
    MAX_COMPETITION_SESSION_SPEND_USD,
    ConfigError,
    HarnessConfig,
    assert_continuous_session_bounds,
    is_live_mode,
    load_config,
)
from harness.delphi.client import DelphiError, Health, HttpDelphiClient
from harness.leaderboard import fleet
from harness.store.repository import Repository

"""
Local-competition control plane for the leaderboard.

Turns the leaderboard from a read-only viewer into a self-serve competition host.
The heavy lifting (credentials, config validate/save, sidecar lifecycle) is reused from the dashboard's `control` router,
which the writable leaderboard app mounts alongside this one.
"""

router = APIRouter(tags=["competition"])

# How long to wait for a freshly-started sidecar to report healthy before giving up.
_SIDECAR_WAIT_S = 15.0


# --------------------------------------------------------------------------- schemas
class AgentStatusItem(BaseModel):
    name: str
    mode: str
    network: str
    running: bool
    pid: Optional[int] = None


class CompetitionStatus(BaseModel):
    credentials_configured: bool
    sidecar_up: bool
    roster_exists: bool
    settle_mark_running: bool
    agents: list[AgentStatusItem] = Field(default_factory=list)


class LaunchCompetitionRequest(BaseModel):
    # Each entry is a canonical HarnessConfig dict (the roster builder bakes the chosen
    # mode/model/archetype into it, exactly like the dashboard's launch payload).
    agents: list[dict]
    # Fleet-level choices, applied to EVERY agent for a fair race: one chain and one
    # starting capital across the whole competition (the roster builder no longer lets
    # individual agents diverge on these). `mode` (paper/live) stays per-agent.
    network: Literal["testnet", "mainnet"] = "testnet"
    mainnet_ack: bool = False
    starting_capital_usdc: float = Field(10_000.0, gt=0)
    # How long the competition runs. Stamped on every agent as max_runtime_seconds (the real
    # stop) and max_cycles (a backstop: at most one wake per 15 min = 96 per day).
    duration_days: int = Field(3, ge=1, le=60)
    # Model spend each agent may use over the whole competition (its session cap, #100).
    agent_spend_cap_usd: float = Field(100.0, gt=0, le=MAX_COMPETITION_SESSION_SPEND_USD)


# --------------------------------------------------------------------------- helpers
def _credentials_configured() -> bool:
    """An LLM key plus at least one network's wallet/API creds — enough to run agents."""
    s = credentials.configured_status()
    return s.get("openrouter_configured") and bool(
        s.get("testnet_configured") or s.get("mainnet_configured")
    )


def _reject_unacked_mainnet(cfg: HarnessConfig) -> None:
    if cfg.network == "mainnet" and is_live_mode(cfg.mode) and not cfg.mainnet_ack:
        raise HTTPException(
            status_code=422,
            detail=f"mainnet live agent '{cfg.agent.name}' requires `mainnet_ack: true` "
            "(this trades REAL money)",
        )


def _has_runs(db_path: str) -> bool:
    if not Path(db_path).exists():
        return False
    repo = Repository.from_sqlite(db_path)
    try:
        return bool(repo.list_runs())
    finally:
        repo.engine.dispose()


def _running_sidecar_network(base_url: str) -> Optional[str]:
    """The network an already-running sidecar reports, or None if it can't be reached —
    used to refuse launching a roster against a sidecar stuck on the wrong chain."""
    client = HttpDelphiClient(base_url=base_url)
    try:
        return client.health().network
    except DelphiError:
        return None
    finally:
        client.close()


def _wallet_health(base_url: str) -> Health:
    """Read a sidecar's wallet balances (its own `Health`). Split out so the funding
    preflight can be exercised offline by monkeypatching this one call."""
    client = HttpDelphiClient(base_url=base_url)
    try:
        return client.health()
    finally:
        client.close()


def _preflight_live_funding(
    items: list[batch.FleetItem],
    *,
    settings: Settings,
    manifest: dict,
    starting_capital_usdc: float,
) -> None:
    """Block the launch (400) up front if the live agent can't actually deploy the fleet's
    starting capital — instead of the daemon dying silently at its first wake.

    For each live agent, read its wallet from the sidecar it will trade on (the shared default,
    or its pooled sidecar when wallet-labelled). A live agent needs ETH for gas AND at least the
    fleet starting capital in USDC, so every agent really starts the race with comparable money.
    (Only enforced at launch: a *running* agent's balance legitimately drops below the baseline as
    it buys, so restarts use the lighter non-zero `FundingError` guard, not this one.)"""
    for label, cfg in items:
        if not is_live_mode(cfg.mode):
            continue
        entry = wallets.resolve(cfg.wallet, manifest)
        base = entry.base_url if entry else settings.sidecar_base_url
        try:
            h = _wallet_health(base)
        except DelphiError as e:
            raise HTTPException(
                status_code=400,
                detail=f"could not read the wallet balance for live agent '{label}' "
                f"(sidecar {base}): {e}. Is the sidecar up on the right network?",
            )
        if h.eth <= 0:
            raise HTTPException(
                status_code=400,
                detail=f"live agent '{label}' wallet {h.wallet_address} has no ETH for gas "
                f"(eth={h.eth}). Fund it, then retry.",
            )
        if h.token < starting_capital_usdc:
            raise HTTPException(
                status_code=400,
                detail=f"live agent '{label}' wallet {h.wallet_address} holds {h.token} USDC, "
                f"below the competition's starting capital of {starting_capital_usdc} USDC. "
                "Fund the wallet to at least that amount, or lower the starting capital, then retry.",
            )


def _ensure_sidecar(settings: Settings, *, network: str, allow_trades: bool) -> None:
    """Bring the shared sidecar up (idempotent) and wait for health, so the first agent
    wake doesn't immediately error on a connection-refused. Pooled (per-wallet) sidecars
    are user-managed via the wallet manifest + `deploy/leaderboard_pool.py`; we still
    require the default one for any paper agents."""
    base = settings.sidecar_base_url
    if sidecar.is_healthy(base):
        # An already-running sidecar on the wrong chain would make every agent abort with a
        # NetworkMismatchError at its first wake — refuse up front with a clear message.
        running = _running_sidecar_network(base)
        if running and running.lower() != network.lower():
            raise HTTPException(
                status_code=409,
                detail=f"a sidecar is already running on network '{running}', but this roster "
                f"needs '{network}'. Stop it (or switch its DELPHI_NETWORK) and retry.",
            )
        return
    try:
        sidecar.start(settings.db_path, base, allow_trades=allow_trades, network=network)
    except (RuntimeError, FileNotFoundError) as e:
        raise HTTPException(status_code=409, detail=f"could not start the sidecar: {e}")
    deadline = _SIDECAR_WAIT_S
    while deadline > 0 and not sidecar.is_healthy(base):
        time.sleep(0.5)
        deadline -= 0.5
    if not sidecar.is_healthy(base):
        raise HTTPException(
            status_code=409,
            detail="the sidecar did not become healthy in time — check data/sidecar.log",
        )


def _status(settings: Settings) -> CompetitionStatus:
    agents: list[AgentStatusItem] = []
    for p in fleet.list_roster(settings.configs_dir):
        # Cheap field read, not a full validating load — `_status` runs on every status poll.
        name, mode, network = fleet.read_identity(p)
        running, pid = fleet.agent_status(settings.db_path, name)
        agents.append(
            AgentStatusItem(name=name, mode=mode, network=network, running=running, pid=pid)
        )
    sm_running, _ = fleet.settle_mark_status(settings.db_path)
    return CompetitionStatus(
        credentials_configured=_credentials_configured(),
        sidecar_up=sidecar.is_healthy(settings.sidecar_base_url),
        roster_exists=bool(agents) or _has_runs(settings.db_path),
        settle_mark_running=sm_running,
        agents=agents,
    )


# --------------------------------------------------------------------------- routes
@router.get("/competition/status", response_model=CompetitionStatus)
def competition_status(settings: Settings = Depends(get_settings)) -> CompetitionStatus:
    """The single gate signal the UI reads: are creds set, is the sidecar up, does a
    roster already exist, and what's each agent's run state. Unauthenticated (booleans +
    public status only), same posture as `/credentials/status`."""
    return _status(settings)


@router.post(
    "/competition/launch", response_model=CompetitionStatus, dependencies=[Depends(require_auth)]
)
def launch_competition(
    req: LaunchCompetitionRequest, settings: Settings = Depends(get_settings)
) -> CompetitionStatus:
    """Validate the roster, bring the sidecar up, refuse the launch if the shared live wallet
    can't cover the fleet starting capital, then persist each agent to the
    roster dir and start one detached watch daemon per agent plus the settle/mark loop.
    Network and starting capital are fleet-level (stamped onto every agent here) so the
    competition is a fair, single-chain race."""
    if not req.agents:
        raise HTTPException(status_code=400, detail="no agents provided")

    items: list[batch.FleetItem] = []
    for raw in req.agents:
        try:
            cfg = HarnessConfig.model_validate(raw)
        except ValidationError as e:
            raise HTTPException(
                status_code=422,
                detail=f"invalid agent config: {e.errors()[0].get('msg', 'validation error')}",
            )
        # Fleet-level overrides: one chain + one starting capital for the whole roster,
        # regardless of what the per-agent dict carried.
        cfg.network = req.network
        cfg.mainnet_ack = req.mainnet_ack
        cfg.risk.starting_capital_usdc = req.starting_capital_usdc
        cfg.paper.starting_cash_usdc = req.starting_capital_usdc  # keep the deprecated mirror in sync
        cfg.watch.max_runtime_seconds = req.duration_days * 86400
        cfg.watch.max_cycles = req.duration_days * 96
        cfg.watch.max_session_spend_usd = req.agent_spend_cap_usd
        # A competition agent stays up for the whole competition, trades or not.
        cfg.watch.max_idle_evaluations = None
        items.append((cfg.agent.name, cfg))

    # Distinct names AND distinct sanitised stems (the PID/roster files are keyed by stem).
    stems = [fleet._safe(name) for name, _ in items]
    if len(set(stems)) != len(stems):
        raise HTTPException(
            status_code=400, detail="agent names must be unique (after sanitisation)"
        )

    manifest = wallets.load_manifest()
    try:
        batch.resolve_modes(items, manifest=manifest)
    except batch.BatchError as e:
        raise HTTPException(status_code=400, detail=str(e))
    for _, cfg in items:
        _reject_unacked_mainnet(cfg)
        # Each agent is a `harness watch` daemon, which runs this same check; failing here
        # gives a 422 instead of a daemon that dies right after it starts.
        try:
            assert_continuous_session_bounds(
                cfg, max_runtime_seconds=MAX_COMPETITION_RUNTIME_SECONDS, competition=True
            )
        except ConfigError as e:
            raise HTTPException(status_code=422, detail=f"{cfg.agent.name}: {e}")

    # The host brings up exactly ONE shared sidecar on the fleet's chosen network. Every agent
    # was stamped with `req.network` above, so there's no cross-agent divergence to guard against.
    has_live = any(is_live_mode(cfg.mode) for _, cfg in items)
    _ensure_sidecar(settings, network=req.network, allow_trades=has_live)

    # With the sidecar up (so balances are readable) but before any daemon spawns, refuse the
    # launch if the live agent can't cover the fleet starting capital — a fair-start guard.
    if has_live:
        _preflight_live_funding(
            items,
            settings=settings,
            manifest=manifest,
            starting_capital_usdc=req.starting_capital_usdc,
        )

    for name, cfg in items:
        cfg.logging.sqlite_path = settings.db_path  # land in the competition DB
        path = fleet.save_agent_config(settings.configs_dir, cfg)
        try:
            fleet.launch_agent(path, settings.db_path, name)
        except RuntimeError:
            pass  # this agent's daemon is already running — leave it be
    try:
        fleet.start_settle_mark(settings.db_path, sidecar_url=settings.sidecar_base_url)
    except RuntimeError:
        pass  # already running

    return _status(settings)


@router.post(
    "/competition/stop", response_model=CompetitionStatus, dependencies=[Depends(require_auth)]
)
def stop_competition(settings: Settings = Depends(get_settings)) -> CompetitionStatus:
    """Stop every agent daemon and the settle/mark loop. The roster YAML is kept so the
    competition can be resumed."""
    for p in fleet.list_roster(settings.configs_dir):
        name, _, _ = fleet.read_identity(p)
        fleet.stop_agent(settings.db_path, name)
    fleet.stop_settle_mark(settings.db_path)
    return _status(settings)


@router.post(
    "/competition/reset", response_model=CompetitionStatus, dependencies=[Depends(require_auth)]
)
def reset_competition(settings: Settings = Depends(get_settings)) -> CompetitionStatus:
    """Full wipe — the irreversible counterpart to `/stop`. Stops every agent daemon and the
    settle/mark loop, then deletes ALL competition data: trajectory rows (runs/steps/trades/
    equity), the saved roster YAML, per-agent runtime files, and curated journals. Credentials
    are deliberately kept, so the resulting empty status sends the gate back to the roster
    builder (or the credential wizard, if creds also happen to be gone)."""
    # 1. Stop everything still running (best-effort; a missing PID file is a no-op).
    for p in fleet.list_roster(settings.configs_dir):
        name, _, _ = fleet.read_identity(p)
        fleet.stop_agent(settings.db_path, name)
    fleet.stop_settle_mark(settings.db_path)

    # 2. Wipe the competition DB so the board empties and no roster is inferred from old runs.
    if Path(settings.db_path).exists():
        repo = Repository.from_sqlite(settings.db_path)
        try:
            repo.reset_all()
        finally:
            repo.engine.dispose()

    # 3. Drop the saved roster + per-agent runtime + curated journals (a clean slate).
    fleet.delete_roster(settings.configs_dir)
    fleet.clear_agent_runtime(settings.db_path)
    fleet.clear_journals(settings.db_path)

    return _status(settings)


@router.post(
    "/competition/agents/{name}/start",
    response_model=CompetitionStatus,
    dependencies=[Depends(require_auth)],
)
def start_agent(name: str, settings: Settings = Depends(get_settings)) -> CompetitionStatus:
    """(Re)start one agent from the saved roster. Revives the shared sidecar and the
    settle/mark loop too, so a restart after a full stop restores mark-to-market — not just
    the agent process (a per-agent start is the only restart path once a roster exists)."""
    path = fleet.config_path(settings.configs_dir, name)
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"no such agent in roster: {name}")
    # Bring the shared sidecar back up (idempotent) on the agent's network so the first wake
    # doesn't error on connection-refused. Pooled (wallet-labelled) agents use their own
    # user-managed sidecar, so we only ensure the default one for wallet-less agents.
    try:
        cfg: Optional[HarnessConfig] = load_config(path)
    except Exception:  # noqa: BLE001 — a broken file still gets a clear launch error below
        cfg = None
    if cfg is not None and not cfg.wallet:
        _ensure_sidecar(settings, network=cfg.network, allow_trades=is_live_mode(cfg.mode))
    try:
        fleet.launch_agent(path, settings.db_path, name)
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e))
    try:
        fleet.start_settle_mark(settings.db_path, sidecar_url=settings.sidecar_base_url)
    except RuntimeError:
        pass  # already running
    return _status(settings)


@router.post(
    "/competition/agents/{name}/stop",
    response_model=CompetitionStatus,
    dependencies=[Depends(require_auth)],
)
def stop_agent(name: str, settings: Settings = Depends(get_settings)) -> CompetitionStatus:
    fleet.stop_agent(settings.db_path, name)
    return _status(settings)
