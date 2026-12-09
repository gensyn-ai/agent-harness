import type {
  ActivityEvent,
  ArchetypesResponse,
  CompetitionStatus,
  CredentialsRequest,
  CredentialsSaveResult,
  CredentialsStatus,
  CredentialsTestResult,
  GenerateWalletResult,
  LeaderboardRow,
  LibraryConfigDetail,
  LibraryListResponse,
  RunMetrics,
  SidecarStatus,
  Trajectory,
  ValidateResponse,
} from "./types";

// Same-origin in prod; dev proxies /api to the leaderboard app (vite.config.ts).
const BASE = "/api";
const TOKEN_KEY = "leaderboardToken";

function qs(params: Record<string, string | undefined>): string {
  const parts = Object.entries(params)
    .filter(([, v]) => v !== undefined && v !== "")
    .map(([k, v]) => `${k}=${encodeURIComponent(v as string)}`);
  return parts.length ? `?${parts.join("&")}` : "";
}

export function getToken(): string {
  return localStorage.getItem(TOKEN_KEY) ?? "";
}
export function setToken(t: string): void {
  if (t) localStorage.setItem(TOKEN_KEY, t);
  else localStorage.removeItem(TOKEN_KEY);
}

export class ApiError extends Error {
  status: number;
  detail: unknown;
  constructor(status: number, detail: unknown) {
    super(typeof detail === "string" ? detail : `request failed (${status})`);
    this.status = status;
    this.detail = detail;
  }
}

async function http<T>(path: string, init?: RequestInit): Promise<T> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  const token = getToken();
  if (token) headers["X-Dashboard-Token"] = token;
  const res = await fetch(BASE + path, {
    ...init,
    headers: { ...headers, ...((init?.headers as Record<string, string>) ?? {}) },
  });
  if (!res.ok) {
    let detail: unknown;
    try {
      const body = (await res.json()) as { detail?: unknown };
      detail = body && typeof body === "object" && "detail" in body ? body.detail : body;
    } catch {
      detail = res.statusText;
    }
    throw new ApiError(res.status, detail);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export const api = {
  // ---- public read surface (also present on the read-only app) ----
  leaderboard: () => http<LeaderboardRow[]>("/leaderboard"),
  run: (id: string) => http<Trajectory>(`/runs/${id}`),
  runMetrics: (id: string) => http<RunMetrics>(`/runs/${id}/metrics`),
  activity: (limit = 120) => http<ActivityEvent[]>(`/activity?limit=${limit}`),

  // ---- competition gate + control (writable app only; 404 on the read-only app) ----
  competitionStatus: () => http<CompetitionStatus>("/competition/status"),
  launchCompetition: (
    agents: unknown[],
    fleet: {
      network: string;
      mainnet_ack: boolean;
      starting_capital_usdc: number;
      duration_days: number;
      agent_spend_cap_usd: number;
    },
  ) =>
    http<CompetitionStatus>("/competition/launch", {
      method: "POST",
      body: JSON.stringify({ agents, ...fleet }),
    }),
  stopCompetition: () => http<CompetitionStatus>("/competition/stop", { method: "POST" }),
  resetCompetition: () => http<CompetitionStatus>("/competition/reset", { method: "POST" }),
  agentStart: (name: string) =>
    http<CompetitionStatus>(`/competition/agents/${encodeURIComponent(name)}/start`, {
      method: "POST",
    }),
  agentStop: (name: string) =>
    http<CompetitionStatus>(`/competition/agents/${encodeURIComponent(name)}/stop`, {
      method: "POST",
    }),

  // ---- credential onboarding (write-only secrets; server returns booleans) ----
  credentialsStatus: () => http<CredentialsStatus>("/credentials/status"),
  saveCredentials: (body: CredentialsRequest) =>
    http<CredentialsSaveResult>("/credentials", { method: "POST", body: JSON.stringify(body) }),
  generateTestnetWallet: () =>
    http<GenerateWalletResult>("/credentials/generate-testnet-wallet", { method: "POST" }),
  testCredentials: (network: string, apiKey?: string) =>
    http<CredentialsTestResult>("/credentials/test", {
      method: "POST",
      body: JSON.stringify({ network, api_key: apiKey ?? null }),
    }),

  // ---- config builder helpers ----
  archetypes: () => http<ArchetypesResponse>("/archetypes"),
  validateConfig: (config: unknown) =>
    http<ValidateResponse>("/configs/validate", {
      method: "POST",
      body: JSON.stringify({ config }),
    }),
  libraryList: (dir?: string) => http<LibraryListResponse>(`/configs/library${qs({ dir })}`),
  libraryItem: (name: string, dir?: string) =>
    http<LibraryConfigDetail>(`/configs/library/item${qs({ name, dir })}`),

  // ---- sidecar (chain connection) lifecycle, reused from the dashboard control router ----
  sidecarStatus: () => http<SidecarStatus>("/sidecar/status"),
  sidecarStart: (allow_trades = false, network?: string | null) =>
    http<SidecarStatus>("/sidecar/start", {
      method: "POST",
      body: JSON.stringify({ allow_trades, network: network ?? null }),
    }),
};
