import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { ApiError, api, getToken, setToken } from "../api";
import { ErrorBox, Loading } from "../components/common";
import { useAsync } from "../hooks";
import type { JobInfo, ValidateResponse } from "../types";

interface FormState {
  name: string;
  archetype: string;
  model: string;
  network: string;       // "testnet" | "mainnet" (the chain)
  mode: string;          // "paper" (simulated) | "live" (real on-chain trade)
  mainnetAck: boolean;   // acknowledge REAL-money trading (required for mainnet live)
  cadence: string;       // "one-shot" | "continuous"
  memory: boolean;       // learn from settled trades (reflection)
  timerSeconds: number;  // continuous: heartbeat re-evaluation
  priceMovePoints: number; // continuous: re-evaluate when a watched price moves this much
  temperature: number;
  maxTokens: number;
  maxSteps: number;
  edgeThreshold: number;
  limit: number;
  maxTradeUsdc: number;
  maxPosUsdc: number;
  maxTrades: number;
  slippage: number;
  startingCash: number;
}

const DEFAULTS: FormState = {
  name: "ui-analyst",
  archetype: "single_market_analyst",
  model: "",
  network: "testnet",
  mode: "paper",
  mainnetAck: false,
  cadence: "one-shot",
  memory: true,
  timerSeconds: 3600,
  priceMovePoints: 0.05,
  temperature: 0.2,
  maxTokens: 8000,
  maxSteps: 20,
  edgeThreshold: 0.08,
  limit: 10,
  maxTradeUsdc: 5,
  maxPosUsdc: 20,
  maxTrades: 3,
  slippage: 2,
  startingCash: 1000,
};

function buildConfig(f: FormState): Record<string, unknown> {
  return {
    agent: { name: f.name },
    network: f.network,
    mode: f.mode,
    // Clamp: the ack only means anything on mainnet, and the checkbox is hidden off-mainnet —
    // never let a stale tick leak onto a testnet config (or pre-satisfy a later mainnet switch).
    mainnet_ack: f.network === "mainnet" && f.mainnetAck,
    model: {
      provider: "openrouter",
      model_identifier: f.model.trim() || null,
      temperature: f.temperature,
      max_tokens: f.maxTokens,
      api_key_env: "OPENROUTER_API_KEY",
    },
    scaffold: {
      archetype: f.archetype,
      params: { max_steps: f.maxSteps, edge_threshold: f.edgeThreshold },
    },
    market_selection: {
      mode: "filter",
      status: "open",
      category: null,
      verifiable: false,
      limit: f.limit,
      market_ids: [],
    },
    risk: {
      max_trade_usdc: f.maxTradeUsdc,
      max_position_per_market_usdc: f.maxPosUsdc,
      max_trades: f.maxTrades,
      slippage_pct: f.slippage,
    },
    paper: { starting_cash_usdc: f.startingCash },
    logging: { backend: "sqlite", sqlite_path: "./data/batch.db", export_jsonl: false, tags: [] },
    memory: { enabled: f.memory },
    // Watch cadence only matters for continuous launches; omit it otherwise so
    // one-shot configs keep the defaults.
    ...(f.cadence === "continuous"
      ? {
          watch: {
            poll_interval_seconds: 60,
            price_move_points: f.priceMovePoints,
            timer_seconds: f.timerSeconds,
            evaluate_on_start: true,
            max_cycles: null,
          },
        }
      : {}),
  };
}

function asNum(v: unknown, d: number): number {
  return typeof v === "number" ? v : d;
}

