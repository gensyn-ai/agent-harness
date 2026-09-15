# Funded testnet demo: one real trade

Place a **real on-chain trade** on the Delphi testnet, then verify it landed. Paper mode (the
no-funds dry run of the exact same loop) is covered in the
[README](./README.md#getting-started) — run that first, and only flip to testnet once a paper run is
clean.

## 1. Fund the wallet

Testnet needs ETH for gas + USDC for collateral. In short:

- **ETH:** get Sepolia ETH from a faucet (e.g. the Google Cloud Web3 faucet), then bridge to Gensyn
  Testnet via the OP Stack canonical bridge (L1StandardBridge
  `0xaf99ffa3281548a1c30fcb443f066eaff2d297d4` on Sepolia, `depositETH`). Arrives in minutes.
- **USDC:** mint testnet USDC (`MockToken`) directly on Gensyn Testnet from the faucet contract
  `0xB5876320DdA1AEE3eFC03aD02dC2e2CB4b61B7D9` via `requestToken()` (1,000 USDC per call).
- The ATT repo ships `scripts/bridge-eth-to-gensyn-testnet.ts` and `scripts/testnet-faucet.ts`.

## 2. Confirm funding

Use a `mode: live` config so `doctor` enforces the funding gate — `configs/run.testnet.yaml`
(`network: testnet`, `mode: live`) ships ready for this:

```bash
uv run --env-file .env harness doctor --config configs/run.testnet.yaml
# balances: eth=<>0  token(USDC)=<>0   →  "doctor: ready"
```

## 3. Start the sidecar with trades enabled

Terminal 1. `/trade/*` refuses with HTTP 403 unless `ALLOW_TRADES=1` (or `?confirm=1`), so on-chain
spend can never happen by accident:

```bash
cd services/delphi-svc
ALLOW_TRADES=1 npm run start:local
# log line should read: ... (network=testnet, trades=ALLOWED)
```

## 4. Run the agent against testnet

Terminal 2. `configs/run.testnet.yaml` is a conservative starting point (`mode: live`, one buy of
≤2 USDC); copy it to tune:

```bash
uv run --env-file .env harness run --config configs/run.testnet.yaml
uv run --env-file .env harness trajectory <run_id>     # shows the real tx hash
```

Example output (a real trade landed):

```
run_id: 756ab6b6...   status: completed   mode: live   trades: 1
  - step 0: bought 4.4945 sh of 0x131392...dec32 outcome 1 for 2.0408 USDC tx=0xcd4c5b60...868d91
```

The trade is recorded in `trades` with `simulated=false` and a real `transaction_hash`.

**What to expect:** the LLM step takes ~1–2 min (the model reasons over the markets). On the
**first** trade the harness sends **two** on-chain txs — a one-time ERC-20 `ensureTokenApproval`
then `buyShares` (the buy hash is the trajectory's `tx_hash`; the approval hash is
`approval_tx_hash`). Both spend your bridged testnet ETH for gas.

## Controlling whether (and how) the agent trades

All in the config (see `configs/run.testnet.yaml`). The loop is: pick markets → estimate each
outcome's true probability → trade only when the edge clears the threshold.

- `scaffold.params.edge_threshold` — minimum |estimate − implied| to act. **If the agent holds with
  no trade, lower this** (e.g. `0.03`, or `0.0` to act on any edge).
- `risk.max_trade_usdc` / `risk.max_position_per_market_usdc` — size caps (the gate shrinks the trade
  to fit; it never grows it).
- `risk.max_buys` / `risk.max_sells` — caps on filled buys vs sells (−1 = unlimited).
  Sells default to unlimited so exits don't eat the buy budget. Legacy `max_trades` maps to `max_buys`.
  Raise `max_buys` to let one run build several positions.
- `risk.slippage_pct` — bound on `maxTokensIn`/`minTokensOut`.
- `market_selection` — `filter` (categories / keywords / sort / max markets per step) or
  `explicit` (`market_ids: [...]`) to point it at specific markets.

## Hands-off: let it run continuously

Instead of a one-shot `harness run`, you can leave an agent up that re-evaluates on its own when a
watched market moves (≥ `watch.price_move_points`, default 10 points) or every `watch.timer_seconds`
(default 12h). With the sidecar already running (use `ALLOW_TRADES=1` for real fills):

```bash
uv run --env-file .env harness watch --config configs/run.testnet.yaml   # detaches; logs to data/watch.log
uv run --env-file .env harness watch --status
tail -f data/watch.log                                                   # each wake prints a run_id
uv run --env-file .env harness watch --stop
```

Tune the `watch:` block in the config; each wake is an ordinary run you can retrieve with
`harness trajectory <run_id>`. See the README's "Continuous mode" section for the full picture.

## Watch it learn

With `memory.enabled` (default on), once some of your bets' markets **resolve**, the agent settles them
(won/lost) and curates a journal of lessons that feeds back into its prompts. Force a pass any time:

```bash
uv run --env-file .env harness reflect --config configs/run.testnet.yaml
cat data/journal/<agent_name>.journal.md     # the curated lessons it will weigh next run
```

`harness watch` does this automatically on every wake. See the README's "Memory" section.

## A fleet on one wallet (parallel agents)

Run several agents at once to compare scaffoldings, with **at most one live** on your single wallet
(the rest paper) — so you never track combined live-wallet state. Set exactly ONE config in
`configs/batch/` to `mode: live`, fund the wallet, start the sidecar with `ALLOW_TRADES=1`, then:

```bash
uv run --env-file .env harness run-batch --configs-dir configs/batch --db data/batch.db   # aborts if >1 live
uv run --env-file .env harness report --by-config --db data/batch.db
```

`--all-paper` runs the whole fleet paper (no live trades); `--watch` runs it as a continuous fleet
(one daemon; `harness run-batch --stop` to end). See the README's "Parallel agents" section.

## Verify a trade landed on-chain

Independently of the harness DB:

```bash
curl -s http://127.0.0.1:8787/positions | python3 -m json.tool     # the shares you now hold
curl -s http://127.0.0.1:8787/balances  | python3 -m json.tool     # USDC dropped by the fill
```

Or open the tx on the explorer: `https://gensyn-testnet.explorer.alchemy.com/tx/<tx_hash>`, and the
market on the app at <https://testnet.delphi.fyi>.

