# Funding a Wallet for Delphi

The harness runs against two chains, picked by `network:` in the config:

- **Testnet** — free. A throwaway wallet, free gas, and mock USDC. Use this for development
- **Mainnet** — **REAL money.** Real USDC, real gas, no faucet. Only `mainnet` + `mode: live` spends funds.

Funding is only needed for **`mode: live`** runs. `mode: paper` simulates fills and never touches
funds on either chain so you can also dry-run against real **mainnet** markets with no money at risk.

| `network` / `mode` | Needs funding? | This guide |
|---|---|---|
| `testnet` / `paper` | No | — |
| `testnet` / `live`  | Yes — free faucet | [Testnet](#testnet--free) |
| `mainnet` / `paper` | No (real data, simulated fills) | — (just bring the sidecar up on mainnet) |
| `mainnet` / `live`  | **Yes — REAL money** | [Mainnet](#mainnet--real-money) |

---

# Testnet — free
Exact, copy-pasteable steps (Foundry / `cast`) to fund a throwaway wallet so the harness can place a
real testnet trade (`network: testnet` + `mode: live`).

Prerequisite: Foundry installed (`curl -L https://foundry.paradigm.xyz | bash && foundryup`).

## Step 0 — Create a throwaway wallet or add your current testnet wallet

If you haven't already:

```bash
cast wallet new
# prints:
#   Address:     0x....         <-- TESTNET_WALLET_ADDRESS (the address you fund)
#   Private key: 0x....         <-- TESTNET_WALLET_PRIVATE_KEY
```

## Step 1 — Put the key in `.env` and load it into your shell
Edit the repo-root `.env` (git-ignored; never commit it) and set the **testnet** credentials:

```dotenv
DELPHI_SIGNER_TYPE=private_key
TESTNET_WALLET_PRIVATE_KEY=0x<your-throwaway-private-key>
TESTNET_WALLET_ADDRESS=0x<the-matching-address>   # informational; the sidecar derives it from the key
```
To test if it worked:
```bash
cd /path/to/gensyn-agent-harness          # the repo root, where .env lives
set -a; source .env; set +a               # exports TESTNET_WALLET_PRIVATE_KEY (and the rest)
echo "key loaded: ${TESTNET_WALLET_PRIVATE_KEY:+yes}"  # must print: key loaded: yes
TESTNET_WALLET_ADDRESS=$(cast wallet address --private-key "$TESTNET_WALLET_PRIVATE_KEY")
echo "funding: $TESTNET_WALLET_ADDRESS"                # must print a 0x... address, not blank
```

If `key loaded:` is blank, `TESTNET_WALLET_PRIVATE_KEY` isn't set in `.env` yet — add it (Step 0) first.

## Step 2 — Get Sepolia ETH (free faucet)

Send Sepolia ETH to `$TESTNET_WALLET_ADDRESS` from a faucet:
- Google Cloud Web3 faucet: <https://cloud.google.com/application/web3/faucet/ethereum/sepolia>

Then verify:

```bash
cast balance $TESTNET_WALLET_ADDRESS --rpc-url https://ethereum-sepolia-rpc.publicnode.com
```

## Step 3 — Bridge Sepolia ETH → Gensyn Testnet (your gas)
Deposit ETH through the OP-Stack canonical bridge (`L1StandardBridge` on Sepolia). Bridge a small
amount, e.g. 0.005 ETH:

```bash
cast send 0xaf99ffa3281548a1c30fcb443f066eaff2d297d4 \
  "depositETH(uint32,bytes)" 200000 "0x" \
  --value 0.005ether \
  --rpc-url https://ethereum-sepolia-rpc.publicnode.com \
  --private-key $TESTNET_WALLET_PRIVATE_KEY
```

The ETH appears on Gensyn Testnet within a few minutes of Sepolia confirmation.
Verify the Gensyn-Testnet ETH balance:

```bash
cast balance $TESTNET_WALLET_ADDRESS --rpc-url https://gensyn-testnet.g.alchemy.com/public
```

> Alternative: the ATT skills repo (`gensyn-ai/gensyn-delphi-skills`) ships
> `scripts/bridge-eth-to-gensyn-testnet.ts` — `npm run bridge-eth-to-gensyn-testnet 0.005` does the
> same thing (it reads `WALLET_PRIVATE_KEY`, so `export WALLET_PRIVATE_KEY=$TESTNET_WALLET_PRIVATE_KEY` first).

## Step 4 — Mint testnet USDC (needs the gas from Step 3)
Call `requestToken()` on the MockToken faucet on Gensyn Testnet. Each call dispenses **1,000 USDC**:

```bash
cast send 0xB5876320DdA1AEE3eFC03aD02dC2e2CB4b61B7D9 \
  "requestToken()" \
  --rpc-url https://gensyn-testnet.g.alchemy.com/public \
  --private-key $TESTNET_WALLET_PRIVATE_KEY
```

One call is far more than enough — `configs/example.testnet.yaml` caps a trade at
`max_trade_usdc: 5.0`. Verify the USDC balance (6 decimals):

```bash
cast call 0x0724D6079b986F8e44bDafB8a09B60C0bd6A45a1 \
  "balanceOf(address)(uint256)" $TESTNET_WALLET_ADDRESS \
  --rpc-url https://gensyn-testnet.g.alchemy.com/public
```

> Alternative: ATT repo `scripts/testnet-faucet.ts` — `npm run testnet-faucet`.

## Step 5 — Confirm and run a real trade
```bash
uv run --env-file .env harness doctor --config configs/run.testnet.yaml
#   balances: eth=<>0  token(USDC)=<>0      ← both must be > 0  →  "doctor: ready"
```

`configs/run.testnet.yaml` already ships as `network: testnet` + `mode: live` (a conservative
one-buy config). Restart the sidecar with the trade guardrail lifted, then run it:

```bash
cd services/delphi-svc
ALLOW_TRADES=1 npm run start:local                       # terminal 1 (now permits /trade/*)

# terminal 2
uv run --env-file .env harness run --config configs/run.testnet.yaml
uv run --env-file .env harness trajectory <run_id>       # shows the real transaction_hash
```

The executed trade is recorded in `trades` with `simulated=false` and a real `transaction_hash`.
If the agent holds (no edge), lower `scaffold.params.edge_threshold` or pick a market it has a view on.

## Troubleshooting (testnet)

- **`doctor` shows token=0 after the faucet** — the `requestToken()` tx needs gas; make sure Step 3
  (ETH bridge) landed first. Re-check the Gensyn-Testnet ETH balance.
- **Bridge ETH hasn't arrived** — OP-Stack deposits take a few minutes and appear under
  **Internal txns** on the explorer, not the normal Transactions tab.
- **`/trade/*` returns HTTP 403** — the sidecar was started without `ALLOW_TRADES=1`. Restart it
  with `ALLOW_TRADES=1 npm run start:local`.
- **`MarketNotOpen` on a trade** — that market's trading window has closed even though it's listed;
  pick another open market.
- **Sidecar won't start / signer error** — `TESTNET_WALLET_PRIVATE_KEY` must be a valid `0x` + 64-hex key.


# Mainnet — REAL money
## Step 0 — Use a real wallet (MetaMask), not a `cast` key

Unlike testnet, you **can't** use a bare `cast`-generated keypair on mainnet — the API-access sign-in
needs a wallet you can connect and sign with in a browser. Install **MetaMask** (or a similar browser
wallet), create/select a **dedicated** account, and note its address — that's your mainnet account.

## Step 1 — Sign in for a mainnet API key

Go to <https://api-access.delphi.fyi>, connect your MetaMask wallet, and sign the prompt — you're
issued a **mainnet API access key**. Put it in the repo-root `.env` (git-ignored) under the
**mainnet-namespaced** name:

```dotenv
MAINNET_API_KEY=<your-mainnet-api-key>
```

This key alone gives **read** access to mainnet — market data and your positions — with **no funds
and no private key**. Confirm it connects (read-only), hitting the REST API directly:

```bash
curl https://api.delphi.fyi/health                                    # -> {"status":"ok"}
curl -H "X-API-Key: $MAINNET_API_KEY" \
     "https://api.delphi.fyi/markets?status=open&limit=3"             # -> live mainnet markets
```

## Step 2 — Give the headless sidecar a signer (needed to run it at all on mainnet)

The sidecar runs headless and **signs with a private key** (`DELPHI_SIGNER_TYPE=private_key`), not
MetaMask's browser popup. The SDK couples reads to the signer — even a `paper` **quote** builds its
client from the signer — so to bring the sidecar up on mainnet (paper *or* live) you must give it the
wallet's key. Export it from MetaMask (**Account details → Show private key**) and add the
**namespaced** name to `.env`:

```dotenv
DELPHI_SIGNER_TYPE=private_key
MAINNET_WALLET_PRIVATE_KEY=0x<exported-metamask-private-key>
```

## Step 3 — Fund with REAL USDC + ETH (no faucet)

Send real **USDC** (the collateral token) and real **ETH** (for gas) to your wallet address, on Gensyn
mainnet. There is no faucet and no mock token — this is the real-money on-ramp, so source the funds
however you normally would and transfer them to the wallet. Verify:

```bash
uv run --env-file .env harness doctor --config configs/run.mainnet.yaml   # balances must be > 0
# or, independently of the harness:
curl http://127.0.0.1:8787/balances
```

## Step 4 — Arm the real-money trade (defense in depth)
A mainnet `live` run is gated by **four** independent checks — all must pass:

1. **`mainnet_ack: true`** in the config. `configs/run.mainnet.yaml` ships `false`; the runner raises
   `MainnetAckError` until you flip it.
2. Sidecar started with **both** `ALLOW_TRADES=1` **and** `ALLOW_MAINNET=1`. Mainnet `/trade` is
   **403 fail-closed** unless both are set (`ALLOW_MAINNET` is distinct from `ALLOW_TRADES`).
3. `harness doctor`/preflight prints a red **`*** REAL MONEY — sidecar is on MAINNET ***`** banner,
   plus an advisory warning if `max_trade_usdc` > 5.0 (advisory only — caps are never hard-failed).
4. From the dashboard you must type **`MAINNET`** to launch (it renders mainnet in red).

## Step 5 — Run it
Use either the dashboard (see README.md) or:

```bash
cd services/delphi-svc
DELPHI_NETWORK=mainnet ALLOW_TRADES=1 ALLOW_MAINNET=1 npm run start:local    # terminal 1

# terminal 2 — set `mainnet_ack: true` in the config first
uv run --env-file .env harness doctor --config configs/run.mainnet.yaml      # expect the REAL MONEY banner + balances
uv run --env-file .env harness run   --config configs/run.mainnet.yaml       # one real-money buy (<= 1 USDC)
uv run --env-file .env harness trajectory <run_id>                           # shows the real transaction_hash
```

(Or swap the sidecar to mainnet from the dashboard Live panel: Stop → pick mainnet → Start.)

## Dry-run first (no funds)

`configs/example.mainnet.yaml` is `mainnet`/`paper`: it reads **real** mainnet markets but
**simulates** fills, so it needs **no funding** and never calls `/trade`. It still needs the mainnet
wallet key (Step 2) + API key (Step 1) to bring the sidecar up — just an **unfunded** wallet is fine.
Use it to confirm the full path works before committing real USDC.

## Troubleshooting (mainnet)

- **`MainnetAckError` / "needs `mainnet_ack: true`"** — set `mainnet_ack: true` in the config (this is
  the deliberate real-money acknowledgement).
- **mainnet `/trade/*` returns HTTP 403** — the sidecar is missing `ALLOW_MAINNET=1`; on mainnet it
  needs **both** `ALLOW_TRADES=1` and `ALLOW_MAINNET=1`.
- **"mainnet selected but not configured"** — set `MAINNET_WALLET_PRIVATE_KEY` and
  `MAINNET_API_KEY`; mainnet never falls back to the testnet key.
- **Sidecar won't start / "Requires privateKey"** — even paper/read use through the sidecar needs
  `MAINNET_WALLET_PRIVATE_KEY` (a valid `0x` + 64-hex key). For market data with no key, hit the REST
  API directly (Step 1). 
- **`NetworkMismatchError`** — the config says `network: mainnet` but the sidecar is on testnet (or
  vice-versa). Start the sidecar with `DELPHI_NETWORK=mainnet`.
