// Small display formatters (self-contained — this app does not import the dashboard).

export function usd(n: number | null | undefined, dp = 2): string {
  if (n === null || n === undefined) return "—";
  const sign = n < 0 ? "-" : "";
  return `${sign}$${Math.abs(n).toLocaleString(undefined, { minimumFractionDigits: dp, maximumFractionDigits: dp })}`;
}

export function pctPoints(n: number | null | undefined, dp = 2): string {
  // n is already in percentage points (e.g. 10.0 => "+10.00%").
  if (n === null || n === undefined) return "—";
  const sign = n > 0 ? "+" : "";
  return `${sign}${n.toFixed(dp)}%`;
}

export function ratio(n: number | null | undefined, dp = 0): string {
  // n is a 0..1 fraction (e.g. win_rate).
  if (n === null || n === undefined) return "—";
  return `${(n * 100).toFixed(dp)}%`;
}

export function num(n: number | null | undefined, dp = 4): string {
  if (n === null || n === undefined) return "—";
  return n.toFixed(dp);
}

export function shortHash(h: string | null | undefined, n = 12): string {
  if (!h) return "—";
  return h.length > n ? `${h.slice(0, n)}…` : h;
}

export function ts(s: string | null | undefined): string {
  if (!s) return "—";
  const d = new Date(s);
  return Number.isNaN(d.getTime()) ? s : d.toLocaleString();
}

export function clock(s: string | null | undefined): string {
  if (!s) return "";
  const d = new Date(s);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleTimeString();
}

export function signClass(n: number | null | undefined): string {
  if (n === null || n === undefined) return "";
  return n > 0 ? "pos" : n < 0 ? "neg" : "";
}
