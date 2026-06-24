import {
  CartesianGrid,
  ReferenceLine,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
  ZAxis,
} from "recharts";
import type { CalibrationBin } from "../types";

const ACCENT = "#fad7d1";
const GRID = "rgba(250,215,209,0.15)";
const AXIS = "#a3a3a3";

export function CalibrationChart({ bins }: { bins: CalibrationBin[] }) {
  const pts = bins
    .filter((b) => b.count > 0 && b.predicted !== null && b.observed !== null)
    .map((b) => ({
      predicted: b.predicted as number,
      observed: b.observed as number,
      count: b.count,
    }));

  if (!pts.length) {
    return (
      <div className="muted pad">
        No scored predictions yet — calibration appears once bets resolve.
      </div>
    );
  }

  return (
    <div className="chart-wrap">
      <ResponsiveContainer width="100%" height={260}>
        <ScatterChart margin={{ top: 8, right: 16, bottom: 16, left: 0 }}>
          <CartesianGrid stroke={GRID} />
          <XAxis
            type="number"
            dataKey="predicted"
            domain={[0, 1]}
            stroke={AXIS}
            tick={{ fontSize: 11 }}
            label={{ value: "predicted prob", position: "insideBottom", offset: -6, fill: AXIS }}
          />
          <YAxis
            type="number"
            dataKey="observed"
            domain={[0, 1]}
            stroke={AXIS}
            tick={{ fontSize: 11 }}
            label={{ value: "observed freq", angle: -90, position: "insideLeft", fill: AXIS }}
          />
          <ZAxis type="number" dataKey="count" range={[50, 360]} name="bets" />
          <ReferenceLine
            segment={[
              { x: 0, y: 0 },
              { x: 1, y: 1 },
            ]}
            stroke="#737373"
            strokeDasharray="4 4"
            ifOverflow="extendDomain"
          />
          <Tooltip
            cursor={{ strokeDasharray: "3 3" }}
            contentStyle={{ background: "#171717", border: "1px solid " + GRID, fontSize: 12 }}
            labelStyle={{ color: AXIS }}
          />
          <Scatter data={pts} fill={ACCENT} />
        </ScatterChart>
      </ResponsiveContainer>
      <div className="estimate-note">Points on the dashed diagonal are perfectly calibrated.</div>
    </div>
  );
}
