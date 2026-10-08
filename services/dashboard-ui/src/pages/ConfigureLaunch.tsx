import { useEffect, useState, type ReactNode } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { ApiError, api, getToken, setToken } from "../api";
import { ErrorBox, Loading } from "../components/common";
import { useArchetypeEditor } from "./ArchetypeForm";
import { useAsync } from "../hooks";
import type { ValidateResponse } from "../types";

// A launch hands the page over to /live, so the "you already launched this exact config"
// guard has to outlive the unmount — keep the signature for the browser session.
const LAUNCHED_SIG_KEY = "configure:lastLaunchedConfig";

function readLaunchedSig(): string | null {
  try {
    return sessionStorage.getItem(LAUNCHED_SIG_KEY);
  } catch {
    return null;
  }
}

function writeLaunchedSig(sig: string) {
  try {
    sessionStorage.setItem(LAUNCHED_SIG_KEY, sig);
  } catch {
    /* ignore */
  }
}

const DELPHI_CATEGORIES = [
  { slug: "crypto", label: "Crypto/Web3" },
  { slug: "culture", label: "Culture" },
  { slug: "economics", label: "Economics" },
  { slug: "finance", label: "Finance" },
  { slug: "miscellaneous", label: "Miscellaneous" },
  { slug: "politics", label: "Politics" },
  { slug: "sports", label: "Sports" },
  { slug: "tech", label: "Tech" },
] as const;

type OrderBy = "liquidity" | "created" | "closes_soon";

interface FormState {
  name: string;
  archetype: string;
  model: string;
  network: string;       // "testnet" | "mainnet" (the chain)
  mode: string;          // "paper" (simulated) | "live" (real on-chain trade)
  mainnetAck: boolean;   // acknowledge REAL-money trading (required for mainnet live)
  cadence: string;       // "one-shot" | "continuous"
  memory: boolean;       // learn from settled trades (reflection)
  memoryShadow: boolean; // also ask without the journal each decision (recorded, not executed)
  webSearch: boolean;    // let the model use web search when recent news is relevant
  /** Results per OpenRouter web_search call (1–25). */
  webSearchMaxResults: number;
  /** Cumulative results across all searches in one LLM request (1–100). */
  webSearchMaxTotalResults: number;
  timerSeconds: number;  // continuous: heartbeat re-evaluation
  priceMovePoints: number; // continuous: re-evaluate when a watched price moves this much
  temperature: number;
  maxTokens: number;
  maxSteps: number;
  edgeThreshold: number;
  categories: string[];  // empty = all categories
  keywordsText: string;  // comma/space-separated; parsed into keywords[]
  orderBy: OrderBy;
  verifiableFilter: "true" | "false" | "all"; // maps to market_selection.verifiable
  limit: number;
  maxTradeUsdc: number;
  maxPosUsdc: number;
  maxBuys: number;
  maxSells: number;
  maxOpenMarkets: number;
  slippage: number;
  startingCash: number;
}

const DEFAULTS: FormState = {
  name: "baseline",
  archetype: "base",
  model: "",
  network: "testnet",
  mode: "paper",
  mainnetAck: false,
  cadence: "one-shot",
  memory: false,
  memoryShadow: false,
  webSearch: true,
  webSearchMaxResults: 5,
  webSearchMaxTotalResults: 10,
  timerSeconds: 3600,
  priceMovePoints: 0.05,
  temperature: 0.2,
  maxTokens: 16000,
  maxSteps: -1,
  edgeThreshold: 0.03,
  categories: [],
  keywordsText: "",
  orderBy: "liquidity",
  verifiableFilter: "true",
  limit: 20,
  maxTradeUsdc: 5,
  maxPosUsdc: 20,
  maxBuys: 10,
  maxSells: -1,
  maxOpenMarkets: -1,
  slippage: 2,
  startingCash: 1000,
};

