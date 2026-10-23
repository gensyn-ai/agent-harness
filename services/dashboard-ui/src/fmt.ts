// Small display formatters shared across pages.

export function usd(n: number | null | undefined, dp = 2): string {
  if (n === null || n === undefined) return "—";
  const sign = n < 0 ? "-" : "";
  return `${sign}$${Math.abs(n).toFixed(dp)}`;
}

export function pct(n: number | null | undefined, dp = 0): string {
  if (n === null || n === undefined) return "—";
  return `${(n * 100).toFixed(dp)}%`;
}

export function num(n: number | null | undefined, dp = 4): string {
  if (n === null || n === undefined) return "—";
  return n.toFixed(dp);
}

export function shortHash(h: string | null | undefined, n = 10): string {
  if (!h) return "—";
  return h.length > n ? `${h.slice(0, n)}…` : h;
}

export function shortAddr(a: string | null | undefined): string {
  if (!a) return "—";
  return a.length > 13 ? `${a.slice(0, 8)}…${a.slice(-5)}` : a;
}

export function ts(s: string | null | undefined): string {
  if (!s) return "—";
  const d = new Date(s);
  return Number.isNaN(d.getTime()) ? s : d.toLocaleString();
}

// Compact wall-clock time (HH:MM:SS) for the live activity feed.
export function clock(s: string | null | undefined): string {
  if (!s) return "";
  const d = new Date(s);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleTimeString();
}

export function pnlClass(n: number | null | undefined): string {
  if (n === null || n === undefined) return "";
  return n > 0 ? "pos" : n < 0 ? "neg" : "";
}

// Scheduled stop of a "run for X hours" agent: "ends 14:30:00 (2h 05m left)".
export function endsLabel(s: string, nowMs = Date.now()): string {
  const left = Math.max(0, new Date(s).getTime() - nowMs);
  const h = Math.floor(left / 3_600_000);
  const m = Math.floor((left % 3_600_000) / 60_000);
  return `ends ${clock(s)} (${left ? `${h}h ${String(m).padStart(2, "0")}m left` : "stopping"})`;
}
