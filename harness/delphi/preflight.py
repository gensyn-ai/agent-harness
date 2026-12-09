import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

import httpx

"""
Launch-time credential preflight for the dashboard.

A read-only "are these credentials actually valid?" probe for the active network —
hit the Delphi REST API `/markets` with the network's `X-API-Key` and read the HTTP
status. 2xx = the key authenticates; 401/403 = a definitively bad key.

Why this is a direct REST call and not routed through the TS sidecar (which normally
owns all chain access): the sidecar may not be running yet at dashboard launch, and
this is a read-only REST *auth* check — no chain RPC, no signing, no bigint amounts —
so it doesn't actually cross the Python/TS boundary the sidecar exists to guard.

Credentials are read from `os.environ` only (never by opening `.env` — env is injected
by the runtime at launch), so the value seen here is whatever the dashboard started with.
"""

# Mirror of the SDK's NETWORK_DEFAULTS api base URLs (services/delphi-svc — DelphiClient.js).
# Kept here so the preflight can resolve the API endpoint without the sidecar up. If the
# SDK defaults drift, update both (or set DELPHI_API_BASE_URL to override, as the SDK does).
_API_BASE: dict[str, str] = {
    "testnet": "https://delphi-api.gensyn.ai/",
    "mainnet": "https://api.delphi.fyi/",
}


@dataclass
class PreflightOutcome:
    status: str   # "ok" | "invalid" | "not_configured" | "unreachable"
    detail: str


def api_key_for(network: str) -> str | None:
    """The Delphi API access key for `network`, by name from env (one name per network, no
    fallback — matching the sidecar's _resolve_creds)."""
    if network == "mainnet":
        return os.environ.get("MAINNET_API_KEY")
    return os.environ.get("TESTNET_API_KEY")


def wallet_key_for(network: str) -> str | None:
    """The wallet private key for `network`, by name from env (one name per network, no
    fallback — mirrors api_key_for and the sidecar's _resolve_creds)."""
    if network == "mainnet":
        return os.environ.get("MAINNET_WALLET_PRIVATE_KEY")
    return os.environ.get("TESTNET_WALLET_PRIVATE_KEY")


def is_configured(network: str) -> bool:
    """True when BOTH credentials a network needs are present: the API access key (what the
    launch-gate probe checks) and the wallet private key (what the sidecar needs to boot).
    Presence only — validity is the preflight probe's job. This is the single notion of
    "configured" shared by the gate's network resolution and the dashboard's selector, so the
    two can't disagree (e.g. a network the selector calls configured that the gate then can't
    actually probe, or vice versa)."""
    return bool(api_key_for(network)) and bool(wallet_key_for(network))


def resolve_active_network(sidecar_network: str | None) -> str:
    """The network whose credentials the launch gate should validate.

    If the sidecar is up, its chain is authoritative. Otherwise honour an explicit
    DELPHI_NETWORK; failing that, prefer a fully-configured network so a setup that only has
    mainnet creds isn't hard-blocked for a testnet key it never intended to use. Default to
    testnet (the safe path) when nothing is configured — the gate then blocks on the testnet
    key, which is the right thing to tell an unconfigured operator."""
    if sidecar_network:
        return sidecar_network.lower()
    explicit = os.environ.get("DELPHI_NETWORK")
    if explicit:
        return explicit.lower()
    if is_configured("testnet"):
        return "testnet"
    if is_configured("mainnet"):
        return "mainnet"
    return "testnet"


def api_base_for(network: str) -> str:
    return os.environ.get("DELPHI_API_BASE_URL") or _API_BASE.get(network, _API_BASE["testnet"])


def _http_probe(base_url: str, api_key: str) -> PreflightOutcome:
    url = base_url.rstrip("/") + "/markets"
    try:
        resp = httpx.get(
            url,
            params={"status": "open", "limit": 1},
            headers={"X-API-Key": api_key, "Accept": "application/json"},
            timeout=8.0,
        )
    except httpx.HTTPError as e:
        # Couldn't reach the API — can't conclude the key is bad. Fail open upstream.
        return PreflightOutcome("unreachable", f"could not reach {base_url}: {e}")
    if resp.status_code in (401, 403):
        return PreflightOutcome("invalid", f"the Delphi API rejected the key ({resp.status_code})")
    if resp.status_code >= 400:
        # 5xx / unexpected — not a credential verdict; treat as unreachable (fail open).
        return PreflightOutcome("unreachable", f"the Delphi API returned {resp.status_code}")
    return PreflightOutcome("ok", "credentials accepted by the Delphi API")