/** Split "ETH, Ethereum bitcoin" into unique keyword tokens. */
function parseKeywords(text: string): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const part of text.split(/[\s,]+/)) {
    const kw = part.trim();
    if (!kw) continue;
    const key = kw.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(kw);
  }
  return out;
}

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
      web_search: f.webSearch,
      web_search_max_results: f.webSearchMaxResults,
      web_search_max_total_results: f.webSearchMaxTotalResults,
    },
    scaffold: {
      archetype: f.archetype,
      params: { max_steps: f.maxSteps, edge_threshold: f.edgeThreshold },
    },
    market_selection: {
      mode: "filter",
      status: "open",
      categories: f.categories,
      keywords: parseKeywords(f.keywordsText),
      order_by: f.orderBy,
      // Default true: only verifiable settlement markets (daily gold/BTC/…).
      verifiable:
        f.verifiableFilter === "all" ? null : f.verifiableFilter === "true",
      limit: f.limit,
      market_ids: [],
    },
    risk: {
      max_trade_usdc: f.maxTradeUsdc,
      max_position_per_market_usdc: f.maxPosUsdc,
      max_buys: f.maxBuys,
      max_sells: f.maxSells,
      max_open_markets: f.maxOpenMarkets,
      slippage_pct: f.slippage,
    },
    paper: { starting_cash_usdc: f.startingCash },
    logging: { backend: "sqlite", sqlite_path: "./data/batch.db", export_jsonl: false, tags: [] },
    memory: { enabled: f.memory, shadow_without_journal: f.memory && f.memoryShadow },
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

// Always-visible one-line explanation under a form field. The hover `title`
// tooltips stay for a shorter version, but first-time users shouldn't have to
// discover hover to learn what "max steps" or "slippage" mean.
function FieldHint({ children }: { children: ReactNode }) {
  return <p className="field-hint">{children}</p>;
}

