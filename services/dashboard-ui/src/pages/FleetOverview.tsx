import { useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { ErrorBox, Loading, modeBadge, statusBadge } from "../components/common";
import { pct, pnlClass, shortHash, ts, usd } from "../fmt";
import { useAsync } from "../hooks";

export function FleetOverview() {
  const configs = useAsync(() => api.configs(), [], 8000, "configs");
  const runs = useAsync(() => api.runs(), [], 8000, "runs");
  // Launched agents/jobs still alive — a continuous agent's per-wake runs all
  // finalize (completed/failed), so without this the fleet view never shows that
  // the agent itself is ongoing. A job is ongoing until it sets `finished_at`.
  const jobs = useAsync(() => api.jobs(), [], 8000, "jobs");
  const ongoing = (jobs.data ?? []).filter((j) => !j.finished_at);
  const [wakingId, setWakingId] = useState<string | null>(null);

  async function wakeJob(id: string) {
    setWakingId(id);
    try {
      await api.jobWake(id);
    } finally {
      setWakingId(null);
      jobs.reload();
    }
  }

  return (
    <div>
      <h1>Fleet</h1>
      <p className="subtitle">
        Agent configs grouped by config hash, with realized win-rate and P&amp;L. Open a row to
        inspect its latest run.
      </p>

      {configs.error ? <ErrorBox message={configs.error} /> : null}
      {configs.loading && !configs.data ? <Loading what="configs" /> : null}
      {configs.data && configs.data.length === 0 ? (
        <div className="card muted">
          No runs yet. Launch one from <Link to="/configure">Configure &amp; Launch</Link>.
        </div>
      ) : null}
      {configs.data && configs.data.length > 0 ? (
        <table>
          <thead>
            <tr>
              <th>Agent</th>
              <th>Archetype</th>
              <th>Mode</th>
              <th className="num">Runs</th>
              <th className="num">Trades</th>
              <th className="num">Win rate</th>
              <th className="num">Last P&amp;L</th>
              <th>Config</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {configs.data.map((c) => (
              <tr key={c.config_hash}>
                <td>{c.agent_name}</td>
                <td className="muted">{c.archetype}</td>
                <td>{modeBadge(c.mode)}</td>
                <td className="num">{c.runs}</td>
                <td className="num">{c.total_trades}</td>
                <td className="num">
                  {c.settled_trades
                    ? `${pct(c.win_rate)} (${c.won_trades}/${c.settled_trades})`
                    : "—"}
                </td>
                <td className={`num ${pnlClass(c.last_pnl_usdc)}`}>{usd(c.last_pnl_usdc)}</td>
                <td className="muted mono">{shortHash(c.config_hash, 10)}</td>
                <td>
                  <Link to={`/runs/${c.last_run_id}`}>latest →</Link>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}

      {ongoing.length > 0 ? (
        <>
          <h2>Ongoing</h2>
          <table>
            <thead>
              <tr>
                <th>Started</th>
                <th>Agent</th>
                <th>Kind</th>
                <th>Mode</th>
                <th>Status</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {ongoing.map((j) => (
                <tr key={j.job_id}>
                  <td className="muted">{ts(j.started_at)}</td>
                  <td>{j.label}</td>
                  <td className="muted">{j.kind}</td>
                  <td>{j.mode ? modeBadge(j.mode) : "—"}</td>
                  <td>
                    {statusBadge("ongoing")}
                    {j.kind === "watch" ? (
                      <span className="muted">
                        {" "}
                        {j.status === "running" ? "· evaluating" : "· sleeping between wakes"}
                      </span>
                    ) : null}
                  </td>
                  <td>
                    <div className="row-actions">
                      {j.kind === "watch" ? (
                        <button
                          className="btn"
                          disabled={wakingId === j.job_id}
                          title="Evaluate now instead of waiting for the next price-move/timer wake"
                          onClick={() => wakeJob(j.job_id)}
                        >
                          {wakingId === j.job_id ? "Waking…" : "Wake"}
                        </button>
                      ) : null}
                      {j.run_id ? (
                        <Link to={`/runs/${j.run_id}`}>latest →</Link>
                      ) : (
                        <span className="muted">queued</span>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      ) : null}

      <h2>Recent runs</h2>
      {runs.error ? <ErrorBox message={runs.error} /> : null}
      {runs.loading && !runs.data ? <Loading what="runs" /> : null}
      {runs.data && runs.data.length > 0 ? (
        <table>
          <thead>
            <tr>
              <th>Started</th>
              <th>Agent</th>
              <th>Archetype</th>
              <th>Mode</th>
              <th>Status</th>
              <th className="num">P&amp;L</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {runs.data.map((r) => (
              <tr key={r.run_id}>
                <td className="muted">{ts(r.started_at)}</td>
                <td>{r.agent_name}</td>
                <td className="muted">{r.archetype}</td>
                <td>{modeBadge(r.mode)}</td>
                <td>{statusBadge(r.status)}</td>
                <td className={`num ${pnlClass(r.final_pnl_usdc)}`}>{usd(r.final_pnl_usdc)}</td>
                <td>
                  <Link to={`/runs/${r.run_id}`}>open →</Link>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : runs.data ? (
        <div className="muted pad">No runs.</div>
      ) : null}
    </div>
  );
}