// Map a saved config (canonical dict) back into the form (best-effort; the form
// models the common fields — custom watch/market_ids blocks aren't editable here).
function formFromConfig(c: any): FormState {
  const m = c?.model ?? {};
  const sc = c?.scaffold ?? {};
  const p = sc?.params ?? {};
  const ms = c?.market_selection ?? {};
  const r = c?.risk ?? {};
  const paper = c?.paper ?? {};
  const mem = c?.memory ?? {};
  const w = c?.watch ?? {};
  return {
    name: c?.agent?.name ?? DEFAULTS.name,
    archetype: sc?.archetype ?? DEFAULTS.archetype,
    model: m?.model_identifier ?? "",
    network: c?.network ?? "testnet",
    mode: c?.mode ?? "paper",
    mainnetAck: !!c?.mainnet_ack,
    cadence: "one-shot",
    memory: mem?.enabled !== false,
    timerSeconds: asNum(w?.timer_seconds, DEFAULTS.timerSeconds),
    priceMovePoints: asNum(w?.price_move_points, DEFAULTS.priceMovePoints),
    temperature: asNum(m?.temperature, DEFAULTS.temperature),
    maxTokens: asNum(m?.max_tokens, DEFAULTS.maxTokens),
    maxSteps: asNum(p?.max_steps, DEFAULTS.maxSteps),
    edgeThreshold: asNum(p?.edge_threshold, DEFAULTS.edgeThreshold),
    limit: asNum(ms?.limit, DEFAULTS.limit),
    maxTradeUsdc: asNum(r?.max_trade_usdc, DEFAULTS.maxTradeUsdc),
    maxPosUsdc: asNum(r?.max_position_per_market_usdc, DEFAULTS.maxPosUsdc),
    maxTrades: asNum(r?.max_trades, DEFAULTS.maxTrades),
    slippage: asNum(r?.slippage_pct, DEFAULTS.slippage),
    startingCash: asNum(paper?.starting_cash_usdc, DEFAULTS.startingCash),
  };
}

function errStr(e: unknown): string {
  if (e instanceof ApiError) {
    const d = e.detail;
    if (Array.isArray(d)) {
      return d
        .map((x) =>
          x && typeof x === "object" && "msg" in x
            ? `${(x as { loc?: string }).loc ?? ""} ${(x as { msg?: string }).msg ?? ""}`.trim()
            : String(x),
        )
        .join("; ");
    }
    return typeof d === "string" ? d : e.message;
  }
  return e instanceof Error ? e.message : String(e);
}

