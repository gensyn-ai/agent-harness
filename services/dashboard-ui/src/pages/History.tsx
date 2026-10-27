import { Fragment, useState } from "react";
import { api } from "../api";
import { ErrorBox, Loading, modeBadge, statusBadge } from "../components/common";
import { byPnlDesc, pct, pnlClass, ts, usd } from "../fmt";
import { useAsync } from "../hooks";
import { RunDetail } from "./RunDetail";

export function History() {
  const configs = useAsync(() => api.configs(), [], undefined, "configs");
  const [open, setOpen] = useState<string | null>(null);
  const rows = byPnlDesc(configs.data ?? [], (c) => c.last_pnl_usdc);

  return (
    <div>
      <h1>History</h1>
      <p className="subtitle">
        Every agent ever run, ranked by settled P&amp;L across all its runs, highest first.
        Agents with nothing settled yet are listed last. Click a row to expand it.
      </p>
      {configs.error ? <ErrorBox message={configs.error} /> : null}
      {configs.loading && !configs.data ? <Loading what="history" /> : null}
      {configs.data && !rows.length ? <div className="muted pad">No runs yet.</div> : null}
      {rows.length ? (
        <table>
          <thead>
            <tr>
              <th className="num">#</th>
              <th>Agent</th>
              <th>Archetype</th>
              <th>Mode</th>
              <th className="num">Runs</th>
              <th className="num">Trades</th>
              <th className="num">Win rate</th>
              <th className="num">Settled P&amp;L</th>
              <th>Last run</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((c, i) => {
              const isOpen = open === c.config_hash;
              return (
                <Fragment key={c.config_hash}>
                  <tr className="clickable" onClick={() => setOpen(isOpen ? null : c.config_hash)}>
                    <td className="num muted">{i + 1}</td>
                    <td>
                      {/* Real button so keyboard and screen-reader users can expand; the row
                          click above still works for the mouse (the event bubbles to it). */}
                      <button type="button" className="row-toggle" aria-expanded={isOpen}>
                        <span className="mono">{isOpen ? "▾" : "▸"}</span> {c.agent_name}
                      </button>
                    </td>
                    <td className="muted">{c.archetype}</td>
                    <td>{modeBadge(c.mode)}</td>
                    <td className="num">{c.runs}</td>
                    <td className="num">{c.total_trades}</td>
                    <td className="num">{c.settled_trades ? pct(c.win_rate) : "—"}</td>
                    <td className={`num ${pnlClass(c.last_pnl_usdc)}`}>{usd(c.last_pnl_usdc)}</td>
                    <td className="muted">{ts(c.last_started_at)}</td>
                    <td>{statusBadge(c.last_status)}</td>
                  </tr>
                  {isOpen ? (
                    <tr>
                      <td colSpan={10}>
                        <RunDetail runId={c.last_run_id} />
                      </td>
                    </tr>
                  ) : null}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      ) : null}
    </div>
  );
}
