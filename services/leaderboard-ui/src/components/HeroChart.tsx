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

function buildData(rows: LeaderboardRow[], metric: Metric): Datum[] {
  const byT = new Map<number, Datum>();
  for (const r of rows) {
    for (const p of r.series ?? []) {
      const t = new Date(p.ts).getTime();
      if (Number.isNaN(t)) continue;
      let row = byT.get(t);
      if (!row) {
        row = { t };
        byT.set(t, row);
      }
      row[r.agent_name] = metric === "pct" ? p.pct : p.value_usdc;
    }
  }
  return [...byT.values()].sort((a, b) => a.t - b.t);
}

function lastTimes(rows: LeaderboardRow[]): Record<string, number> {
  const out: Record<string, number> = {};
  for (const r of rows) {
    const tsList = (r.series ?? [])
      .map((p) => new Date(p.ts).getTime())
      .filter((t) => !Number.isNaN(t));
    if (tsList.length) out[r.agent_name] = Math.max(...tsList);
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
        <CartesianGrid strokeDasharray="3 3" stroke="rgba(250,215,209,0.12)" />
        <XAxis
          dataKey="t"
          type="number"
          scale="time"
          domain={effX}
          allowDataOverflow={spanX > 0}
          tickFormatter={fmtX}
          stroke="#a3a3a3"
          fontSize={12}
        />
        <YAxis
          tickFormatter={fmtY}
          stroke="#a3a3a3"
          fontSize={12}
          width={72}
          domain={yDomain ?? ["auto", "auto"]}
          allowDataOverflow={!!yDomain}
        />
        <Tooltip
          contentStyle={{
            background: "#1e1816",
            border: "1px solid rgba(250,215,209,0.2)",
            borderRadius: 0,
            color: "#e5e5e5",
            fontFamily: "var(--font-body)",
          }}
          labelStyle={{ color: "#a3a3a3" }}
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