// Numeric input that edits as text but commits a number
function NumberField({
  value,
  onChange,
  step,
  min,
  disabled,
  title,
}: {
  value: number;
  onChange: (n: number) => void;
  step?: string;
  min?: string;
  disabled?: boolean;
  title?: string;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  return (
    <input
      type="number"
      step={step}
      min={min}
      disabled={disabled}
      title={title}
      value={draft ?? String(value)}
      onFocus={() => setDraft(String(value))}
      onChange={(e) => {
        const raw = e.target.value;
        setDraft(raw);
        if (raw !== "" && Number.isFinite(Number(raw))) onChange(Number(raw));
      }}
      onBlur={() => {
        if (draft !== null && (draft === "" || !Number.isFinite(Number(draft)))) onChange(0);
        setDraft(null);
      }}
    />
  );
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
  // Prefer categories[]; fall back to legacy single category.
  let categories: string[] = Array.isArray(ms?.categories)
    ? ms.categories.filter((x: unknown) => typeof x === "string")
    : [];
  if (!categories.length && typeof ms?.category === "string" && ms.category) {
    categories = [ms.category];
  }
  const keywordsArr: string[] = Array.isArray(ms?.keywords)
    ? ms.keywords.filter((x: unknown) => typeof x === "string")
    : [];
  const orderRaw = ms?.order_by;
  const orderBy: OrderBy =
    orderRaw === "created" || orderRaw === "closes_soon" || orderRaw === "liquidity"
      ? orderRaw
      : DEFAULTS.orderBy;
  let verifiableFilter: FormState["verifiableFilter"] = "true";
  if (ms?.verifiable === false) verifiableFilter = "false";
  else if (ms?.verifiable === null) verifiableFilter = "all";
  else if (ms?.verifiable === true) verifiableFilter = "true";
  return {
    name: c?.agent?.name ?? DEFAULTS.name,
    archetype: sc?.archetype ?? DEFAULTS.archetype,
    model: m?.model_identifier ?? "",
    network: c?.network ?? "testnet",
    mode: c?.mode ?? "paper",
    mainnetAck: !!c?.mainnet_ack,
    cadence: "one-shot",
    memory: mem?.enabled === true,
    memoryShadow: mem?.shadow_without_journal === true,
    webSearch: m?.web_search !== false,
    webSearchMaxResults: asNum(m?.web_search_max_results, DEFAULTS.webSearchMaxResults),
    webSearchMaxTotalResults: asNum(
      m?.web_search_max_total_results,
      DEFAULTS.webSearchMaxTotalResults,
    ),
    timerSeconds: asNum(w?.timer_seconds, DEFAULTS.timerSeconds),
    priceMovePoints: asNum(w?.price_move_points, DEFAULTS.priceMovePoints),
    temperature: asNum(m?.temperature, DEFAULTS.temperature),
    maxTokens: asNum(m?.max_tokens, DEFAULTS.maxTokens),
    maxSteps: asNum(p?.max_steps, DEFAULTS.maxSteps),
    edgeThreshold: asNum(p?.edge_threshold, DEFAULTS.edgeThreshold),
    categories,
    keywordsText: keywordsArr.join(", "),
    orderBy,
    verifiableFilter,
    limit: asNum(ms?.limit, DEFAULTS.limit),
    maxTradeUsdc: asNum(r?.max_trade_usdc, DEFAULTS.maxTradeUsdc),
    maxPosUsdc: asNum(r?.max_position_per_market_usdc, DEFAULTS.maxPosUsdc),
    maxBuys: asNum(r?.max_buys ?? r?.max_trades, DEFAULTS.maxBuys),
    maxSells: asNum(r?.max_sells, DEFAULTS.maxSells),
    maxOpenMarkets: asNum(r?.max_open_markets, DEFAULTS.maxOpenMarkets),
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
  const navigate = useNavigate();
  const archetypes = useAsync(() => api.archetypes(), [], undefined, "archetypes");
  const [f, setF] = useState<FormState>(DEFAULTS);
  const archetypeEditor = useArchetypeEditor({
    selected: f.archetype,
    custom: archetypes.data?.custom?.includes(f.archetype) ?? false,
    onSaved: (name, edge) => {
      set("archetype", name);
      set("edgeThreshold", edge);
      archetypes.reload();
    },
    onDeleted: () => {
      set("archetype", "base");
      set("edgeThreshold", archetypes.data?.edge_defaults?.base ?? 0.03);
      archetypes.reload();
    },
  });
  const [validation, setValidation] = useState<ValidateResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [token, setTok] = useState(getToken());
  const networks = useAsync(() => api.sidecarNetworks(), [], undefined, "sidecar:networks");
  const mainnetConfigured = networks.data?.mainnet_configured ?? false;
  const mainnetAllowed = networks.data?.mainnet_allowed ?? false;
  // Enabled until we positively learn it's unconfigured (don't disable the safe default on load).
  const testnetConfigured = networks.data?.testnet_configured ?? true;
  // The chain the sidecar is actually on (null when it's down). A run whose `network` disagrees
  // is rejected at launch (NetworkMismatchError) — one sidecar speaks one chain — so when the
  // sidecar is up we LOCK the selector to it rather than let the operator build a config that
  // can't run. With the sidecar down we fall back to creds-based enabling (build offline).
  const currentNetwork = networks.data?.current_network ?? null;
  const testnetSelectable = testnetConfigured && (!currentNetwork || currentNetwork === "testnet");
  const mainnetSelectable = mainnetConfigured && (!currentNetwork || currentNetwork === "mainnet");
  const isMainnetLive = f.network === "mainnet" && f.mode === "live";
  const [confirmText, setConfirmText] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [advanced, setAdvanced] = useState(false);
  const [lastLaunched, setLastLaunched] = useState<string | null>(readLaunchedSig);
  const [relaunching, setRelaunching] = useState(false);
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

  // When the sidecar is up, pin the network to the chain it's actually on — even a loaded saved
  // config must match the running sidecar to launch, so the selector shouldn't sit on the other
  // chain. (Takes precedence over the only-mainnet default above; both no-op once they agree.)
  useEffect(() => {
    if (!currentNetwork) return;
    setF((p) => (p.network === currentNetwork ? p : { ...p, network: currentNetwork }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentNetwork]);

  function set<K extends keyof FormState>(k: K, v: FormState[K]) {
    setF((p) => ({ ...p, [k]: v }));
    setValidation(null);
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
    const sig = JSON.stringify(buildConfig(f));
    run(
      () => api.launchRun(buildConfig(f), f.cadence === "continuous"),
      (r) => {
        setLastLaunched(sig);
        writeLaunchedSig(sig);
        // Hand over to Live — that's where the agent now reports, and where it's stopped.
        navigate("/live", {
          state: {
            flash:
              f.cadence === "continuous"
                ? `Launched continuous agent "${f.name}" (job ${r.job_id.slice(0, 8)}…). Stop it here when you're done.`
                : `Launched run "${f.name}" (job ${r.job_id.slice(0, 8)}…).`,
          },
        });
      },
    );
  }

  // Mainnet live launches require the persisted acknowledgement AND a typed-MAINNET
  // confirmation. Everything else launches straight away — unless this exact config was
  // already launched this session, in which case confirm the duplicate first.
  function onLaunchClick() {
    if (isMainnetLive) {
      if (!f.mainnetAck) {
        fail("Tick the mainnet acknowledgement (real money) before launching.");
        return;
      }
      setConfirmText("");
      setConfirming(true);
      return;
    }
    // The mainnet path already gates every launch behind a typed-MAINNET confirm, so the
    // duplicate check only matters for the straight-through (testnet / paper) launches.
    if (lastLaunched !== null && lastLaunched === JSON.stringify(buildConfig(f))) {
      setRelaunching(true);
      return;
    }
    doLaunch();
  }

  return (
    <div>
      <h1>Configure &amp; Launch</h1>
      <p className="subtitle">
        Build an agent config, validate it, optionally save it to the library, and launch it.
        Pick a <b>network</b> (testnet / mainnet) and a <b>mode</b> (paper simulation / live real
        trade) — four combinations, with mainnet+live spending real money. Multiple live agents
        may share the wallet; their on-chain writes execute one at a time.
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
              <>
                <select
                  value={f.archetype}
                  onChange={(e) => {
                    const name = e.target.value;
                    set("archetype", name);
                    const edge = archetypes.data?.edge_defaults?.[name];
                    if (typeof edge === "number") set("edgeThreshold", edge);
                  }}
                  title={archetypes.data.summaries?.[f.archetype] ?? undefined}
                >
                  {archetypes.data.archetypes.map((a) => (
                    <option key={a} value={a} title={archetypes.data?.summaries?.[a]}>
                      {a}
                    </option>
                  ))}
                </select>
                {/* The names alone (plan_execute, research_value…) don't say how the agent
                    trades — show the selected archetype's behaviour summary. */}
                <FieldHint>
                  {archetypes.data.summaries?.[f.archetype] ??
                    "Archetype = the agent's trading strategy style."}
                </FieldHint>
                {archetypeEditor.actions}
              </>
            ) : (
              <Loading what="archetypes" />
            )}
          </div>
          {/* Editor / delete confirmation spans the full form width (null when closed). */}
          {archetypeEditor.panel}
          <div className="field">
            <label>Network</label>
            <select value={f.network} onChange={(e) => set("network", e.target.value)}>
              <option value="testnet" disabled={!testnetSelectable}>
                testnet (virtual money)
                {!testnetConfigured
                  ? " — no creds"
                  : currentNetwork === "mainnet"
                    ? " — sidecar on mainnet"
                    : ""}
              </option>
              <option value="mainnet" disabled={!mainnetSelectable}>
                mainnet (REAL money)
                {!mainnetConfigured
                  ? " — no creds"
                  : currentNetwork === "testnet"
                    ? " — sidecar on testnet"
                    : ""}
              </option>
            </select>
            {currentNetwork ? (
              <span className="muted" style={{ fontSize: 12, marginTop: 4 }}>
                Locked to the running sidecar (<b>{currentNetwork}</b>). Switch chains from the Live
                page (Stop → pick network → Start).
              </span>
            ) : null}
          </div>
          <div className="field">
            <label>Mode</label>
            <select value={f.mode} onChange={(e) => set("mode", e.target.value)}>
              <option value="paper">paper (simulated)</option>
              <option value="live">live (real on-chain trade)</option>
            </select>
            <FieldHint>
              Paper simulates fills against live prices — no funds move. Live submits real
              on-chain trades from the shared wallet.
            </FieldHint>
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
            <FieldHint>
              One-shot decides once and exits. Continuous stays up and re-evaluates when a
              watched price moves or the timer fires, until you stop it from Live.
            </FieldHint>
          </div>
          <div className="field">
            <label>Max trade (USDC)</label>
            <NumberField
              step="1"
              value={f.maxTradeUsdc}
              title="Hard cap on how much a single trade can spend. The risk gate only shrinks a trade, never grows it."
              onChange={(n) => set("maxTradeUsdc", n)}
            />
            <FieldHint>
              Hard cap on what one trade may spend. The risk gate shrinks bigger asks down to
              this — it never grows them.
            </FieldHint>
          </div>
          <div className="field">
            <label>Max filled buys / evaluation (−1 = unlimited)</label>
            <NumberField
              min="-1"
              value={f.maxBuys}
              title="Filled buy transactions allowed in one evaluation. Continuous agents reset this counter on each wake."
              onChange={(n) => set("maxBuys", n)}
            />
            <FieldHint>
              Turnover/API/gas guard for one evaluation. Continuous agents reset it on every
              timer or price-move wake. Selling does not replenish it; use Max open markets
              below for slots that are freed by exits.
            </FieldHint>
          </div>
          <div className="field">
            <label>Max filled sells / evaluation (−1 = unlimited)</label>
            <NumberField
              min="-1"
              value={f.maxSells}
              title="Filled sell transactions allowed in one evaluation. Default −1 keeps exits available."
              onChange={(n) => set("maxSells", n)}
            />
            <FieldHint>
              Exit transactions allowed in one evaluation. Keep at −1 so the agent can always
              reduce risk; sells never consume or restore the separate buy counter.
            </FieldHint>
          </div>
          <div className="field">
            <label>Max open markets (−1 = unlimited)</label>
            <NumberField
              min="-1"
              value={f.maxOpenMarkets}
              title="Most distinct markets the agent may hold at once. Fully exiting a market frees its slot."
              onChange={(n) => set("maxOpenMarkets", n)}
            />
            <FieldHint>
              Portfolio-capacity limit. All outcomes in one market share one slot. Adding to
              an already-held market is allowed; fully selling every outcome frees the slot
              for a different market. −1 preserves unlimited behavior.
            </FieldHint>
          </div>
          <div className="field" style={{ gridColumn: "1 / -1" }}>
            <label>Categories to trade in</label>
            <div
              className="muted"
              style={{ display: "flex", flexWrap: "wrap", gap: "10px 14px", marginTop: 6 }}
              title="Leave all unchecked to search all categories."
            >
              {DELPHI_CATEGORIES.map(({ slug, label }) => {
                const checked = f.categories.includes(slug);
                return (
                  <label
                    key={slug}
                    style={{ display: "flex", alignItems: "center", gap: 6, fontWeight: 400 }}
                  >
                    <input
                      type="checkbox"
                      style={{ width: "auto", boxShadow: "none" }}
                      checked={checked}
                      onChange={() => {
                        set(
                          "categories",
                          checked
                            ? f.categories.filter((c) => c !== slug)
                            : [...f.categories, slug],
                        );
                      }}
                    />
                    {label}
                  </label>
                );
              })}
            </div>
            <span className="muted" style={{ fontSize: 12, marginTop: 4 }}>
              Leave all unchecked to search every category. Matches Delphi: Crypto/Web3,
              Culture, Economics, Finance, Miscellaneous, Politics, Sports, Tech.
            </span>
          </div>
          <div className="field" style={{ gridColumn: "1 / -1" }}>
            <label>Keywords to prioritize</label>
            <input
              value={f.keywordsText}
              placeholder="e.g. ETH, Ethereum, bitcoin, gold"
              title="When set, ONLY markets whose question matches a keyword are shown to the agent."
              onChange={(e) => set("keywordsText", e.target.value)}
            />
            <span className="muted" style={{ fontSize: 12, marginTop: 4 }}>
              Optional but strict: if you enter keywords, the agent only sees matching
              markets (including matches outside your selected categories).
            </span>
          </div>
          <div className="field">
            <label>Prioritize markets by</label>
            <select
              value={f.orderBy}
              onChange={(e) => set("orderBy", e.target.value as OrderBy)}
            >
              <option value="liquidity">High liquidity</option>
              <option value="created">Most recent</option>
              <option value="closes_soon">Closing soon</option>
            </select>
            <FieldHint>
              How the candidate list is ranked before truncating to "max markets per step" —
              it's an ordering, not a filter.
            </FieldHint>
          </div>
          <div className="field">
            <label>Settlement filter</label>
            <select
              value={f.verifiableFilter}
              onChange={(e) =>
                set("verifiableFilter", e.target.value as FormState["verifiableFilter"])
              }
              title="Verifiable markets settle from on-chain data sources. Most price markets are verifiable."
            >
              <option value="true">Verifiable only (recommended)</option>
              <option value="all">All markets</option>
              <option value="false">Non-verifiable only (legacy)</option>
            </select>
            <FieldHint>
              Verifiable markets settle from on-chain data sources (daily gold/BTC price
              markets and similar), so outcomes can't be judged arbitrarily.
            </FieldHint>
          </div>
          <div className="field">
            <label>Markets shown per decision</label>
            <NumberField
              min="1"
              value={f.limit}
              title="How many markets the agent sees each decision step (after filters & ranking)."
              onChange={(n) => set("limit", n)}
            />
            <FieldHint>
              Prompt breadth only—not a position limit. More markets broaden the scan but make
              each model request longer and costlier.
            </FieldHint>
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
          {advanced ? "" : " — model, tuning, memory (experimental) & finer risk caps (optional)"}
        </button>

        {advanced ? (
          <div className="form-grid">
            <div className="field">
              <label>
                Memory <span className="badge badge-muted">experimental</span>
              </label>
              <select
                value={f.memory ? "on" : "off"}
                onChange={(e) => set("memory", e.target.value === "on")}
              >
                <option value="off">off — no learning (default)</option>
                <option value="on">on — reflect on resolved bets + read the journal</option>
              </select>
              <FieldHint>
                Experimental, opt-in. When on, each resolved market is reviewed as a case file
                (its settlement rules and official sources vs the evidence the agent used) and
                the lessons go into a short journal that every later decision reads.{" "}
                <b>Costs more:</b> one extra model call per wake whenever markets have resolved
                (up to 20 markets, and it may web-search the official sources), and every
                decision prompt grows by up to ~4,000 characters. Whether it improves results
                isn't proven yet.
              </FieldHint>
            </div>
            {f.memory ? (
              <div className="field">
                <label>
                  Memory comparison <span className="badge badge-muted">experimental</span>
                </label>
                <select
                  value={f.memoryShadow ? "on" : "off"}
                  onChange={(e) => set("memoryShadow", e.target.value === "on")}
                >
                  <option value="off">off (default)</option>
                  <option value="on">on — also ask without the journal, same moment</option>
                </select>
                <FieldHint>
                  Each decision is asked twice on the identical market snapshot: once with the
                  journal (this one trades) and once without (recorded, never traded). The run
                  page then shows where they disagreed and how each would have scored.{" "}
                  <b>Roughly doubles decision cost</b> once a journal exists, plus a second
                  no-journal answer on about 1 in 5 decisions to measure how often answers differ
                  by chance alone.
                </FieldHint>
              </div>
            ) : null}
            <div className="field">
              <label>Web search</label>
              <select
                value={f.webSearch ? "on" : "off"}
                onChange={(e) => set("webSearch", e.target.value === "on")}
              >
                <option value="on">on — search the web when recent news matters</option>
                <option value="off">off — decide from market data only</option>
              </select>
              <FieldHint>
                Lets the model look up recent info via OpenRouter. Costs extra tokens when
                used.
              </FieldHint>
            </div>
            {f.webSearch ? (
              <>
                <div className="field">
                  <label>Web search: results per search (1–25)</label>
                  <NumberField
                    value={f.webSearchMaxResults}
                    title="OpenRouter max_results — how many hits each search call may return (default 5)."
                    onChange={(n) =>
                      set("webSearchMaxResults", Math.max(1, Math.min(25, Math.round(n))))
                    }
                  />
                  <FieldHint>Hits one search call may return (default 5).</FieldHint>
                </div>
                <div className="field">
                  <label>Web search: max total results / request (1–100)</label>
                  <NumberField
                    value={f.webSearchMaxTotalResults}
                    title="OpenRouter max_total_results — cumulative hits across all searches in one LLM call (default 10). Raise for deeper research; costs more."
                    onChange={(n) =>
                      set("webSearchMaxTotalResults", Math.max(1, Math.min(100, Math.round(n))))
                    }
                  />
                  <FieldHint>
                    Cumulative hits across all searches in one LLM request (default 10). Raise
                    for deeper research; costs more.
                  </FieldHint>
                </div>
              </>
            ) : null}
            {f.cadence === "continuous" ? (
              <>
                <div className="field">
                  <label>Re-evaluate every (seconds)</label>
                  <NumberField
                    value={f.timerSeconds}
                    title="Heartbeat: re-run at least this often even with no price move (default 1h)."
                    onChange={(n) => set("timerSeconds", n)}
                  />
                  <FieldHint>
                    Heartbeat: the agent re-evaluates at least this often even if nothing
                    moved (3600 = hourly).
                  </FieldHint>
                </div>
                <div className="field">
                  <label>Price-move trigger (0–1)</label>
                  <NumberField
                    step="0.01"
                    value={f.priceMovePoints}
                    title="Re-evaluate when a watched market's probability moves at least this much (e.g. 0.05 = 5 points)."
                    onChange={(n) => set("priceMovePoints", n)}
                  />
                  <FieldHint>
                    Wake early when a watched market's probability moves at least this much —
                    0.05 = a 5-percentage-point swing.
                  </FieldHint>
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
              <FieldHint>
                OpenRouter model id. Leave blank to use the server's OPENROUTER_MODEL env.
              </FieldHint>
            </div>
            <div className="field">
              <label>Edge threshold</label>
              <NumberField
                step="0.01"
                value={f.edgeThreshold}
                title="Minimum |estimate − implied| before the agent acts. Lower it if the agent only holds."
                onChange={(n) => set("edgeThreshold", n)}
              />
              <FieldHint>
                Minimum gap between the agent's probability estimate and the market's implied
                probability before it buys (0.03 = 3 points). Picking an archetype fills in that
                archetype's default; this launch can still override it. Prompt guidance, not a
                hard risk-gate check.
              </FieldHint>
            </div>
            <div className="field">
              <label>Max steps (−1 = unlimited)</label>
              <NumberField
                min="-1"
                value={f.maxSteps}
                title="How many think-and-act cycles one run may do (default -1 = no cap; a continuous agent then runs indefinitely each wake)."
                onChange={(n) => set("maxSteps", n)}
              />
              <FieldHint>
                How many observe→decide→act loops in one run. −1 = no step cap; the run then
                ends via the buy/sell caps or by holding.
              </FieldHint>
            </div>
            <div className="field">
              <label>Max position / market (USDC)</label>
              <NumberField
                step="1"
                value={f.maxPosUsdc}
                title="Cap on the total cost basis the agent may accumulate in any single market."
                onChange={(n) => set("maxPosUsdc", n)}
              />
              <FieldHint>
                Total cost basis allowed in a single market across all its trades — stops the
                agent from piling into one bet.
              </FieldHint>
            </div>
            <div className="field">
              <label>Slippage %</label>
              <NumberField
                step="0.1"
                value={f.slippage}
                title="How far the fill price may move from the quote before the trade is rejected."
                onChange={(n) => set("slippage", n)}
              />
              <FieldHint>
                How far the fill may move from the quoted price before the trade rejects
                instead of filling (2 = 2%).
              </FieldHint>
            </div>
            <div className={`field ${f.mode === "live" ? "disabled" : ""}`}>
              <label>
                Paper starting cash (USDC)
                {f.mode === "live" ? " — n/a in live mode" : ""}
              </label>
              <NumberField
                value={f.startingCash}
                disabled={f.mode === "live"}
                title={
                  f.mode === "live"
                    ? "Not used in live mode — trades use real on-chain wallet funds"
                    : undefined
                }
                onChange={(n) => set("startingCash", n)}
              />
              <FieldHint>
                Simulated bankroll for paper runs. Live mode ignores this and spends the
                wallet's real on-chain USDC.
              </FieldHint>
            </div>
            <div className="field">
              <label>Temperature</label>
              <NumberField
                step="0.05"
                value={f.temperature}
                title="LLM sampling randomness: 0 = deterministic, higher = more varied reasoning."
                onChange={(n) => set("temperature", n)}
              />
              <FieldHint>
                LLM randomness: 0 = deterministic, higher = more varied reasoning. 0.2 is a
                sensible default for trading decisions.
              </FieldHint>
            </div>
            <div className="field">
              <label>Max tokens</label>
              <NumberField
                value={f.maxTokens}
                title="Upper bound on the length of each LLM completion (reasoning + decision JSON)."
                onChange={(n) => set("maxTokens", n)}
              />
              <FieldHint>
                Cap on each LLM completion's length (reasoning + decision). Too low can
                truncate the decision JSON; 16000 is roomy.
              </FieldHint>
            </div>
          </div>
        ) : null}

        {/* Sticky so expanding Advanced doesn't push Launch below the fold — the actions
            (and the feedback right under them) stay put as the form grows. */}
        <div className="toolbar form-actions">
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
            {busy
              ? "Launching…"
              : isMainnetLive
                ? "Launch (MAINNET, real money)"
                : f.cadence === "continuous"
                  ? "Launch (continuous)"
                  : "Launch run"}
          </button>
        </div>
        {msg ? <div className="okbox">{msg}</div> : null}
        {err ? <ErrorBox message={err} /> : null}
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
        <Link to="/library">Library</Link> to select &amp; launch a fleet.
      </p>

      {relaunching ? (
        <div className="modal-backdrop" onClick={() => setRelaunching(false)}>
          <div className="card modal" onClick={(e) => e.stopPropagation()}>
            <h3>Launch another agent?</h3>
            <p>
              You already launched an agent with this exact configuration this session. Launching
              again starts a <b>separate</b> agent using the same config — both run concurrently.
              Edit any field if you meant to launch a different one.
            </p>
            <div className="toolbar" style={{ marginTop: 10 }}>
              <button className="btn" onClick={() => setRelaunching(false)}>
                Cancel
              </button>
              <span className="spacer" />
              <button
                className="btn btn-primary"
                disabled={busy}
                onClick={() => {
                  setRelaunching(false);
                  doLaunch();
                }}
              >
                Launch another
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {confirming ? (
        <div className="modal-backdrop" onClick={() => setConfirming(false)}>
          <div className="card modal" onClick={(e) => e.stopPropagation()}>
            <h3 className="neg">⚠ Real-money mainnet trade</h3>
            <p>
              You are about to launch a <b>live</b> agent on <b>mainnet</b>. This trades{" "}
              <b>REAL money</b> — up to {f.maxTradeUsdc} USDC per trade,{" "}
              {f.maxBuys < 0 ? "unlimited" : f.maxBuys} buy(s)
              {f.maxSells < 0 ? ", unlimited sells" : `, ${f.maxSells} sell(s)`}.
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
