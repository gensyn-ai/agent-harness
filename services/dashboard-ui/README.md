# dashboard-ui

Standalone React (Vite + TypeScript) frontend for the Gensyn Delphi agent
dashboard. It talks to the harness **only over the FastAPI JSON API** (`/api/*`) —
it contains no execution logic and never imports Python.

## Develop

The API must be running (see the repo README — `harness dashboard`). Then:

```bash
npm install
npm run dev          # Vite dev server on :5173, proxies /api -> 127.0.0.1:8000
```

Open http://localhost:5173.

## Build (served by the API in "prod")

```bash
npm run build        # tsc --noEmit + vite build -> dist/
```

`harness dashboard` serves `dist/` automatically when it exists, so the SPA and
API share one origin/port (default http://127.0.0.1:8000).

## Types (no JS↔Python drift)

`src/api-types.ts` is generated from the API's OpenAPI schema, and `src/types.ts`
re-exports friendly aliases. Regenerate after changing the API:

```bash
# refresh ./openapi.json from a running dashboard, then:
npm run gen:types
```

`openapi.json` is committed so the build is reproducible offline.

## Pages

- **Fleet** — configs grouped by config hash (win-rate, P&L); recent runs.
- **Run detail** — P&L / drawdown / Sharpe / Brier cards, equity curve,
  calibration plot, trades, and a step-by-step trajectory drill-down.
- **Live** — wallet/positions (proxied from the sidecar), running agents, launches.
- **Configure & Launch** — build/validate/save a config and launch a run, a fleet,
  or a continuous watch (control plane).

On load, a launch gate runs a read-only credential check for the active network and blocks the dashboard with a modal if the API key is invalid or missing (fix `.env` and relaunch).
