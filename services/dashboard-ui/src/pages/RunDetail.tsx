import { useState } from "react";
import { useParams } from "react-router-dom";
import { api } from "../api";
import { CalibrationChart } from "../components/CalibrationChart";
import { EquityChart } from "../components/EquityChart";
import { ErrorBox, Loading, StatCard, modeBadge, statusBadge } from "../components/common";
import { num, pct, pnlClass, shortAddr, ts, usd } from "../fmt";
import { useAsync } from "../hooks";
import type { RunMetrics, TrajStep, TrajTrade, Trajectory } from "../types";

export function RunDetail() {
  const { runId } = useParams();
  const id = runId ?? "";
  const traj = useAsync<Trajectory>(() => api.run(id), [id], undefined, `run:${id}`);
  const metrics = useAsync<RunMetrics>(
    () => api.runMetrics(id),
    [id],
    undefined,
    `run-metrics:${id}`,
  );

  if (!id) return <ErrorBox message="missing run id" />;
  if (traj.error) return <ErrorBox message={traj.error} />;
  if (!traj.data) return <Loading what="run" />;

  const run = traj.data.run;
  const m = metrics.data;

  return (
    <div>
      <h1>{run.agent_name}</h1>
      <p className="subtitle">
        {run.archetype} · {modeBadge(run.mode)} · {statusBadge(run.status)} ·{" "}
        {run.model_identifier} · <span className="mono">{run.run_id.slice(0, 12)}…</span> ·{" "}
        {ts(run.started_at)}
      </p>
      {run.error ? <ErrorBox message={run.error} /> : null}

      <h2>Metrics</h2>
      {metrics.error ? <ErrorBox message={metrics.error} /> : null}
      {m ? (
        <div className="grid-stats">
          <StatCard
            label="Realized P&amp;L"
            value={usd(m.realized_pnl_usdc)}
            tone={m.realized_pnl_usdc > 0 ? "pos" : m.realized_pnl_usdc < 0 ? "neg" : ""}
            hint={`${m.settled_trades} settled / ${m.trades} filled`}
          />
          <StatCard label="Unrealized (paper)" value={usd(m.final_pnl_usdc)} hint="end-of-run mark" />
          <StatCard
            label="Win rate"
            value={m.win_rate === null ? "—" : pct(m.win_rate)}
            hint={`${m.won_trades}/${m.settled_trades} settled`}
          />
          <StatCard
            label="Max drawdown"
            value={usd(m.max_drawdown_usdc)}
            hint="peak-to-trough realized"
          />
          <StatCard
            label="Sharpe-style"
            value={m.sharpe === null ? "—" : num(m.sharpe, 3)}
            hint="mean / stdev per trade"
          />
          <StatCard
            label="Brier"
            value={m.brier === null ? "—" : num(m.brier, 3)}
            hint={`${m.n_agent_estimates}/${m.n_scored} from agent est.`}
          />
        </div>
      ) : (
        <Loading what="metrics" />
      )}

      {m ? (
        <div className="grid-2">
          <div>
            <h2>Equity curve</h2>
            <EquityChart points={m.equity_curve} />
          </div>
          <div>
            <h2>Calibration</h2>
            <CalibrationChart bins={m.calibration} />
          </div>
        </div>
      ) : null}

      <h2>Trades ({traj.data.trades.length})</h2>
      {traj.data.trades.length ? (
        <TradesTable trades={traj.data.trades} />
      ) : (
        <div className="muted pad">No trades placed (the agent passed).</div>
      )}

      <h2>Trajectory ({traj.data.steps.length} steps)</h2>
      {traj.data.steps.map((s) => (
        <StepRow key={s.step_id ?? s.step_idx} step={s} />
      ))}
    </div>
  );
}

function TradesTable({ trades }: { trades: TrajTrade[] }) {
  return (
    <table>
      <thead>
        <tr>
          <th>Market</th>
          <th>Outcome</th>
          <th className="num">Shares</th>
          <th className="num">Fill</th>
          <th>Status</th>
          <th>Settled</th>
          <th className="num">Realized</th>
        </tr>
      </thead>
      <tbody>
        {trades.map((t, i) => {
          const realized =
            t.market_settled ? (t.payout_usdc ?? 0) - (t.fill_usdc ?? 0) : null;
          return (
            <tr key={t.trade_id ?? i}>
              <td title={t.market_address}>{t.market_question || shortAddr(t.market_address)}</td>
              <td>{t.outcome_label ? `${t.outcome_idx} · ${t.outcome_label}` : t.outcome_idx}</td>
              <td className="num">{num(t.shares, 4)}</td>
              <td className="num">{usd(t.fill_usdc)}</td>
              <td>{t.status}</td>
              <td>
                {t.market_settled ? (
                  t.won ? (
                    <span className="pos">won</span>
                  ) : (
                    <span className="neg">lost</span>
                  )
                ) : (
                  <span className="muted">pending</span>
                )}
              </td>
              <td className={`num ${pnlClass(realized)}`}>
                {realized === null ? "—" : usd(realized)}
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

function StepRow({ step }: { step: TrajStep }) {
  const [open, setOpen] = useState(false);
  const params: Record<string, unknown> = step.action_params_json ?? {};
  const result: Record<string, unknown> = step.action_result_json ?? {};
  const reasoning = typeof params.reasoning === "string" ? params.reasoning : "";
  const estimates = params.estimates;
  const resultStatus = typeof result.status === "string" ? result.status : "";
  const resultReason =
    typeof result.reason === "string"
      ? result.reason
      : typeof result.error === "string"
        ? result.error
        : "";

  return (
    <div className="step">
      <div className="step-head" onClick={() => setOpen((o) => !o)}>
        <span className="step-idx">#{step.step_idx}</span>
        <span>{step.action_type}</span>
        {resultStatus ? <span className="muted">→ {resultStatus}</span> : null}
        <span className="spacer" />
        {step.latency_ms != null ? <span className="muted">{step.latency_ms} ms</span> : null}
        <span className="muted">{open ? "▾" : "▸"}</span>
      </div>
      {open ? (
        <div className="step-body">
          <dl className="kv">
            {reasoning ? (
              <>
                <dt>reasoning</dt>
                <dd>{reasoning}</dd>
              </>
            ) : null}
            {estimates ? (
              <>
                <dt>estimates</dt>
                <dd>{JSON.stringify(estimates)}</dd>
              </>
            ) : null}
            {params.market_address ? (
              <>
                <dt>market</dt>
                <dd>{String(params.market_address)}</dd>
              </>
            ) : null}
            {params.outcome_idx != null ? (
              <>
                <dt>outcome</dt>
                <dd>{String(params.outcome_idx)}</dd>
              </>
            ) : null}
            {params.size_usdc != null ? (
              <>
                <dt>size_usdc</dt>
                <dd>{String(params.size_usdc)}</dd>
              </>
            ) : null}
            {resultReason ? (
              <>
                <dt>result</dt>
                <dd>{resultReason}</dd>
              </>
            ) : null}
            {params.retried_parse ? (
              <>
                <dt>parse</dt>
                <dd>retried after unparseable output</dd>
              </>
            ) : null}
          </dl>
          {step.llm_response_raw ? (
            <>
              <div className="estimate-note">raw model output</div>
              <pre className="code">{step.llm_response_raw}</pre>
            </>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
