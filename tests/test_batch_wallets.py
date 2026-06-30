"""Per-agent wallet pool — fully offline.

Covers the per-wallet live-trader invariant and per-worker
client resolution against a wallet manifest, using an injected run_fn.

The per-wallet relaxation (multiple concurrent live agents, one per wallet/sidecar) is the
dormant extension path, gated off by `batch.ALLOW_MULTI_LIVE` (default False). These tests
flip it on via the `multi_live` autouse fixture so the seam stays covered; the strict global
≤1-live default is asserted in `test_batch.py`. The client-resolution tests don't go through
`resolve_modes`, so they're independent of the flag.
"""
import os
import tempfile
import textwrap

import pytest

from harness import batch
from harness.config import load_config
from harness.runner import RunResult
from harness.wallets import WalletEntry


@pytest.fixture(autouse=True)
def multi_live(monkeypatch):
    """Enable the dormant per-wallet relaxation for this module's resolve_modes tests."""
    monkeypatch.setattr(batch, "ALLOW_MULTI_LIVE", True)

MINIMAL = """
agent: {{name: {name}}}
mode: {mode}
model: {{}}
scaffold: {{archetype: single_market_analyst}}
risk: {{max_trade_usdc: 5, max_position_per_market_usdc: 20}}
"""


def _items(specs):
    """specs: list of (name, mode, wallet_label_or_None) -> [(label, config)]."""
    out = []
    for name, mode, wallet in specs:
        fd, p = tempfile.mkstemp(suffix=".yaml")
        os.write(fd, textwrap.dedent(MINIMAL.format(name=name, mode=mode)).encode())
        os.close(fd)
        cfg = load_config(p)
        cfg.wallet = wallet
        out.append((name, cfg))
    return out


def _manifest(*labels):
    return {
        lbl: WalletEntry(label=lbl, base_url=f"http://127.0.0.1:{8787 + i}", network="testnet")
        for i, lbl in enumerate(labels)
    }


# resolve_modes
def test_two_live_on_distinct_wallets_is_allowed():
    items = _items([("a", "live", "agent-1"), ("b", "live", "agent-2")])
    batch.resolve_modes(items, manifest=_manifest("agent-1", "agent-2"))  # no raise
    assert [cfg.mode for _, cfg in items] == ["live", "live"]


def test_two_live_on_same_wallet_is_rejected():
    items = _items([("a", "live", "agent-1"), ("b", "live", "agent-1")])
    with pytest.raises(batch.BatchError, match="one live agent per wallet|corrupt"):
        batch.resolve_modes(items, manifest=_manifest("agent-1"))


def test_live_with_missing_manifest_entry_is_rejected():
    items = _items([("a", "live", "ghost")])
    with pytest.raises(batch.BatchError, match="not in the wallet manifest"):
        batch.resolve_modes(items, manifest=_manifest("agent-1"))


def test_two_live_without_wallet_labels_is_rejected():
    # The single-shared-sidecar rule holds for wallet-less live agents.
    items = _items([("a", "live", None), ("b", "live", None)])
    with pytest.raises(batch.BatchError, match="default wallet"):
        batch.resolve_modes(items, manifest={})


def test_all_paper_bypasses_wallet_checks():
    items = _items([("a", "live", "ghost"), ("b", "live", "ghost")])
    batch.resolve_modes(items, all_paper=True, manifest={})
    assert [cfg.mode for _, cfg in items] == ["paper", "paper"]


def test_two_live_distinct_labels_same_sidecar_is_rejected():
    # Two distinct labels that both map to ONE sidecar/wallet must still collide:
    # the guard groups by the resolved base_url, not the raw label.
    items = _items([("a", "live", "alice"), ("b", "live", "bob")])
    manifest = {
        "alice": WalletEntry(label="alice", base_url="http://127.0.0.1:8788", network="testnet"),
        "bob": WalletEntry(label="bob", base_url="http://127.0.0.1:8788", network="testnet"),
    }
    with pytest.raises(batch.BatchError, match="same sidecar|corrupt"):
        batch.resolve_modes(items, manifest=manifest)


def test_live_flag_rejects_unknown_wallet_label():
    # --live <label> must still reject a forced-live agent whose wallet is missing from
    # the manifest, instead of silently falling back to the shared default sidecar.
    items = _items([("a", "paper", "ghost"), ("b", "paper", None)])
    with pytest.raises(batch.BatchError, match="not in the wallet manifest"):
        batch.resolve_modes(items, live="a", manifest=_manifest("agent-1"))


def test_live_flag_with_known_wallet_is_allowed():
    items = _items([("a", "paper", "agent-1"), ("b", "live", None)])
    batch.resolve_modes(items, live="a", manifest=_manifest("agent-1"))  # no raise
    assert [cfg.mode for _, cfg in items] == ["live", "paper"]


def test_multi_live_requires_a_manifest():
    # The multi-live relaxation is opt-in via the wallet manifest. With no manifest the
    # strict single-live invariant still holds: labelled live agents are rejected.
    items = _items([("a", "live", "agent-1"), ("b", "live", "agent-2")])
    with pytest.raises(batch.BatchError, match="not in the wallet manifest"):
        batch.resolve_modes(items, manifest={})


# client resolution
def test_run_batch_gives_each_pooled_agent_its_own_client():
    seen: dict[str, str | None] = {}

    def run_fn(cfg, client=None):
        seen[cfg.agent.name] = client.base_url if client is not None else None
        return RunResult(
            run_id=f"run-{cfg.agent.name}", status="completed", mode=cfg.mode,
            trades=0, final_pnl_usdc=None,
        )

    items = _items([("a", "live", "agent-1"), ("b", "live", "agent-2")])
    manifest = _manifest("agent-1", "agent-2")
    results = batch.run_batch(items, run_fn=run_fn, manifest=manifest)

    assert all(r.status == "completed" for r in results)
    assert seen["a"] == "http://127.0.0.1:8787"
    assert seen["b"] == "http://127.0.0.1:8788"


def test_run_batch_no_manifest_uses_shared_default_client():
    # Wallet-less configs call run_fn(cfg) with no client.
    calls: list[str] = []

    def run_fn(cfg):  # note: no client kwarg
        calls.append(cfg.agent.name)
        return RunResult(
            run_id=f"run-{cfg.agent.name}", status="completed", mode=cfg.mode,
            trades=0, final_pnl_usdc=None,
        )

    items = _items([("a", "paper", None), ("b", "paper", None)])
    results = batch.run_batch(items, run_fn=run_fn)
    assert sorted(calls) == ["a", "b"]
    assert all(r.status == "completed" for r in results)