# `probe` is injectable so tests exercise the verdict logic without a network call.
def check_credentials(
    network: str,
    *,
    probe: Callable[[str, str], PreflightOutcome] = _http_probe,
) -> PreflightOutcome:
    key = api_key_for(network)
    if not key:
        return PreflightOutcome("not_configured", f"no Delphi API access key is set for {network}")
    return probe(api_base_for(network), key)


def probe_api_key(
    network: str,
    api_key: str,
    *,
    probe: Callable[[str, str], PreflightOutcome] | None = None,
) -> PreflightOutcome:
    """Read-only check that a *given* `api_key` (not necessarily the one in env) authenticates
    against `network`'s Delphi REST API — the programmatic form of FUNDING.md's
    `curl -H "X-API-Key: …" .../markets`. Lets the dashboard test keys a user just typed,
    before they're saved. `probe` is resolved at call time so tests can monkeypatch `_http_probe`."""
    return (probe or _http_probe)(api_base_for(network), api_key)


# --------------------------------------------------------------------------- SDK version
# The sidecar prices markets through the Delphi SDK, and an SDK that does not know a
# contract system returns its markets without a price (#112). Dependabot opens a PR for
# every release; this check says so at startup when the installed copy is behind.
SDK_PACKAGE = "@gensyn-ai/gensyn-delphi-sdk"
_SDK_DIR = Path(__file__).resolve().parents[2] / "services" / "delphi-svc"
_NPM_LATEST_URL = f"https://registry.npmjs.org/{SDK_PACKAGE}/latest"
_SDK_CACHE_SECONDS = 3600.0
_sdk_cache: Optional[tuple[float, "SdkStatus"]] = None


@dataclass
class SdkStatus:
    installed: Optional[str]   # version in the sidecar's node_modules; None = not installed
    latest: Optional[str]      # npm `latest`; None = the registry could not be reached
    behind: bool               # installed is older than latest
    detail: str


def installed_sdk_version(sidecar_dir: Path = _SDK_DIR) -> Optional[str]:
    try:
        pkg = sidecar_dir / "node_modules" / SDK_PACKAGE / "package.json"
        return str(json.loads(pkg.read_text())["version"])
    except (OSError, ValueError, KeyError):
        return None


def _npm_latest() -> Optional[str]:
    try:
        resp = httpx.get(_NPM_LATEST_URL, timeout=5.0, headers={"Accept": "application/json"})
        resp.raise_for_status()
        return str(resp.json()["version"])
    except (httpx.HTTPError, ValueError, KeyError):
        return None


def _version_key(v: str) -> tuple[int, ...]:
    out: list[int] = []
    for part in v.split("-")[0].split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        out.append(int(digits) if digits else 0)
    return tuple(out)


def sdk_status(
    *,
    installed: Callable[[], Optional[str]] = installed_sdk_version,
    latest: Callable[[], Optional[str]] = _npm_latest,
    use_cache: bool = True,
) -> SdkStatus:
    """Installed Delphi SDK against npm `latest`. Never raises: an unreachable registry
    is reported, not treated as "up to date" or as a failure."""
    global _sdk_cache
    if use_cache and _sdk_cache and time.monotonic() - _sdk_cache[0] < _SDK_CACHE_SECONDS:
        return _sdk_cache[1]
    have, newest = installed(), latest()
    if have is None:
        status = SdkStatus(None, newest, False, "the Delphi SDK is not installed in services/delphi-svc")
    elif newest is None:
        status = SdkStatus(have, None, False, f"Delphi SDK {have}; could not reach npm to compare")
    elif _version_key(have) < _version_key(newest):
        status = SdkStatus(
            have, newest, True,
            f"Delphi SDK {have} is behind npm latest {newest}. Markets from newer contracts "
            "can come back without a price. Update services/delphi-svc (merge the Dependabot "
            "PR, then npm ci) and restart the sidecar.",
        )
    else:
        status = SdkStatus(have, newest, False, f"Delphi SDK {have} is the latest on npm")
    if use_cache:
        _sdk_cache = (time.monotonic(), status)
    return status
