import type { components } from "./api-types";

// Friendly aliases backed by the schema generated from the live FastAPI OpenAPI
type S = components["schemas"];

export type HealthInfo = S["HealthInfo"];
export type PreflightResult = S["PreflightResult"];
export type RunSummary = S["RunSummary"];
export type ActivityEvent = S["ActivityEvent"];
export type AgentJournal = S["AgentJournal"];
export type ShadowSummary = S["ShadowSummary"];
export type LearningSummary = S["LearningSummary"];
export type ConfigSummary = S["ConfigSummary"];
export type RunMetrics = S["RunMetrics"];
export type EquityPoint = S["EquityPoint"];
export type CalibrationBin = S["CalibrationBin"];
export type WalletInfo = S["WalletInfo"];
export type WalletPosition = S["WalletPosition"];
export type RedeemActionResult = S["RedeemActionResult"];
export type SettlementStatus = S["SettlementStatus"];
export type LiquidateActionResult = S["LiquidateActionResult"];

/** Hand-typed until OpenAPI regen picks up GET /api/live/books. */
export interface BookPosition {
  market_address: string;
  outcome_idx: number;
  outcome_label?: string | null;
  shares: number;
  value_usdc?: number | null;
  cost_usdc?: number | null;
  market_status?: string | null;
  market_question?: string | null;
  market_url?: string | null;
  redeemable: boolean;
  liquidatable: boolean;
  won?: boolean | null;
  source: "chain" | "store" | string;
  mode: "live" | "paper" | string;
  agent_name?: string | null;
  run_ids: string[];
  market_available?: boolean;
}

export interface AgentBookSummary {
  name: string;
  live_count: number;
  paper_count: number;
  live_value: number;
  paper_value: number;
}

export interface PositionBooks {
  network: string;
  sidecar_network?: string | null;
  sync_status: "on_chain" | "history_only" | string;
  fetched_at: string;
  wallet_address?: string | null;
  eth?: number | null;
  token?: number | null;
  live: BookPosition[];
  paper: BookPosition[];
  agents: AgentBookSummary[];
}

export type JobInfo = S["JobInfo"];
export type CostEstimate = S["CostEstimate"];
export type SpendSummary = S["SpendSummary"];
export type SdkInfo = S["SdkInfo"];
export type ValidateResponse = S["ValidateResponse"];
export type ArchetypesResponse = S["ArchetypesResponse"];

/** A personality saved from Configure & Launch: system prompt + default edge bar. */
export interface PromptArchetype {
  name: string;
  summary: string;
  system_prompt: string;
  edge_threshold: number;
  closing_line: string;
  path: string;
}

export type PromptArchetypeInput = Omit<PromptArchetype, "path">;
export type WatchStatus = S["WatchStatus"];
export type SaveConfigResponse = S["SaveConfigResponse"];
export type SidecarStatus = S["SidecarStatus"];
export type NetworksInfo = S["NetworksInfo"];
export type CredentialsRequest = S["CredentialsRequest"];
export type CredentialSetting = S["CredentialSetting"];
export type CredentialsStatus = S["CredentialsStatus"];
export type CredentialsSaveResult = S["CredentialsSaveResult"];
export type GenerateWalletResult = S["GenerateWalletResult"];
export type CredentialsTestResult = S["CredentialsTestResult"];
export type LibraryConfig = S["LibraryConfig"];
export type LibraryListResponse = S["LibraryListResponse"];
export type LibraryConfigDetail = S["LibraryConfigDetail"];
export type GuideMessage = S["GuideMessage"];
export type GuideChatRequest = S["GuideChatRequest"];
export type GuideChatResponse = S["GuideChatResponse"];

// GET /api/runs/{run_id} returns a free-form trajectory (no response_model), so it
// is typed by hand here.
export interface TrajTrade {
  trade_id?: number | null;
  step_id?: number | null;
  market_address: string;
  market_question?: string | null;
  outcome_idx: number;
  outcome_label?: string | null;
  side: string;
  shares: number;
  fill_usdc?: number | null;
  quoted_usdc?: number | null;
  mode: string;
  status: string;
  tx_hash?: string | null;
  market_settled?: boolean | null;
  winning_outcome_idx?: number | null;
  won?: boolean | null;
  payout_usdc?: number | null;
  created_at?: string;
  error?: string | null;
  /** The rationale the agent wrote for the decision that placed this trade. */
  reasoning?: string | null;
}

export interface TrajStep {
  step_id?: number | null;
  step_idx: number;
  action_type: string;
  action_params_json?: Record<string, unknown> | null;
  action_result_json?: Record<string, unknown> | null;
  observation_json?: Record<string, unknown> | null;
  llm_response_raw?: string | null;
  /** Token usage + optional web_citations / web_search_unsupported from OpenRouter. */
  llm_usage_json?: Record<string, unknown> | null;
  latency_ms?: number | null;
  timestamp?: string;
}

export interface TrajRun {
  run_id: string;
  agent_name: string;
  archetype: string;
  mode: string;
  status: string;
  model_identifier: string;
  final_pnl_usdc?: number | null;
  started_at?: string;
  ended_at?: string | null;
  config_json?: Record<string, unknown> | null;
  config_hash: string;
  error?: string | null;
  /** Why the runner ended the run early, e.g. "stopped: spend cap reached (...)". */
  stop_reason?: string | null;
  /** Set on every wake of a continuous agent, null on a one-shot run. */
  session_id?: string | null;
}

export interface Trajectory {
  run: TrajRun;
  steps: TrajStep[];
  trades: TrajTrade[];
}

/** Every wake of one config. Metrics cover all of them; trades and decisions are the newest slice. */
export interface ConfigHistory {
  metrics: RunMetrics;
  trades: TrajTrade[];
  trade_count: number;
  decisions: ActivityEvent[];
  step_count: number;
}
