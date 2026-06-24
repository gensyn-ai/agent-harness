import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import yaml

"""
Wallet manifest (leaderboard competitions): maps an agent's `wallet` label to a
dedicated sidecar so N agents can trade live concurrently, each on its own wallet.

This is an OPTIONAL, demo-oriented capability. With no manifest file present, every
lookup returns None and the harness behaves exactly as before (one shared sidecar
resolved from SERVICE_PORT). Secrets NEVER live here — only label -> base_url/network;
each sidecar reads its own private key from its own env (the boundary contract).
"""

DEFAULT_MANIFEST_PATH = "configs/wallets.yaml"


class WalletManifestError(Exception):
    """Raised when a wallet manifest file is present but malformed."""


@dataclass(frozen=True)
class WalletEntry:
    label: str
    base_url: str          # the dedicated sidecar, e.g. http://127.0.0.1:8788
    network: str           # testnet | mainnet (advisory; the sidecar still decides the chain)
    address: Optional[str] = None  # optional; only surfaced publicly when display.show_address


def load_manifest(path: str | None = None) -> dict[str, WalletEntry]:
    """Load the wallet manifest. Source precedence: explicit `path` arg →
    `WALLET_MANIFEST` env → default `configs/wallets.yaml`. An ABSENT file yields
    an empty manifest (the single-sidecar default path is unaffected)."""
    p = path or os.environ.get("WALLET_MANIFEST") or DEFAULT_MANIFEST_PATH
    fp = Path(p)
    if not fp.exists():
        return {}
    try:
        raw = yaml.safe_load(fp.read_text())
    except yaml.YAMLError as e:
        raise WalletManifestError(f"could not parse wallet manifest {fp}:\n  {e}") from e
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise WalletManifestError(f"wallet manifest root must be a mapping of label -> entry: {fp}")
    out: dict[str, WalletEntry] = {}
    for label, entry in raw.items():
        if not isinstance(entry, dict):
            raise WalletManifestError(
                f"wallet '{label}' must be a mapping with base_url and network: {fp}"
            )
        base_url = entry.get("base_url")
        network = entry.get("network")
        if not base_url or not network:
            raise WalletManifestError(
                f"wallet '{label}' needs both base_url and network: {fp}"
            )
        out[str(label)] = WalletEntry(
            label=str(label),
            base_url=str(base_url),
            network=str(network),
            address=entry.get("address"),
        )
    return out


def resolve(label: str | None, manifest: dict[str, WalletEntry]) -> Optional[WalletEntry]:
    """The manifest entry for a label, or None when the label is unset/unknown.
    `resolve(None, _) is None` is the load-bearing default: callers then fall back
    to the shared `HttpDelphiClient()`."""
    if not label:
        return None
    return manifest.get(label)
