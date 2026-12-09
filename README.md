# Delphi Agent Harness 

A minimal, cleanly-extendable harness for the Delphi testnet and mainnet.

## Quick start

Just want the dashboard? Run:

```bash
bash start_dashboard.sh      # macOS / Linux
```

```bat
start_dashboard.bat          :: Windows (double-click, or run from cmd/PowerShell)
```

## Prerequisites

- **Python ≥ 3.10** with [`uv`](https://docs.astral.sh/uv/)
- **Node ≥ 22** (uses the built-in `--env-file` and `node:test`)
- A `.env` file at the repo root (git-ignored). Copy `.env.example` and fill in real values.

## Getting Started

This runs an agent end-to-end in **paper mode** (no funds, no on-chain trades — it reads live testnet markets and simulates fills). It's the recommended first run (to start with a funded run on the testnet, see DEMO.md).

**1. Install both halves:**

```bash
uv sync                                  # Python harness + dev deps
cd services/delphi-svc && npm install    # TS sidecar
```

**2. Set up secrets.** Copy the template and fill it in:

```bash
cp .env.example .env
```

For a paper run you need:
- `OPENROUTER_API_KEY` — get one at <https://openrouter.ai>. This is the LLM the agent reasons with.
- `OPENROUTER_MODEL` — which model to use. `.env.example` ships a working default
  (`deepseek/deepseek-v4-flash`); the config's `model_identifier: null` means the model is read from  this env var, so leave it unless you want to pin a different model.
- `TESTNET_API_KEY` — to read testnet markets. Get one at <https://delphi-api-access.gensyn.ai/>.
- `TESTNET_WALLET_PRIVATE_KEY` — must be a validly-formatted key (`0x` + 64 hex) even in paper mode; it doesn't need funding. Generate a throwaway one: `echo 0x$(openssl rand -hex 32)`.

(See the [Environment & secrets](#environment--secrets) table for what each process reads.)

**3. Start the sidecar** — in its own terminal, leave it running:

```bash
cd services/delphi-svc
npm run start:local        # boots on :8787; trades stay blocked in paper mode
```

**4. Run the agent** — in a second terminal:

```bash
uv run --env-file .env harness doctor --config configs/example.testnet.yaml   # checks env + sidecar
uv run --env-file .env harness run    --config configs/example.testnet.yaml   # runs the loop
```

`harness run` validates the config, runs the agent loop, and prints a `run_id` with the fills and P&L.

**5. Retrieve the run** using the `run_id` from the previous step:

```bash
uv run --env-file .env harness trajectory <run_id>            # human-readable
uv run --env-file .env harness export --run-id <run_id> --out run.jsonl
```

That's a full paper run. To place a **real testnet trade** (fund a wallet, start the sidecar with `ALLOW_TRADES=1`, run a `mode: live` config), follow [`DEMO.md`](./DEMO.md). For **mainnet** (real money), see [Testnet vs mainnet](#testnet-vs-mainnet-real-money) below.

## Architecture
- The **Python harness** owns config/validation, the agent loop, the LLM, the risk gate, and
  trajectory logging.
- The **TypeScript sidecar** is the only component that touches the chain. 
- The harness reaches the chain only through `harness/delphi/client.py`

### Risk controls

The risk gate separates turnover from portfolio capacity:

- `max_trade_usdc`: maximum size of one fill.
- `max_position_per_market_usdc`: maximum cost basis in one market.
- `max_buys` / `max_sells`: filled transaction caps for one evaluation. Continuous agents
  reset these counters on each wake; a sell does not replenish the buy counter.
- `max_open_markets`: concurrent unique-market slots (default 8; `-1` = unlimited, refused on a continuous launch unless the server sets `HARNESS_ALLOW_INDEFINITE`). Fully exiting all
  outcomes in a market frees its slot; adding to an already-held market uses no new slot.
- `max_session_buys`: filled-buy cap for one continuous session. It does not reset on a wake.

A rejected buy ends the evaluation only when the cap blocks every market (`max_buys`,
`max_open_markets`, or no remaining USDC). A market at `max_position_per_market_usdc`
is rejected with `position_full` and the agent keeps trading other markets — selling
there frees room again. Three consecutive rejected actions end the evaluation, so an
agent that keeps re-proposing a blocked trade cannot spin through `max_steps`.

Model inference costs are not estimated or gated by the harness; configure model spending
limits with your model provider. `starting_capital_usdc` is a P&L baseline, not a spend cap.

Use `max_open_markets` for a rotating N-market portfolio and `max_buys` to bound model-driven
turnover, API calls, and live transaction/gas activity. Continuous agents also stop after
`watch.max_cycles` (default 24; the launch form uses 6), `watch.max_runtime_seconds` (default
12h; the launch form uses 4h; at most 24h), and `watch.min_wake_interval_seconds` (default 15
minutes between evaluations). `scaffold.params.max_steps` must be 1-30 (default 10). Only
the server can lift the session limits, by setting `HARNESS_ALLOW_INDEFINITE=1`; the config's
`watch.allow_indefinite` is ignored.

## Environment & secrets
| Process | Reads | Purpose |
|---|---|---|
| **Sidecar** (`services/delphi-svc`) | `TESTNET_API_KEY`/`MAINNET_API_KEY`, `TESTNET_WALLET_PRIVATE_KEY`/`MAINNET_WALLET_PRIVATE_KEY`, `DELPHI_NETWORK`, `DELPHI_SIGNER_TYPE`, `SERVICE_PORT` (default 8787), `ALLOW_TRADES`, `ALLOW_MAINNET` | the only chain-touching process |
| **Harness** (`harness/`) | `OPENROUTER_API_KEY`, `OPENROUTER_MODEL` | LLM access only |

## Testnet vs mainnet (real money)

Every config has two independent axes: **`network`** (`testnet` \| `mainnet`, the chain) and **`mode`** (`paper` simulated \| `live` real on-chain trade) — four combinations, of which `mainnet` + `live` spends **real money**.

Swapping networks is just restarting the sidecar on a different chain:
- **Manually:** set `DELPHI_NETWORK=mainnet` in `.env`, restart the sidecar, run a `network: mainnet` config.
- **From the dashboard:** the Live panel has a network selector (Stop → pick → Start), enabled when mainnet credentials are present.

Mainnet is **fail-closed** — a real-money trade needs *all* of: the mainnet credentials `MAINNET_WALLET_PRIVATE_KEY` + `MAINNET_API_KEY` (the testnet key is never used on mainnet), the sidecar started with `ALLOW_MAINNET=1` on top of `ALLOW_TRADES=1`, and `mainnet_ack: true` in the config. Start from `configs/run.mainnet.yaml`.

## CLI reference

| Command | What it does |
|---|---|
| `harness run --config <yaml>` | validate, probe sidecar, run the loop once, print `run_id` + summary |
| `harness run-batch --configs-dir <dir>` | run a **fleet in parallel** (see Parallel agents below); `--all-paper`, `--watch`/`--stop`/`--status` |
| `harness report --by-config [--db <path>]` | summarize stored runs grouped by config (trades, win-rate, P&L) |
| `harness watch --config <yaml>` | run **continuously** as a background daemon (see below); `--stop` / `--status` to manage it |
| `harness reflect --config <yaml> [--max-passes N]` | settle past trades (won/lost) and curate the agent's learning journal (see Memory below) |
| `harness shadow --agent <name> [--db <path>] [--json]` | with-journal vs without-journal decisions for one agent (see Memory below) |
| `harness trajectory <run_id> [--json] [--db <path>]` | print/emit the reassembled trajectory |
| `harness export --run-id <id> --out <file> [--db <path>]` | write a JSONL export (one record per step) |
| `harness doctor [--config <yaml>]` | check env presence + sidecar `/health` + funding |
| `harness dashboard [--db <path>] [--port 8000]` | serve the internal **dashboard** (JSON API + React UI); see below |
| `harness leaderboard-serve [--db <path>] [--port 8100]` | serve the **guided local competition host** + public board (see [`LEADERBOARD.md`](./LEADERBOARD.md)) |

## Continuous mode (optional)

`harness run` is one-shot: it evaluates once and exits. `harness watch` instead keeps a long-running agent up and **wakes an evaluation** (one normal `run`) when any of these triggers fires:

- a watched market's spot price **moves by ≥ `watch.price_move_points`** (absolute, default `0.10` —
  prices are 0–1 probabilities, so that's a 10-percentage-point swing), for markets on its watchlist
  (`market_selection`) or markets it currently holds, **or**
- the **`watch.timer_seconds`** heartbeat elapses (default 12h), to re-evaluate regardless, **or**
- the agent still holds a position and **`watch.position_review_seconds`** has passed (default 30 min, `null` turns it off), so it re-checks why it bought and can sell if that no longer holds. The watcher learns this from its own last evaluation, so after a restart with `evaluate_on_start: false` the review stays off until a price move or the timer wakes the first evaluation.

All knobs live in the config's `watch:` block (see `configs/example.testnet.yaml`); a one-shot `run`
ignores them. A continuous launch (paper or live) is refused unless it sets both `max_cycles` and
`max_runtime_seconds` (or the server sets `HARNESS_ALLOW_INDEFINITE`). Start the sidecar first, then:

```bash
uv run --env-file .env harness watch --config configs/example.testnet.yaml   # start (detached)
uv run --env-file .env harness watch --status                                # running? (pid)
uv run --env-file .env harness watch --stop                                  # stop it
tail -f data/watch.log                                                       # wake reasons + run_ids
```

It detaches into the background and logs to `data/watch.log` (PID in `data/watch.pid`); each wake is a normal, retrievable run (`harness trajectory <run_id>`). Use `--foreground` to run attached (for
containers/systemd — a sample unit is in `deploy/harness-watch.service`) and `--max-cycles N` to stop
after N evaluations. Prove it offline, deterministically, with no sidecar:

```bash
uv run pytest tests/test_watcher.py tests/test_daemon.py   # fake clock + mock sidecar, no network
```

## Memory: learning from settled trades (optional)

Agents can learn from how their bets actually turned out. When a market the agent traded **resolves**, the agent computes whether that bet **won or lost** (and its realized P&L), then makes a single LLM **reflection** call to update a small, curated **journal** of lessons — rewritten and pruned in place like a concise playbook, not an append-only diary. That journal is injected into future decision prompts, so the agent's priors actually improve over time.

```bash
uv run --env-file .env harness run     --config configs/example.testnet.yaml   # places bets over time
uv run --env-file .env harness reflect --config configs/example.testnet.yaml   # settle + curate journal
cat data/journal/analyst-001.journal.md                                        # the curated lessons
```

Memory follows the agent **name**. Every run of the same name reads and updates that journal. Each reflection pass reviews at most `memory.max_trades_per_reflection` resolved markets (default 20), so one pass costs about the same however long the history is. A backlog drains one pass per wake, or all at once with `harness reflect --config <yaml> --max-passes 50`. The journal is a rolling summary capped at `memory.max_chars`. It is not a searchable store of every past trade.

To start a **new** agent (same archetype and settings, new name) from what another agent learned, set `memory.seed_from: <other agent name>`. On its first run, the harness copies that agent's journal (from the default `journal/` folder next to the DB) into the new agent's own journal. After that, the new agent curates its own copy, and the source journal is never changed. If the new agent already has a journal, or the source has none, nothing happens.

### Experiment: does memory improve decisions? (#51)

The fair test asks the **same moment** twice: once with the journal (executed) and once without it (`memory.shadow_without_journal: true`, recorded, never executed). Some steps also get a second no-journal answer (`shadow_noise_rate`), which measures how often answers differ by chance. Comparing a fresh agent's later markets with the old agent's earlier ones would mix the journal's effect with the markets changing.

1. Run agent A (`memory.enabled: true`) across about 10 markets that close soon. Wait for them to resolve.
2. `harness reflect --config a.yaml --max-passes 50` to settle them and fold every resolved market into A's journal.
3. Launch agent B with the same config but a new `agent.name`, and set `memory.enabled: true`, `memory.seed_from: <A's name>`, and `memory.shadow_without_journal: true`. Let it trade until its markets resolve.
4. `harness shadow --agent <B's name> --db <db>` (or the run page's comparison panel) shows the results. **Journal effect** is the disagreement rate minus the noise floor. **P&L** prices both choices at the quote both sides saw. **Brier** compares paired probability estimates (lower is better). With about 10 markets this is a smoke test, not proof; run more markets before you read anything into the P&L.

Shadow calls double decision spend while the journal is non-empty.

## Parallel agents

Run a **fleet** of agent configs (a directory of YAMLs) **in parallel** with one command, then compare them. Multiple agents may trade live through the shared wallet; the sidecar queues state-changing transactions so approval and nonce sequences cannot overlap.

Three example archetypes ship in `configs/batch/` so behavior **visibly differs**: `single_market_analyst` (greedy value), `research_value` (conservative base-rate, higher edge bar), `plan_execute` (diversifying allocator).

```bash
# all paper (cautious) — no funds, no live trades:
uv run --env-file .env harness run-batch --configs-dir configs/batch --all-paper --db data/batch.db
uv run --env-file .env harness report --by-config --db data/batch.db        # compare scaffoldings

# mixed or all-live: set each desired config to mode: live, fund the wallet, and start
# the sidecar with ALLOW_TRADES=1 (plus ALLOW_MAINNET=1 for mainnet):
uv run --env-file .env harness run-batch --configs-dir configs/batch --db data/batch.db

# Or override saved modes explicitly (repeat --live; all unlisted configs run paper):
uv run --env-file .env harness run-batch --configs-dir configs/batch \
  --live strategy-a --live strategy-b --db data/batch.db

# continuous fleet (one daemon, one watcher per agent, shared wallet/DB):
uv run --env-file .env harness run-batch --configs-dir configs/batch --watch --db data/batch.db
uv run --env-file .env harness run-batch --status
uv run --env-file .env harness run-batch --stop
```

## Leaderboard & local competition

`harness leaderboard-serve` is a **guided local competition host**: stand up N agents racing on the
same Delphi markets — credentials, a roster, the sidecar, and the trading daemons — **from the
browser**, and watch them on a portfolio-value-over-time board. It can also just preview the board
from seeded data, or back a manual multi-wallet fleet driven entirely from the CLI.

```bash
# build the UI once, then serve the guided host on http://127.0.0.1:8100
cd services/leaderboard-ui && npm install && npm run build && cd ../..
uv run --extra dashboard harness leaderboard-serve --db data/leaderboard.db

# or just preview the board with seeded (fake-but-realistic) history — no wallets, no sidecar:
uv run python scripts/demo_leaderboard.py --agents 6 --db data/demo/leaderboard.db
```

Full walk-through (guided setup, offline preview, and the manual multi-wallet path for several concurrent live traders) is  in **[`LEADERBOARD.md`](./LEADERBOARD.md)**.

## Adding an archetype

Scaffolds register by name in a registry (`harness/scaffolds/base.py`), so the runner and config validation discover them dynamically — no `runner.py`/`config.py` change needed:

1. Add `harness/scaffolds/<your_archetype>.py` with a class that subclasses `Scaffold`, decorated `@register("<name>")`, implementing `build_prompt(observation) -> Prompt` (and optionally `select_markets`). Set a one/two-sentence `summary` class attribute describing how it trades — the dashboard shows it under the archetype selector. Reuse `render_market_lines` / `render_journal_block` from `scaffolds/base.py`.
2. Import it in `harness/scaffolds/__init__.py` so registration runs.
3. Reference it in a config: `scaffold.archetype: <name>`. It now appears in `harness report --by-config`, the dashboard archetype dropdown, and `run-batch` fleets.

Emit `estimates` in your prompt's JSON contract to get Brier/calibration for free.

A personality that only needs different instructions can be created from **Configure & Launch** (New archetype): a name, a short summary, the system prompt, and a default edge bar. Those are saved as YAML under `data/archetypes/` (git-ignored) and show up in the same dropdown. Markets, size, paper versus live, and web search stay on the launch form. The harness still appends the shared buy/sell/hold JSON contract and still enforces risk limits — a saved prompt cannot change the decision schema or skip the gate. Picking an archetype copies its default edge into the launch form; that field can still be overridden for one agent. A real strategy change (different market selection, a different action shape) is still a Python scaffold, as above.

## Testing

```bash
uv run pytest                                   # Python: config, store, risk, loop, metrics, API
cd services/delphi-svc && npm test              # TS sidecar: unit converters
cd services/delphi-svc && npm run typecheck     # TS sidecar: tsc --noEmit
cd services/dashboard-ui && npm run build       # dashboard UI: typecheck + bundle
```