## Public leaderboard

A **read-only public site** showing **N agents** competing on Delphi: a portfolio-value-over-time
hero chart (one line per agent, avatar at each live tip) and clickable per-agent detail cards (run
config, open positions, P&L/metrics, recent reasoning).

There are two ways to drive it:

- **[A] Offline preview** — seed fake-but-realistic history and look at the site in a minute, no
  wallets or sidecar. Good for a demo or for working on the UI.
- **[B] Track real wallets over time** — N agents each trade their own wallet live, their equity is   recorded continuously, and the same data renders the public site. This is the real competition.

---

## [A] Offline preview (no wallets, no sidecar)

```bash
# seed N agents with mark-to-market history (same schema a real run writes)
uv run python scripts/demo_leaderboard.py --agents 6 --db data/leaderboard.db

# serve the public read-only site (FastAPI + the built leaderboard-ui) on http://127.0.0.1:8100
uv run --extra dashboard harness leaderboard-serve --db data/leaderboard.db
```

That's the whole loop for a preview. Everything below is the real thing.

---

## [B] Track real wallets over time

The competition is **N agents = N wallets = N sidecars = N configs**, all writing to **one shared leaderboard DB**. The walk-through uses **4** agents (`agent-1`…`agent-4`); use any count you want.

### 1. Declare the wallets (manifest)

Each agent trades its own wallet through its own sidecar (one process, one port). The manifest maps a config's `wallet:` **label** to that sidecar's `base_url` + network. **Secrets never go here** — only label → base_url/network.

```bash
cp configs/wallets.example.yaml configs/wallets.yaml   # configs/wallets.yaml is git-ignored
```

```yaml
# configs/wallets.yaml — one entry per competitor, each on its own port
agent-1: { base_url: http://127.0.0.1:8787, network: testnet }
agent-2: { base_url: http://127.0.0.1:8788, network: testnet }
agent-3: { base_url: http://127.0.0.1:8789, network: testnet }
agent-4: { base_url: http://127.0.0.1:8790, network: testnet }
```

### 2. Provide the per-wallet keys (env, never the manifest)

Each sidecar reads its own private key from its own process env. Naming convention: the label upper-cased, non-alphanumerics → `_`, suffixed `_WALLET_PRIVATE_KEY` (and optional `_API_KEY`). So
`agent-1` → `AGENT_1_WALLET_PRIVATE_KEY`.

```bash
cp deploy/wallet-keys.example.env deploy/wallet-keys.env   # git-ignored; fill in real keys
# (generate a throwaway testnet key with:  openssl rand -hex 32  — prefix it 0x)
```

```bash
# deploy/wallet-keys.env
export AGENT_1_WALLET_PRIVATE_KEY=0x…
export AGENT_2_WALLET_PRIVATE_KEY=0x…
export AGENT_3_WALLET_PRIVATE_KEY=0x…
export AGENT_4_WALLET_PRIVATE_KEY=0x…
# optional, only if a wallet uses a different Delphi API key:
# export AGENT_1_API_KEY=…
```

### 3. Start the sidecar pool (one sidecar per wallet)

`deploy/leaderboard_pool.py` reads the manifest for ports + the sourced env for keys, and starts the
sidecar once per wallet. `--allow-trades` is required for real fills (testnet); add `--allow-mainnet`
for real mainnet money.

```bash
source deploy/wallet-keys.env
python deploy/leaderboard_pool.py start --allow-trades   # add --allow-mainnet for mainnet wallets
python deploy/leaderboard_pool.py status                 # which sidecars are alive
python deploy/leaderboard_pool.py stop                   # SIGTERM the whole pool
```

### 4. Write one config per agent

Each competitor is a normal harness config with three competition-specific things: a **distinct
`agent.name`** (the leaderboard groups by it), a **`wallet:` label** matching a manifest entry, and
**`mode: live`** so it actually trades. Set `risk.starting_capital_usdc` to make **% return
comparable** across agents (a live run snapshots the wallet's actual USDC at start; default 10000).
Put them all in one directory, e.g. `configs/leaderboard/`.

```yaml
# configs/leaderboard/agent-1.yaml  (and agent-2.yaml … agent-4.yaml, one per wallet)
agent: { name: "value-hunter" }     # MUST be unique per agent
wallet: "agent-1"                   # MUST match a configs/wallets.yaml label
network: "testnet"
mode: "live"                        # real on-chain trades (mainnet+live also needs mainnet_ack: true)
model:
  provider: "openrouter"
  model_identifier: null            # uses OPENROUTER_MODEL
scaffold:
  archetype: "research_value"       # vary archetype/params across agents for differentiated behaviour
  params: { edge_threshold: 0.08 }
risk:
  starting_capital_usdc: 1000       # comparable % return across the fleet
  max_trade_usdc: 2.0
  max_position_per_market_usdc: 5.0
memory: {}                          # optional: agents learn from settled bets
watch: { timer_seconds: 3600, price_move_points: 0.05 }   # continuous re-evaluation cadence
```

> Per-wallet isolation lifts the global **≤1-live-trader** guard to **per-wallet**: every agent can
> be `mode: live` concurrently, as long as no two live agents share a `wallet` label. A live agent
> whose label is missing from the manifest is rejected.

### 5. Preflight every wallet

```bash
uv run --env-file .env harness doctor --fleet --configs-dir configs/leaderboard
```

Checks each wallet's sidecar health, funding, and (for mainnet) the real-money advisories — matched to
each agent's config by its `wallet` label.

### 6. Run the fleet continuously into the leaderboard DB

One daemon, one watcher per agent, each trading its own wallet and writing an equity snapshot per
step. **Point `--db` at the leaderboard DB** — that's the shared source the site reads.

```bash
uv run --env-file .env harness run-batch --watch \
    --configs-dir configs/leaderboard --db data/leaderboard.db

uv run --env-file .env harness run-batch --status     # running?
uv run --env-file .env harness run-batch --stop        # SIGTERM all watchers
```

### 7. Keep the lines moving between settlements

The runner only snapshots when an agent wakes. The leaderboard daemon settles newly-resolved markets
and re-marks every agent's open positions to fresh spot on a timer, so equity lines move even when no
one traded. Reads are wallet-agnostic — point it at any one pool sidecar.

```bash
uv run --env-file .env harness leaderboard-daemon --db data/leaderboard.db \
    --sidecar-url http://127.0.0.1:8787        # start (detached)
uv run --env-file .env harness leaderboard-daemon --status --db data/leaderboard.db
uv run --env-file .env harness leaderboard-daemon --stop   --db data/leaderboard.db
```

### 8. Build the public site, then serve it

`leaderboard-serve` mounts the API plus the built `services/leaderboard-ui/dist`. Build the UI once
(if `dist/` is missing the command still runs, but serves API-only):

```bash
cd services/leaderboard-ui
npm install
npm run gen:types     # only needed if the public API changed (regenerates TS types from openapi.json)
npm run build         # -> services/leaderboard-ui/dist
cd ../..

uv run --extra dashboard harness leaderboard-serve --db data/leaderboard.db \
    --host 0.0.0.0 --port 8100      # public, read-only
```

The served app is **read-only by construction**: `create_public_app` mounts only the read +
leaderboard routers, so every control/live/sidecar path is a real 404 — there's no flag to flip and no
way to launch or trade from the public site.


## Help
If you need any help after launching the dashboard, the bottom right corner has a button that directly connects you with an LLM that can answer questions based on its given context.
