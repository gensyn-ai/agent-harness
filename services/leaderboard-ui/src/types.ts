// Friendly aliases over the OpenAPI-generated types (src/api-types.ts).
// Regenerate api-types.ts with `npm run gen:types` after the Python schemas change.
import type { components } from "./api-types";

type S = components["schemas"];

export type LeaderboardRow = S["LeaderboardRow"];
export type LeaderboardPosition = S["LeaderboardPosition"];
export type LeaderboardSeriesPoint = S["LeaderboardSeriesPoint"];
export type LeaderboardDecision = S["LeaderboardDecision"];
export type LeaderboardDisplay = S["LeaderboardDisplay"];
export type RunMetrics = S["RunMetrics"];
export type ActivityEvent = S["ActivityEvent"];

// /runs/{id} has no response_model (returns the raw trajectory dict), so type it here.
export interface Trajectory {
  run: Record<string, unknown> & {
    run_id: string;
    agent_name: string;
    archetype: string;
    model_identifier: string;
    network: string;
    mode: string;
    config_json?: Record<string, unknown> | null;
    starting_capital_usdc?: number | null;
  };
  steps: Array<Record<string, unknown>>;
  trades: Array<Record<string, unknown>>;
}
