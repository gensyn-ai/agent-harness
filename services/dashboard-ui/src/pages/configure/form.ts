import type { ValidateResponse } from "../../types";

export const DELPHI_CATEGORIES = [
  { slug: "crypto", label: "Crypto/Web3" },
  { slug: "culture", label: "Culture" },
  { slug: "economics", label: "Economics" },
  { slug: "finance", label: "Finance" },
  { slug: "gaming", label: "Gaming" },
  { slug: "miscellaneous", label: "Miscellaneous" },
  { slug: "politics", label: "Politics" },
  { slug: "sports", label: "Sports" },
  { slug: "tech", label: "Tech" },
  { slug: "weather", label: "Weather" },
] as const;

export type OrderBy = "mixed" | "liquidity" | "created" | "closes_soon";

export const ORDER_LABEL: Record<OrderBy, string> = {
  mixed: "Mix of liquidity and closing soon",
  liquidity: "High liquidity",
  created: "Most recent",
  closes_soon: "Closing soon",
};

export interface FormState {
  name: string;
  archetype: string;
  model: string;
  network: string;       // "testnet" | "mainnet" (the chain)
  mode: string;          // "paper" (simulated) | "live" (real on-chain trade)
  mainnetAck: boolean;   // acknowledge REAL-money trading (required for mainnet live)
  cadence: string;       // "one-shot" | "timed" | "continuous"
  runHours: number;      // timed and continuous: stop after this many hours (at most 24)
  maxCycles: number;     // timed and continuous: stop after this many evaluations
  memory: boolean;       // learn from settled trades (reflection)
  memoryShadow: boolean; // also ask without the journal each decision (recorded, not executed)
  webSearch: boolean;    // let the model use web search when recent news is relevant
  /** Results per OpenRouter web_search call (1–25). */
  webSearchMaxResults: number;
  /** Cumulative results across all searches in one LLM request (1–100). */
  webSearchMaxTotalResults: number;
  /** Per-run model spend cap in USD; null = uncapped. Counts only provider-reported cost. */
  maxSpendUsd: number | null;
  timerSeconds: number;  // continuous: heartbeat re-evaluation
  priceMovePoints: number; // continuous: re-evaluate when a watched price moves this much
  temperature: number;
  maxTokens: number;
  maxSteps: number;
  edgeThreshold: number;
  categories: string[];  // empty = all categories
  keywordsText: string;  // comma/space-separated; parsed into keywords[]
  orderBy: OrderBy;
  maxHoursToClose: number | null; // null = no window
  limit: number;
  maxTradeUsdc: number;
  maxPosUsdc: number;
  maxBuys: number;
  maxSells: number;
  maxOpenMarkets: number;
  slippage: number;
  startingCash: number;
}

export type SetField = <K extends keyof FormState>(k: K, v: FormState[K]) => void;

