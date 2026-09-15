import {
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { avatarLetter } from "../avatars";
import { pctPoints, usd } from "../fmt";
import type { LeaderboardRow } from "../types";
import { chartTimeGrid } from "../zoom";

export type Metric = "pct" | "usd";

interface Datum {
  t: number;
  [agent: string]: number;
}

// Sample ~50 evenly spaced points per visible window and connect with smooth lines
// (like the Delphi market probability chart). Buckets use the mean mark in each
// interval so transient quote flicker doesn't dominate the shape.
function buildData(rows: LeaderboardRow[], metric: Metric, xDomain?: [number, number]): Datum[] {
  const [domLo, domHi] = xDomain ?? [null, null];
  let t0 = domLo ?? Infinity;
  let t1 = domHi ?? -Infinity;
  if (domLo == null || domHi == null) {
    for (const r of rows) {
      for (const p of r.series ?? []) {
        const t = new Date(p.ts).getTime();
        if (Number.isNaN(t)) continue;
        if (t < t0) t0 = t;
        if (t > t1) t1 = t;
      }
    }
  }
  if (!Number.isFinite(t0) || !Number.isFinite(t1) || t0 > t1) return [];
  const grid = chartTimeGrid(t0, t1);
  if (grid.length < 2) return grid.map((t) => ({ t }));
  const data: Datum[] = grid.map((t) => ({ t }));

  for (const r of rows) {
    const pts = (r.series ?? [])
      .map((p) => ({ t: new Date(p.ts).getTime(), v: metric === "pct" ? p.pct : p.value_usdc }))
      .filter((p) => !Number.isNaN(p.t))
      .sort((a, b) => a.t - b.t);
    if (!pts.length) continue;

    for (let gi = 0; gi < grid.length; gi++) {
      const end = grid[gi];
      const start = gi === 0 ? -Infinity : grid[gi - 1];
      const inBucket = pts.filter((p) => p.t > start && p.t <= end);
      if (inBucket.length) {
        const mean = inBucket.reduce((s, p) => s + p.v, 0) / inBucket.length;
        data[gi][r.agent_name] = mean;
      } else {
        // Carry the last known value into quiet buckets (flat portfolio between marks).
        let last: number | undefined;
        for (const p of pts) {
          if (p.t <= end) last = p.v;
          else break;
        }
        if (last !== undefined) data[gi][r.agent_name] = last;
      }
    }
  }
  return data;
}

// Every active agent's value is carried forward to the latest common timestamp, so each line's
// tip (and avatar) sits at that same right-edge time — agents share one "now", never staggered.
function lastTimes(rows: LeaderboardRow[]): Record<string, number> {
  let globalMax = -Infinity;
  for (const r of rows) {
    for (const p of r.series ?? []) {
      const t = new Date(p.ts).getTime();
      if (!Number.isNaN(t) && t > globalMax) globalMax = t;
    }
  }
  const out: Record<string, number> = {};
  if (globalMax === -Infinity) return out;
  for (const r of rows) {
    if ((r.series ?? []).some((p) => !Number.isNaN(new Date(p.ts).getTime()))) {
      out[r.agent_name] = globalMax;
    }
  }
  return out;
}

// A custom dot that draws the agent's avatar ONLY at its line's live tip.
function makeTip(agent: string, color: string, avatar: string | null | undefined, lastT: number) {
  return function Tip(props: { cx?: number; cy?: number; payload?: Datum }) {
    const { cx, cy, payload } = props;
    if (cx == null || cy == null || !payload || payload.t !== lastT) {
      return <g />; // not the tip — render nothing
    }
    return (
      <g>
        <circle cx={cx} cy={cy} r={11} fill={color} stroke="#fff" strokeWidth={1.5} />
        <text
          x={cx}
          y={cy}
          textAnchor="middle"
          dominantBaseline="central"
          fontSize={11}
          fontWeight={700}
          fill="#fff"
        >
          {avatarLetter(avatar)}
        </text>
      </g>
    );
  };
}

export function HeroChart({
  rows,
  metric,
  xDomain,
  yDomain,
}: {
  rows: LeaderboardRow[];
  metric: Metric;
  xDomain?: [number, number]; // fixed time frame (replay) — lines grow within it
  yDomain?: [number, number]; // fixed value range (replay) — no per-frame y jumps
}) {
  const baseX: [number, number] =
    xDomain ?? (rows.length && rows[0].series?.length
      ? (() => {
          let lo = Infinity;
          let hi = -Infinity;
          for (const r of rows) {
            for (const p of r.series ?? []) {
              const t = new Date(p.ts).getTime();
              if (Number.isNaN(t)) continue;
              if (t < lo) lo = t;
              if (t > hi) hi = t;
            }
          }
          return lo <= hi ? [lo, hi] : [0, 1];
        })()
      : [0, 1]);
  const data = buildData(rows, metric, baseX);
  const lastT = lastTimes(rows);
  const fmtY = metric === "pct" ? (v: number) => pctPoints(v, 0) : (v: number) => usd(v, 0);

  // % return: anchor the axis to a calm default window (−5% … +10%) so tiny swings early in a
  // competition don't look dramatic; only expand when an agent's return actually breaks those
  // bounds. USD stays plain auto-fit, and a replay frame (yDomain) always takes precedence.
  const pctFloorDomain = (): [number, number] => {
    let lo = -5;
    let hi = 10;
    for (const d of data) {
      for (const k in d) {
        if (k === "t") continue;
        const v = d[k];
        if (v < lo) lo = v;
        if (v > hi) hi = v;
      }
    }
    return [lo, hi];
  };
  const yAxisDomain = yDomain ?? (metric === "pct" ? pctFloorDomain() : ["auto", "auto"]);

  // Place the last data point (and its tip avatar) at ~90% of the axis so the icon
  // fully fits inside the plot instead of clipping at the right edge. We widen the
  // domain's right side by 1/0.9 of the span; the live tip then lands at x=90%.
  const spanX = baseX[1] - baseX[0];
  const effX: [number, number] | ["dataMin", "dataMax"] =
    spanX > 0 ? [baseX[0], baseX[0] + spanX / 0.9] : ["dataMin", "dataMax"];
  // Over a multi-day window, label ticks by date+time, not just clock time.
  const fmtX = (t: number) => {
    const d = new Date(t);
    if (spanX <= 3 * 3600_000) {
      return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    }
    if (spanX <= 36 * 3600_000) {
      return d.toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
    }
    return d.toLocaleDateString([], { month: "short", day: "numeric" });
  };

  if (!data.length) {
    return <div className="muted pad">No portfolio history yet — start a run or seed the demo.</div>;
  }

  return (
    <ResponsiveContainer width="100%" height={420}>
      <LineChart data={data} margin={{ top: 16, right: 40, bottom: 24, left: 8 }}>
        {/* axis/grid stroke colors are themed in styles.css via recharts classes */}
        <CartesianGrid strokeDasharray="3 3" stroke="var(--chart-grid)" />
        <XAxis
          dataKey="t"
          type="number"
          scale="time"
          domain={effX}
          allowDataOverflow={spanX > 0}
          tickFormatter={fmtX}
          stroke="var(--chart-axis)"
          fontSize={12}
        />
        <YAxis
          tickFormatter={fmtY}
          stroke="var(--chart-axis)"
          fontSize={12}
          width={72}
          domain={yAxisDomain}
          allowDataOverflow={!!yDomain}
        />
        <Tooltip
          contentStyle={{
            background: "var(--surface-elev)",
            border: "1px solid var(--border)",
            borderRadius: 0,
            color: "var(--text)",
            fontFamily: "var(--font-body)",
          }}
          labelStyle={{ color: "var(--text-muted)" }}
          itemStyle={{ color: "var(--text)" }}
          labelFormatter={(t) => new Date(Number(t)).toLocaleString()}
          formatter={(v: number, name: string) => [metric === "pct" ? pctPoints(v, 2) : usd(v), name]}
        />
        {rows.map((r) => (
          <Line
            key={r.agent_name}
            type="monotone"
            dataKey={r.agent_name}
            name={r.display.label}
            stroke={r.display.color}
            strokeWidth={2.5}
            strokeLinecap="round"
            strokeLinejoin="round"
            connectNulls
            isAnimationActive={false}
            dot={makeTip(r.agent_name, r.display.color, r.display.avatar, lastT[r.agent_name])}
            activeDot={{ r: 5, strokeWidth: 0 }}
          />
        ))}
      </LineChart>
    </ResponsiveContainer>
  );
}
