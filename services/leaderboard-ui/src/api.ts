import type { ActivityEvent, LeaderboardRow, RunMetrics, Trajectory } from "./types";

// The public site is read-only and same-origin in prod; dev proxies /api (vite.config.ts).
const BASE = "/api";

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function http<T>(path: string): Promise<T> {
  const res = await fetch(BASE + path);
  if (!res.ok) throw new ApiError(res.status, `${res.status} ${res.statusText}`);
  return (await res.json()) as T;
}

export const api = {
  leaderboard: () => http<LeaderboardRow[]>("/leaderboard"),
  run: (id: string) => http<Trajectory>(`/runs/${id}`),
  runMetrics: (id: string) => http<RunMetrics>(`/runs/${id}/metrics`),
  activity: (limit = 120) => http<ActivityEvent[]>(`/activity?limit=${limit}`),
};