export const DEFAULTS: FormState = {
  name: "baseline",
  archetype: "base",
  model: "",
  network: "testnet",
  mode: "paper",
  mainnetAck: false,
  cadence: "one-shot",
  runHours: 4,
  maxCycles: 6,
  memory: false,
  memoryShadow: false,
  webSearch: true,
  webSearchMaxResults: 5,
  webSearchMaxTotalResults: 10,
  maxSpendUsd: null,
  timerSeconds: 3600,
  priceMovePoints: 0.05,
  temperature: 0.2,
  maxTokens: 16000,
  maxSteps: 10,
  edgeThreshold: 0.03,
  categories: [],
  keywordsText: "",
  orderBy: "mixed",
  maxHoursToClose: null,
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
export function parseKeywords(text: string): string[] {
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

export function buildConfig(f: FormState): Record<string, unknown> {
  return {
    agent: { name: f.name },
    network: f.network,
    mode: f.mode,
    // Clamp: the ack only means anything on mainnet, and the checkbox is hidden off-mainnet —
    // never let a stale tick leak onto a testnet config (or pre-satisfy a later mainnet switch).
    mainnet_ack: f.network === "mainnet" && f.mainnetAck,
    model: {
      model_identifier: f.model.trim() || null,
      temperature: f.temperature,
      max_tokens: f.maxTokens,
      api_key_env: "OPENROUTER_API_KEY",
      web_search: f.webSearch,
      web_search_max_results: f.webSearchMaxResults,
      web_search_max_total_results: f.webSearchMaxTotalResults,
      max_spend_usd: f.maxSpendUsd && f.maxSpendUsd > 0 ? f.maxSpendUsd : null,
    },
    scaffold: {
      archetype: f.archetype,
      params: { max_steps: f.maxSteps, edge_threshold: f.edgeThreshold },
    },
    // `verifiable` is omitted on purpose: the server default (verifiable settlement only) applies.
    market_selection: {
      mode: "filter",
      status: "open",
      categories: f.categories,
      keywords: parseKeywords(f.keywordsText),
      order_by: f.orderBy,
      max_hours_to_close: f.maxHoursToClose,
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
    // Watch cadence only matters for continuous and timed launches; omit it otherwise so
    // one-shot configs keep the defaults.
    ...(f.cadence !== "one-shot"
      ? {
          watch: {
            poll_interval_seconds: 60,
            price_move_points: f.priceMovePoints,
            timer_seconds: f.timerSeconds,
            evaluate_on_start: true,
            max_cycles: f.maxCycles,
            max_runtime_seconds: Math.round(f.runHours * 3600),
            cadence: f.cadence,
          },
        }
      : {}),
  };
}

/** Was this saved config launched continuous (or timed)? `buildConfig` writes
 *  `watch.cadence`. Configs saved before that marked continuous with `max_cycles: null`. */
export function isContinuous(c: any): boolean {
  const cadence = c?.watch?.cadence;
  if (cadence) return cadence !== "one-shot";
  return c?.watch?.max_cycles === null;
}

/** Did this run come from a continuous agent? Every wake of one carries a session id, however
 *  it was launched; the config check covers runs stored before session ids existed. */
export function runIsContinuous(run: { session_id?: string | null; config_json?: unknown }): boolean {
  return !!run.session_id || isContinuous(run.config_json);
}

/** Hours a timed or continuous agent runs for, if this saved config is one. */
function runHours(c: any): number | undefined {
  const s = c?.watch?.max_runtime_seconds;
  return isContinuous(c) && typeof s === "number" ? s / 3600 : undefined;
}

/** The saved config's cadence. Older configs have no `watch.cadence`: there a runtime other
 *  than the server's 12h default marked a timed run. */
function cadenceOf(c: any): string {
  const cadence = c?.watch?.cadence;
  if (cadence) return cadence;
  if (!isContinuous(c)) return "one-shot";
  return runHours(c) !== 12 ? "timed" : "continuous";
}

function asNum(v: unknown, d: number): number {
  return typeof v === "number" ? v : d;
}

// Map a saved config (canonical dict) back into the form (best-effort; the form
// models the common fields — custom watch/market_ids blocks aren't editable here).
export function formFromConfig(c: any): FormState {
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
    typeof orderRaw === "string" && Object.prototype.hasOwnProperty.call(ORDER_LABEL, orderRaw)
      ? (orderRaw as OrderBy)
      : DEFAULTS.orderBy;
  return {
    name: c?.agent?.name ?? DEFAULTS.name,
    archetype: sc?.archetype ?? DEFAULTS.archetype,
    model: m?.model_identifier ?? "",
    network: c?.network ?? "testnet",
    mode: c?.mode ?? "paper",
    mainnetAck: !!c?.mainnet_ack,
    cadence: cadenceOf(c),
    runHours: runHours(c) ?? DEFAULTS.runHours,
    maxCycles: typeof w?.max_cycles === "number" ? w.max_cycles : DEFAULTS.maxCycles,
    memory: mem?.enabled === true,
    memoryShadow: mem?.shadow_without_journal === true,
    webSearch: m?.web_search !== false,
    webSearchMaxResults: asNum(m?.web_search_max_results, DEFAULTS.webSearchMaxResults),
    webSearchMaxTotalResults: asNum(
      m?.web_search_max_total_results,
      DEFAULTS.webSearchMaxTotalResults,
    ),
    maxSpendUsd: typeof m?.max_spend_usd === "number" ? m.max_spend_usd : null,
    timerSeconds: asNum(w?.timer_seconds, DEFAULTS.timerSeconds),
    priceMovePoints: asNum(w?.price_move_points, DEFAULTS.priceMovePoints),
    temperature: asNum(m?.temperature, DEFAULTS.temperature),
    maxTokens: asNum(m?.max_tokens, DEFAULTS.maxTokens),
    maxSteps: asNum(p?.max_steps, DEFAULTS.maxSteps),
    edgeThreshold: asNum(p?.edge_threshold, DEFAULTS.edgeThreshold),
    categories,
    keywordsText: keywordsArr.join(", "),
    orderBy,
    maxHoursToClose: typeof ms?.max_hours_to_close === "number" ? ms.max_hours_to_close : null,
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

export const STEPS = [
  { id: "agent", label: "Agent" },
  { id: "network", label: "Network & money" },
  { id: "markets", label: "Markets" },
  { id: "rules", label: "Trading rules" },
  { id: "schedule", label: "Schedule" },
  { id: "model", label: "Model & memory" },
  { id: "review", label: "Review & launch" },
] as const;

export type StepId = (typeof STEPS)[number]["id"];

/** Which step owns a server validation error, by its dotted `loc`. */
export function stepForLoc(loc: string): StepId {
  if (loc.startsWith("agent") || loc.startsWith("scaffold.archetype")) return "agent";
  if (/^(network|mode|mainnet_ack|paper|wallet)\b/.test(loc)) return "network";
  if (loc.startsWith("market_selection")) return "markets";
  if (loc.startsWith("risk") || loc.startsWith("scaffold.params.edge_threshold")) return "rules";
  if (loc.startsWith("watch") || loc.startsWith("scaffold.params.max_steps")) return "schedule";
  if (loc.startsWith("model") || loc.startsWith("memory")) return "model";
  return "review";
}

/** Problems that block a launch, per step: client checks plus any server validation errors. */
export function stepIssues(
  f: FormState,
  validation: ValidateResponse | null,
): Partial<Record<StepId, string[]>> {
  const out: Partial<Record<StepId, string[]>> = {};
  const add = (s: StepId, m: string) => (out[s] ??= []).push(m);

  if (!f.name.trim()) add("agent", "Give the agent a name.");
  if (f.network === "mainnet" && f.mode === "live" && !f.mainnetAck)
    add("network", "Tick the real-money acknowledgement to trade live on mainnet.");
  if (f.mode === "paper" && f.startingCash <= 0)
    add("network", "Paper starting cash must be more than 0.");
  if (f.limit < 1 || f.limit > 100) add("markets", "Markets shown per decision must be 1–100.");
  if (f.maxTradeUsdc <= 0) add("rules", "Max trade must be more than 0 USDC.");
  if (f.maxPosUsdc <= 0) add("rules", "Max position per market must be more than 0 USDC.");
  if (f.slippage < 0 || f.slippage > 100) add("rules", "Slippage must be 0–100%.");
  // Mirrors the server's guards (assert_max_steps_bounds, assert_continuous_session_bounds).
  if (!Number.isInteger(f.maxSteps) || f.maxSteps < 1 || f.maxSteps > 30)
    add("schedule", "Max steps per evaluation must be a whole number from 1 to 30.");
  if (f.cadence !== "one-shot") {
    const s = Math.round(f.runHours * 3600);
    if (!(s >= 1 && s <= 24 * 3600))
      add("schedule", "Stop after must be more than 0 and at most 24 hours.");
    if (!Number.isInteger(f.maxCycles) || f.maxCycles < 1)
      add("schedule", "Max evaluations must be a whole number of at least 1.");
    if (f.maxOpenMarkets < 0)
      add("rules", "Continuous agents need a finite max open markets (not −1).");
  }
  if (validation && !validation.valid) {
    for (const e of validation.errors) add(stepForLoc(e.loc), `${e.loc}: ${e.msg}`);
  }
  return out;
}
