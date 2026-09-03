import type { LeaderboardRow } from "./types";

/** Visible history window — purely client-side; never touches the API or agents. */
export type TimeRange = "live" | "1h" | "6h" | "24h" | "7d" | "all";

export const TIME_RANGE_LABELS: { id: TimeRange; label: string }[] = [
  { id: "live", label: "Live" },
  { id: "1h", label: "1H" },
  { id: "6h", label: "6H" },
  { id: "24h", label: "24H" },
  { id: "7d", label: "7D" },
  { id: "all", label: "All" },
];

const RANGE_MS: Partial<Record<TimeRange, number>> = {
  "1h": 3600_000,
  "6h": 6 * 3600_000,
  "24h": 24 * 3600_000,
  "7d": 7 * 24 * 3600_000,
};

/** The [start, end] epoch-ms window to render. `live`/`all` show full history. */
export function viewDomain(
  full: [number, number] | null,
  range: TimeRange,
): [number, number] | null {
  if (!full) return null;
  const [t0, t1] = full;
  const ms = RANGE_MS[range];
  if (ms == null) return full;
  return [Math.max(t0, t1 - ms), t1];
}

/** Keep only series points inside the window; re-rank by value at the window's end. */
export function clipRowsToDomain(
  rows: LeaderboardRow[],
  dom: [number, number] | null,
): LeaderboardRow[] {
  if (!dom) return rows;
  const [t0, t1] = dom;
  const clipped = rows.map((r) => {
    const series = (r.series ?? []).filter((p) => {
      const t = new Date(p.ts).getTime();
      return !Number.isNaN(t) && t >= t0 && t <= t1;
    });
    const last = series.length ? series[series.length - 1] : null;
    const value = last ? last.value_usdc : r.starting_capital_usdc;
    return {
      ...r,
      series,
      current_value_usdc: value,
      pct_return: last ? last.pct : 0,
      abs_pnl_usdc: value - r.starting_capital_usdc,
    };
  });
  clipped.sort((a, b) => b.current_value_usdc - a.current_value_usdc);
  clipped.forEach((r, i) => {
    r.rank = i + 1;
  });
  return clipped;
}

/** Step size (ms) for chart buckets — minimum spacing so we don't over-sample noise. */
export function chartBucketStepMs(spanMs: number): number {
  if (spanMs <= 3600_000) return 60_000; // 1 min
  if (spanMs <= 6 * 3600_000) return 5 * 60_000; // 5 min
  if (spanMs <= 24 * 3600_000) return 15 * 60_000; // 15 min
  if (spanMs <= 7 * 24 * 3600_000) return 60 * 60_000; // 1h
  return 3 * 3600_000;
}

/** ~50 evenly spaced ticks — enough for smooth curves, not so many they look noisy. */
export function chartTimeGrid(t0: number, t1: number, targetPoints = 50): number[] {
  const span = Math.max(0, t1 - t0);
  if (span <= 0) return [t1];
  const minStep = chartBucketStepMs(span);
  const step = Math.max(minStep, Math.ceil(span / Math.max(2, targetPoints - 1)));
  const out: number[] = [];
  let t = t0;
  for (; t < t1; t += step) out.push(t);
  if (!out.length || out[out.length - 1] !== t1) out.push(t1);
  return out;
}

/** @deprecated use chartTimeGrid — kept for tests */
export function downsampleTimestamps(ts: number[], maxPoints = 320): number[] {
  if (ts.length <= maxPoints) return ts;
  const out: number[] = [];
  const step = ts.length / maxPoints;
  for (let i = 0; i < maxPoints; i++) {
    out.push(ts[Math.min(ts.length - 1, Math.floor(i * step))]);
  }
  if (out[out.length - 1] !== ts[ts.length - 1]) out.push(ts[ts.length - 1]);
  return out;
}