export function ConfigureLaunch() {
  const archetypes = useAsync(() => api.archetypes(), [], undefined, "archetypes");
  const [f, setF] = useState<FormState>(DEFAULTS);
  const [validation, setValidation] = useState<ValidateResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [job, setJob] = useState<JobInfo | null>(null);
  const [token, setTok] = useState(getToken());
  const networks = useAsync(() => api.sidecarNetworks(), [], undefined, "sidecar:networks");
  const mainnetConfigured = networks.data?.mainnet_configured ?? false;
  const mainnetAllowed = networks.data?.mainnet_allowed ?? false;
  // Enabled until we positively learn it's unconfigured (don't disable the safe default on load).
  const testnetConfigured = networks.data?.testnet_configured ?? true;
  const isMainnetLive = f.network === "mainnet" && f.mode === "live";
  const [confirmText, setConfirmText] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [advanced, setAdvanced] = useState(false);

  // Edit-from-library: ?load=<name>&dir=<dir> prefills the form.
  const [params] = useSearchParams();
  const loadName = params.get("load");
  const loadDir = params.get("dir") ?? undefined;
  useEffect(() => {
    if (!loadName) return;
    api.libraryItem(loadName, loadDir).then(
      (d) => {
        setF(formFromConfig(d.config));
        setMsg(`Loaded "${loadName}" for editing — change and Save to library to overwrite.`);
      },
      (e) => setErr(errStr(e)),
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loadName, loadDir]);

  // With only mainnet configured, default the picker to mainnet (testnet is disabled) so the
  // form isn't pre-set to a network the operator can't run. Skip when editing a saved config;
  // the functional update leaves a non-testnet selection (incl. a later manual one) untouched.
  useEffect(() => {
    if (loadName || !networks.data) return;
    if (!networks.data.testnet_configured && networks.data.mainnet_configured) {
      setF((p) => (p.network === "testnet" ? { ...p, network: "mainnet" } : p));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loadName, networks.data?.testnet_configured, networks.data?.mainnet_configured]);

  function set<K extends keyof FormState>(k: K, v: FormState[K]) {
    setF((p) => ({ ...p, [k]: v }));
    setValidation(null);
  }
  function setNum<K extends keyof FormState>(k: K, raw: string) {
    set(k, (raw === "" ? 0 : Number(raw)) as FormState[K]);
  }

  function flash(m: string) {
    setMsg(m);
    setErr(null);
  }
  function fail(e: unknown) {
    setErr(errStr(e));
    setMsg(null);
  }

  async function run<T>(fn: () => Promise<T>, after?: (r: T) => void) {
    setBusy(true);
    setErr(null);
    setMsg(null);
    try {
      const r = await fn();
      after?.(r);
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }

  function doLaunch() {
    run(
      () => api.launchRun(buildConfig(f), f.cadence === "continuous"),
      (r) => {
        setJob(r);
        flash(
          f.cadence === "continuous"
            ? `Launched continuous agent (job ${r.job_id.slice(0, 8)}…). Stop it from the Live page.`
            : `Launched run (job ${r.job_id.slice(0, 8)}…). See the Live page.`,
        );
      },
    );
  }

  // Mainnet live launches require the persisted acknowledgement AND a typed-MAINNET
  // confirmation. Everything else launches straight away.
  function onLaunchClick() {
    if (isMainnetLive) {
      if (!f.mainnetAck) {
        fail("Tick the mainnet acknowledgement (real money) before launching.");
        return;
      }
      setConfirmText("");
      setConfirming(true);
    } else {
      doLaunch();
    }
  }

  return (
    <div>
      <h1>Configure &amp; Launch</h1>
      <p className="subtitle">
        Build an agent config, validate it, optionally save it to the library, and launch it.
        Pick a <b>network</b> (testnet / mainnet) and a <b>mode</b> (paper simulation / live real
        trade) — four combinations, with mainnet+live spending real money. One live trader at a
        time on the shared wallet.
      </p>

      <div className="field" style={{ maxWidth: 360 }}>
        <label>Dashboard token (only if the server requires one)</label>
        <input
          type="password"
          value={token}
          placeholder="X-Dashboard-Token"
          onChange={(e) => {
            setTok(e.target.value);
            setToken(e.target.value);
          }}
        />
      </div>

      <h2>Agent config</h2>
      <div className="card">
        {/* Essentials — what nearly everyone needs to launch an agent. */}
        <div className="form-grid">
          <div className="field">
            <label>Agent name</label>
            <input value={f.name} onChange={(e) => set("name", e.target.value)} />
          </div>
          <div className="field">
            <label>Archetype</label>
            {archetypes.data ? (
              <select value={f.archetype} onChange={(e) => set("archetype", e.target.value)}>
                {archetypes.data.archetypes.map((a) => (
                  <option key={a} value={a}>
                    {a}
                  </option>
                ))}
              </select>
            ) : (
              <Loading what="archetypes" />
            )}
          </div>
          <div className="field">
            <label>Network</label>
            <select value={f.network} onChange={(e) => set("network", e.target.value)}>
              <option value="testnet" disabled={!testnetConfigured}>
                testnet (virtual money){testnetConfigured ? "" : " — no creds"}
              </option>
              <option value="mainnet" disabled={!mainnetConfigured}>
                mainnet (REAL money){mainnetConfigured ? "" : " — no creds"}
              </option>
            </select>
          </div>
          <div className="field">
            <label>Mode</label>
            <select value={f.mode} onChange={(e) => set("mode", e.target.value)}>
              <option value="paper">paper (simulated)</option>
              <option value="live">live (real on-chain trade)</option>
            </select>
          </div>
          {f.network === "mainnet" ? (
            <div className="field">
              <label>Real-money acknowledgement</label>
              <label
                className="muted"
                style={{ display: "flex", alignItems: "center", gap: 6, fontWeight: 400 }}
                title="Required to run a mainnet live config. Persisted as mainnet_ack in the config."
              >
                <input
                  type="checkbox"
                  style={{ width: "auto", boxShadow: "none" }}
                  checked={f.mainnetAck}
                  onChange={(e) => set("mainnetAck", e.target.checked)}
                />
                I understand mainnet trades use REAL money
              </label>
            </div>
          ) : null}
          <div className="field">
            <label>Cadence</label>
            <select value={f.cadence} onChange={(e) => set("cadence", e.target.value)}>
              <option value="one-shot">one-shot (run once, end-to-end)</option>
              <option value="continuous">continuous (watch: re-run on price move / timer)</option>
            </select>
          </div>
          <div className="field">
            <label>Max trade (USDC)</label>
            <input
              type="number"
              step="0.5"
              value={f.maxTradeUsdc}
              title="Hard cap on how much a single trade can spend. The risk gate only shrinks a trade, never grows it."
              onChange={(e) => setNum("maxTradeUsdc", e.target.value)}
            />
          </div>
          <div className="field">
            <label>Max Trades (-1 = Unlimited)</label>
            <input
              type="number"
              min="-1"
              value={f.maxTrades}
              title="The run stops after this many real trades. Set to -1 for unlimited (runs indefinitely)."
              onChange={(e) => setNum("maxTrades", e.target.value)}
            />
          </div>
        </div>

        {/* Advanced — model tuning, finer risk caps, watch knobs. Hidden by default
            so a casual user isn't faced with the full surface; all have sane defaults. */}
        <button
          type="button"
          className="advanced-toggle"
          aria-expanded={advanced}
          onClick={() => setAdvanced((a) => !a)}
        >
          {advanced ? "▾" : "▸"} Advanced settings
          {advanced ? "" : " — model, tuning & finer risk caps (optional)"}
        </button>

        {advanced ? (
          <div className="form-grid">
            <div className="field">
              <label>Memory (learn from settled trades)</label>
              <select
                value={f.memory ? "on" : "off"}
                onChange={(e) => set("memory", e.target.value === "on")}
              >
                <option value="on">on — reflect + use the journal</option>
                <option value="off">off — no learning</option>
              </select>
            </div>
            {f.cadence === "continuous" ? (
              <>
                <div className="field">
                  <label>Re-evaluate every (seconds)</label>
                  <input
                    type="number"
                    value={f.timerSeconds}
                    title="Heartbeat: re-run at least this often even with no price move (default 1h)."
                    onChange={(e) => setNum("timerSeconds", e.target.value)}
                  />
                </div>
                <div className="field">
                  <label>Price-move trigger (0–1)</label>
                  <input
                    type="number"
                    step="0.01"
                    value={f.priceMovePoints}
                    title="Re-evaluate when a watched market's probability moves at least this much (e.g. 0.05 = 5 points)."
                    onChange={(e) => setNum("priceMovePoints", e.target.value)}
                  />
                </div>
              </>
            ) : null}
            <div className="field">
              <label>Model identifier (blank → OPENROUTER_MODEL)</label>
              <input
                value={f.model}
                placeholder="e.g. deepseek/deepseek-v4-flash"
                onChange={(e) => set("model", e.target.value)}
              />
            </div>
            <div className="field">
              <label>Edge threshold</label>
              <input
                type="number"
                step="0.01"
                value={f.edgeThreshold}
                title="Minimum |estimate − implied| before the agent acts. Lower it if the agent only holds."
                onChange={(e) => setNum("edgeThreshold", e.target.value)}
              />
            </div>
            <div className="field">
              <label>Max Steps (-1 = Infinite)</label>
              <input
                type="number"
                min="-1"
                value={f.maxSteps}
                title="How many think-and-act cycles one run may do (default 20). Set to -1 for no cap (a continuous agent then runs indefinitely each wake)."
                onChange={(e) => setNum("maxSteps", e.target.value)}
              />
            </div>
            <div className="field">
              <label>Max position / market (USDC)</label>
              <input
                type="number"
                step="0.5"
                value={f.maxPosUsdc}
                onChange={(e) => setNum("maxPosUsdc", e.target.value)}
              />
            </div>
            <div className="field">
              <label>Slippage %</label>
              <input
                type="number"
                step="0.1"
                value={f.slippage}
                onChange={(e) => setNum("slippage", e.target.value)}
              />
            </div>
            <div className="field">
              <label>Market limit (top-N open)</label>
              <input
                type="number"
                value={f.limit}
                onChange={(e) => setNum("limit", e.target.value)}
              />
            </div>
            <div className={`field ${f.mode === "live" ? "disabled" : ""}`}>
              <label>
                Paper starting cash (USDC)
                {f.mode === "live" ? " — n/a in live mode" : ""}
              </label>
              <input
                type="number"
                value={f.startingCash}
                disabled={f.mode === "live"}
                title={
                  f.mode === "live"
                    ? "Not used in live mode — trades use real on-chain wallet funds"
                    : undefined
                }
                onChange={(e) => setNum("startingCash", e.target.value)}
              />
            </div>
            <div className="field">
              <label>Temperature</label>
              <input
                type="number"
                step="0.05"
                value={f.temperature}
                onChange={(e) => setNum("temperature", e.target.value)}
              />
            </div>
            <div className="field">
              <label>Max tokens</label>
              <input
                type="number"
                value={f.maxTokens}
                onChange={(e) => setNum("maxTokens", e.target.value)}
              />
            </div>
          </div>
        ) : null}

        <div className="toolbar" style={{ marginTop: 8 }}>
          <button
            className="btn"
            disabled={busy}
            title="Check this config against the schema without running anything — shows the config hash if valid, or the exact field errors if not."
            onClick={() => run(() => api.validateConfig(buildConfig(f)), setValidation)}
          >
            Validate
          </button>
          <button
            className="btn"
            disabled={busy}
            title="Validate, then save this config as a reusable YAML file in the library (configs/ui) — usable later as a fleet or re-launched."
            onClick={() =>
              run(
                () => api.saveConfig(f.name, buildConfig(f)),
                (r) => flash(`Saved to ${r.path}`),
              )
            }
          >
            Save to library
          </button>
          <button
            className={isMainnetLive ? "btn btn-danger" : "btn btn-primary"}
            disabled={busy}
            title={
              f.cadence === "continuous"
                ? "Start this agent continuously (watch): it re-evaluates on a price move or the timer and keeps trading until you stop it from the Live page."
                : "Run this agent once, end-to-end (a single decision cycle up to max steps), writing a retrievable trajectory."
            }
            onClick={onLaunchClick}
          >
            {isMainnetLive
              ? "Launch (MAINNET, real money)"
              : f.cadence === "continuous"
                ? "Launch (continuous)"
                : "Launch run"}
          </button>
        </div>
        {isMainnetLive && !mainnetAllowed ? (
          <div className="errorbox" style={{ marginTop: 8 }}>
            ⚠ The sidecar must run with <span className="mono">ALLOW_MAINNET=1</span> or this run's
            trades will be rejected. Start it from the Live page with the network set to mainnet.
          </div>
        ) : null}

        {validation ? (
          validation.valid ? (
            <div className="okbox">
              Valid. config_hash <span className="mono">{validation.config_hash?.slice(0, 16)}…</span>
            </div>
          ) : (
            <div className="errorbox">
              Invalid config:
              <ul>
                {validation.errors.map((e, i) => (
                  <li key={i}>
                    <span className="mono">{e.loc}</span>: {e.msg}
                  </li>
                ))}
              </ul>
            </div>
          )
        ) : null}
      </div>

      <p className="subtitle" style={{ marginTop: 16 }}>
        Want to launch several configs at once? Save them, then use the{" "}
        <a href="/library">Library</a> to select &amp; launch a fleet.
      </p>

      {msg ? <div className="okbox">{msg}</div> : null}
      {err ? <ErrorBox message={err} /> : null}
      {job ? (
        <div className="card mono" style={{ marginTop: 12 }}>
          job {job.job_id.slice(0, 12)}… · {job.kind} · {job.status}
          {job.run_id ? ` · run ${job.run_id.slice(0, 12)}…` : ""}
        </div>
      ) : null}

      {confirming ? (
        <div className="modal-backdrop" onClick={() => setConfirming(false)}>
          <div className="card modal" onClick={(e) => e.stopPropagation()}>
            <h3 className="neg">⚠ Real-money mainnet trade</h3>
            <p>
              You are about to launch a <b>live</b> agent on <b>mainnet</b>. This trades{" "}
              <b>REAL money</b> — up to {f.maxTradeUsdc} USDC per trade,{" "}
              {f.maxTrades < 0 ? "unlimited" : f.maxTrades} trade(s).
            </p>
            {!mainnetAllowed ? (
              <div className="errorbox">
                Heads up: the sidecar isn't started with <span className="mono">ALLOW_MAINNET=1</span>,
                so trades will be rejected until it is.
              </div>
            ) : null}
            <p>
              Type <b>MAINNET</b> to confirm:
            </p>
            <input value={confirmText} onChange={(e) => setConfirmText(e.target.value)} autoFocus />
            <div className="toolbar" style={{ marginTop: 10 }}>
              <button className="btn" onClick={() => setConfirming(false)}>
                Cancel
              </button>
              <span className="spacer" />
              <button
                className="btn btn-danger"
                disabled={confirmText !== "MAINNET" || busy}
                onClick={() => {
                  setConfirming(false);
                  doLaunch();
                }}
              >
                Launch REAL-MONEY run
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
