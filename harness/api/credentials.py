import json
import os
import re
import secrets
from pathlib import Path
from typing import Optional

from harness.api.sidecar import repo_root
from harness.delphi.preflight import is_configured

"""
Dashboard-owned credential store, so a user can set their wallet/API keys from the UI
instead of hand-editing `.env`.

This is a SEPARATE wire from the protected harness<->sidecar boundary: the browser POSTs
secrets here, we set them into THIS process's os.environ (so the next preflight / sidecar
spawn reads them by name, exactly as if they'd come from `.env`) and persist them to a
git-ignored `data/credentials.json` (mode 0600). The sidecar still reads its own creds from
its injected env — `/sidecar/start` carries only the network label + booleans, unchanged.

Precedence: at startup `load_into_environ()` only fills names that aren't already set, so a
real exported env / `uv run --env-file .env` always wins — existing setups behave as before
and this store is a fallback / UI-set source, never a hijack.
"""

# The env var names this store manages — the SAME names the rest of the harness reads, so
# readers/writers stay name-driven and the store can't drift from `_resolve_creds`/preflight.
ENV_NAMES = (
    "TESTNET_API_KEY",
    "TESTNET_WALLET_PRIVATE_KEY",
    "MAINNET_API_KEY",
    "MAINNET_WALLET_PRIVATE_KEY",
    "OPENROUTER_API_KEY",
    "ALLOW_MAINNET",
)

# 64 hex chars, with an OPTIONAL 0x prefix — a raw private key is just 32 bytes; the prefix is
# conventional and the SDK accepts the key either way (MetaMask exports it without 0x). We only
# sanity-check the shape to catch a truncated/typo'd key; the value is stored exactly as given.
_WALLET_KEY_RE = re.compile(r"(?:0[xX])?[0-9a-fA-F]{64}\Z")


def store_path() -> Path:
    """`data/credentials.json` at the repo root — next to the sqlite db, already git-ignored."""
    return repo_root() / "data" / "credentials.json"


def read_store() -> dict[str, str]:
    """The raw persisted dict (internal — NEVER returned over HTTP). Tolerates a missing or
    corrupt file by returning {} so a bad store can't crash boot or an endpoint."""
    path = store_path()
    try:
        data = json.loads(path.read_text())
    except (FileNotFoundError, ValueError, OSError):
        return {}
    if not isinstance(data, dict):
        return {}
    # Keep only the names we manage, coerced to str — never trust arbitrary file content.
    return {k: str(v) for k, v in data.items() if k in ENV_NAMES and v is not None}


def load_into_environ(*, override: bool = False) -> None:
    """Populate os.environ from the persisted store. With override=False (default) only fills
    names not already set, so an existing `.env`/exported env wins (backward compatible)."""
    for name, val in read_store().items():
        if not val:
            continue
        if override:
            os.environ[name] = val
        else:
            os.environ.setdefault(name, val)


def write_store(values: dict[str, str]) -> None:
    """Merge `values` into the store and write atomically with mode 0600. Empty/None values
    delete the key. `data/` is created if missing; perms are re-applied on every write."""
    merged = read_store()
    for name, val in values.items():
        if name not in ENV_NAMES:
            continue
        if val:
            merged[name] = val
        else:
            merged.pop(name, None)

    path = store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    # Open with 0600 from the start so the secret never briefly exists world-readable.
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(merged, f, indent=2, sort_keys=True)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)
    os.chmod(path, 0o600)


def validate_wallet_key(s: str) -> None:
    """Raise ValueError unless `s` is a well-formed private key — 64 hex chars, with or without a
    0x prefix. Shape only (catches a truncated/mistyped key); funding and on-chain validity are
    the sidecar's / preflight's job."""
    if not _WALLET_KEY_RE.match(s.strip()):
        raise ValueError("wallet private key must be 64 hex characters (a 0x prefix is optional)")


def generate_testnet_wallet() -> str:
    """A fresh throwaway testnet private key (0x + 64 hex). NOT persisted — the caller saves it
    via save_credentials if they keep it. The derived address surfaces from the sidecar /health
    once it starts (no key derivation here, no new sidecar route)."""
    return "0x" + secrets.token_hex(32)


def save_credentials(
    *,
    testnet_api_key: Optional[str] = None,
    testnet_wallet_key: Optional[str] = None,
    mainnet_api_key: Optional[str] = None,
    mainnet_wallet_key: Optional[str] = None,
    openrouter_api_key: Optional[str] = None,
    allow_mainnet: Optional[bool] = None,
) -> None:
    """Validate, set os.environ (so the very next preflight/sidecar-start sees the values), and
    persist. Only non-empty fields are touched; `allow_mainnet` is tri-state (True->"1",
    False->"0", None->unchanged). Raises ValueError on a malformed wallet key (-> 422)."""
    staged: dict[str, str] = {}

    def _stage(name: str, value: Optional[str], *, is_wallet_key: bool = False) -> None:
        if value is None:
            return
        value = value.strip()
        if not value:
            return
        if is_wallet_key:
            validate_wallet_key(value)
        os.environ[name] = value
        staged[name] = value

    _stage("TESTNET_API_KEY", testnet_api_key)
    _stage("TESTNET_WALLET_PRIVATE_KEY", testnet_wallet_key, is_wallet_key=True)
    _stage("MAINNET_API_KEY", mainnet_api_key)
    _stage("MAINNET_WALLET_PRIVATE_KEY", mainnet_wallet_key, is_wallet_key=True)
    _stage("OPENROUTER_API_KEY", openrouter_api_key)

    if allow_mainnet is not None:
        val = "1" if allow_mainnet else "0"
        os.environ["ALLOW_MAINNET"] = val
        staged["ALLOW_MAINNET"] = val

    write_store(staged)


def configured_status() -> dict[str, bool]:
    """Booleans only — NEVER secret values. Reuses preflight.is_configured so the dashboard's
    notion of 'configured' can't diverge from the launch gate or the network selector."""
    return {
        "testnet_configured": is_configured("testnet"),
        "mainnet_configured": is_configured("mainnet"),
        "openrouter_configured": bool(os.environ.get("OPENROUTER_API_KEY")),
        "mainnet_allowed": os.environ.get("ALLOW_MAINNET") == "1",
    }
