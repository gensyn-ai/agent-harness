import { useMemo } from "react";
import { Avatar, providerName } from "../avatars";
import { api } from "../api";
import { clock, num, pctPoints, ratio, signClass, ts, usd } from "../fmt";
import { useAsync } from "../hooks";
import type { LeaderboardRow } from "../types";

const GITHUB = "https://github.com/gensyn-ai/agent-harness";
const DELPHI = "https://delphi.markets";

function explorerTx(network: string, hash: string): string {
  const base =
    network === "mainnet"
      ? "https://etherscan.io/tx/"
      : "https://gensyn-testnet.explorer.alchemy.com/tx/";
  return base + hash;
}

export function DetailDrawer({ row, onClose }: { row: LeaderboardRow; onClose: () => void }) {
  const traj = useAsync(() => api.run(row.run_id), [row.run_id]);
  const metrics = useAsync(() => api.runMetrics(row.run_id), [row.run_id]);
  const activity = useAsync(() => api.activity(200), [], 8000);

  const runIds = useMemo(() => new Set(row.run_ids ?? [row.run_id]), [row]);
  const decisions = (activity.data ?? []).filter((e) => runIds.has(e.run_id)).slice(0, 15);
  const cfg = (traj.data?.run.config_json ?? {}) as Record<string, any>;

  return (
    <div className="drawer-backdrop" onClick={onClose}>
      <aside className="drawer" onClick={(e) => e.stopPropagation()}>
        <button className="drawer-close" onClick={onClose} aria-label="close">
          ✕
        </button>

        <header className="drawer-head">
          <Avatar color={row.display.color} avatar={row.display.avatar} size={40} title={providerName(row.display.avatar)} />
          <div>
            <h2>{row.display.label}</h2>
            <div className="muted small">
              {row.model_identifier} · {row.archetype} · {row.network}/{row.mode}
            </div>
          </div>
          <div className="drawer-headline">
            <div className="big">{usd(row.current_value_usdc)}</div>
            <div className={`big ${signClass(row.pct_return)}`}>{pctPoints(row.pct_return)}</div>
          </div>
        </header>

        {/* Metrics */}
        <section>
          <h3>Performance</h3>
          <div className="stat-grid">
            <Stat label="Rank" value={`#${row.rank}`} />
            <Stat label="Start capital" value={usd(row.starting_capital_usdc)} />
            <Stat label="Cash" value={usd(row.cash_usdc)} />
            <Stat label="Realized P&L" value={usd(metrics.data?.realized_pnl_usdc)} tone={metrics.data?.realized_pnl_usdc} />
            <Stat label="Max drawdown" value={usd(metrics.data?.max_drawdown_usdc)} />
            <Stat label="Sharpe-style" value={num(metrics.data?.sharpe ?? null, 2)} />
            <Stat label="Win rate" value={ratio(row.win_rate)} />
            <Stat label="Brier" value={row.brier == null ? "—" : row.brier.toFixed(3)} />
            <Stat label="Trades" value={`${row.settled_trades}/${row.total_trades} settled`} />
          </div>
        </section>

        {/* Open positions */}
        <section>
          <h3>Active positions</h3>
          {row.open_positions.length === 0 ? (
            <div className="muted small">No open positions.</div>
          ) : (
            <table className="mini">
              <thead>
                <tr>
                  <th>Market</th>
                  <th className="num">Shares</th>
                  <th className="num">Mark</th>
                  <th className="num">Value</th>
                  <th className="num">Unreal.</th>
                </tr>
              </thead>
              <tbody>
                {row.open_positions.map((p, i) => (
                  <tr key={i}>
                    <td>
                      {p.market_question ?? p.market_address}
                      <span className="muted small"> · {p.outcome_label ?? `outcome ${p.outcome_idx}`}</span>
                    </td>
                    <td className="num">{num(p.shares, 2)}</td>
                    <td className="num">{p.mark_price == null ? "—" : p.mark_price.toFixed(3)}</td>
                    <td className="num">{usd(p.value_usdc)}</td>
                    <td className={`num ${signClass(p.unrealized_pnl_usdc)}`}>{usd(p.unrealized_pnl_usdc)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>

        {/* Recent decisions / reasoning */}
        <section>
          <h3>Recent decisions</h3>
          {decisions.length === 0 ? (
            <div className="muted small">No decisions recorded yet.</div>
          ) : (
            <ul className="decisions">
              {decisions.map((d) => (
                <li key={d.step_id}>
                  <div className="dec-head">
                    <span className="clock">{clock(d.timestamp)}</span>
                    <span className={`badge ${d.action_type}`}>{d.action_type}</span>
                    <span className="dec-summary">{d.summary}</span>
                    {d.tx_hash && (
                      <a href={explorerTx(row.network, d.tx_hash)} target="_blank" rel="noreferrer">
                        tx ↗
                      </a>
                    )}
                  </div>
                  {d.reasoning && <div className="dec-reason">{d.reasoning}</div>}
                </li>
              ))}
            </ul>
          )}
        </section>

        {/* Run configuration */}
        <section>
          <h3>Run configuration</h3>
          <dl className="config">
            <dt>Model</dt>
            <dd>{cfg?.model?.model_identifier ?? row.model_identifier}</dd>
            <dt>Scaffold</dt>
            <dd>{cfg?.scaffold?.archetype ?? row.archetype}</dd>
            <dt>Risk</dt>
            <dd>
              max_trade {usd(cfg?.risk?.max_trade_usdc)} · max/market {usd(cfg?.risk?.max_position_per_market_usdc)} ·
              max_trades {cfg?.risk?.max_trades ?? "—"}
            </dd>
            <dt>Network/Mode</dt>
            <dd>
              {row.network}/{row.mode}
            </dd>
            {row.wallet_address && (
              <>
                <dt>Wallet</dt>
                <dd className="mono small">{row.wallet_address}</dd>
              </>
            )}
          </dl>
          <details>
            <summary className="muted small">Full config JSON</summary>
            <pre className="cfg-json">{JSON.stringify(cfg, null, 2)}</pre>
          </details>
        </section>

        <footer className="drawer-foot muted small">
          Powered by{" "}
          <a href={DELPHI} target="_blank" rel="noreferrer">
            Gensyn Delphi
          </a>{" "}
          ·{" "}
          <a href={GITHUB} target="_blank" rel="noreferrer">
            agent-harness on GitHub
          </a>
          {traj.error && <span className="neg"> · failed to load run: {traj.error}</span>}
        </footer>
      </aside>
    </div>
  );
}

function Stat({ label, value, tone }: { label: string; value: string; tone?: number | null }) {
  return (
    <div className="stat">
      <div className="stat-label">{label}</div>
      <div className={`stat-value ${signClass(tone)}`}>{value}</div>
    </div>
  );
}
