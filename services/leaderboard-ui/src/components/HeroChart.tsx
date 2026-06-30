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
import { clock, pctPoints, usd } from "../fmt";
import type { LeaderboardRow } from "../types";

export type Metric = "pct" | "usd";

interface Datum {
  t: number;
  [agent: string]: number;
}

// Build one datum per distinct timestamp across ALL agents, then carry each agent's last
// known value FORWARD to every later timestamp. Agents are marked at different times (and the
// settle/mark daemon skips an unchanged value), so without this a quiet/paper agent's line would
// stop at its last change and lag behind a busier agent. Carrying forward is faithful — an
// unchanged portfolio IS a flat line — and makes every line span to the latest common time.
function buildData(rows: LeaderboardRow[], metric: Metric): Datum[] {
  const allTs = new Set<number>();
  for (const r of rows) {
    for (const p of r.series ?? []) {
      const t = new Date(p.ts).getTime();
      if (!Number.isNaN(t)) allTs.add(t);
    }
  }
  const ts = [...allTs].sort((a, b) => a - b);
  if (!ts.length) return [];
  const data: Datum[] = ts.map((t) => ({ t }));

  for (const r of rows) {
    const pts = (r.series ?? [])
      .map((p) => ({ t: new Date(p.ts).getTime(), v: metric === "pct" ? p.pct : p.value_usdc }))
      .filter((p) => !Number.isNaN(p.t))
      .sort((a, b) => a.t - b.t);
    if (!pts.length) continue;
    let pi = 0;
    let cur: number | undefined;
    for (let i = 0; i < ts.length; i++) {
      if (ts[i] < pts[0].t) continue; // before this agent's first point — no line yet
      while (pi < pts.length && pts[pi].t <= ts[i]) cur = pts[pi++].v;
      if (cur !== undefined) data[i][r.agent_name] = cur;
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
  const data = buildData(rows, metric);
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
  const baseX: [number, number] =
    xDomain ?? (data.length ? [data[0].t, data[data.length - 1].t] : [0, 1]);
  const spanX = baseX[1] - baseX[0];
  const effX: [number, number] | ["dataMin", "dataMax"] =
    spanX > 0 ? [baseX[0], baseX[0] + spanX / 0.9] : ["dataMin", "dataMax"];
  // Over a multi-day window, label ticks by date+time, not just clock time.
  const fmtX = (t: number) => {
    const span = xDomain ? xDomain[1] - xDomain[0] : 0;
    const d = new Date(t);
    return span > 36 * 3600 * 1000
      ? d.toLocaleDateString([], { month: "short", day: "numeric" })
      : clock(d.toISOString());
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
            strokeWidth={2}
            connectNulls
            isAnimationActive={false}
            dot={makeTip(r.agent_name, r.display.color, r.display.avatar, lastT[r.agent_name])}
            activeDot={{ r: 4 }}
          />
        ))}
      </LineChart>
    </ResponsiveContainer>
  );
}
