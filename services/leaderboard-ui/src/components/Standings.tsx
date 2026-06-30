import { Avatar, providerName } from "../avatars";
import { pctPoints, ratio, signClass, usd } from "../fmt";
import type { LeaderboardRow } from "../types";

export function Standings({
  rows,
  onSelect,
}: {
  rows: LeaderboardRow[];
  onSelect: (r: LeaderboardRow) => void;
}) {
  return (
    <table className="standings">
      <thead>
        <tr>
          <th className="num">#</th>
          <th>Agent</th>
          <th>Model</th>
          <th>Scaffold</th>
          <th className="num">Value</th>
          <th className="num">Return</th>
          <th className="num">Open</th>
          <th className="num">Win</th>
          <th className="num">Brier</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.agent_name} onClick={() => onSelect(r)} className="row-click">
            <td className="num rank">{r.rank}</td>
            <td>
              <span className="agent-cell">
                <Avatar color={r.display.color} avatar={r.display.avatar} title={providerName(r.display.avatar)} />
                <span>{r.display.label}</span>
                {r.mode === "live" ? <span className="badge live">live</span> : <span className="badge paper">paper</span>}
              </span>
            </td>
            <td className="muted small">{r.model_identifier}</td>
            <td className="muted small">{r.archetype}</td>
            <td className="num">{usd(r.current_value_usdc)}</td>
            <td className={`num ${signClass(r.pct_return)}`}>{pctPoints(r.pct_return)}</td>
            <td className="num">{r.open_positions?.length ?? 0}</td>
            <td className="num">{ratio(r.win_rate)}</td>
            <td className="num">{r.brier == null ? "—" : r.brier.toFixed(3)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
