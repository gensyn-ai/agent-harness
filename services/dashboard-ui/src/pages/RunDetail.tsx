import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { api } from "../api";
import { ActionLine } from "../components/ActivityFeed";
import { CalibrationChart } from "../components/CalibrationChart";
import { EquityChart } from "../components/EquityChart";
import { ErrorBox, Loading, StatCard, modeBadge, statusBadge } from "../components/common";
import { clock, num, pct, pnlClass, shortAddr, ts, usd } from "../fmt";
import { useAsync } from "../hooks";
import type {
  ActivityEvent,
  ConfigHistory,
  ConfigSummary,
  RunMetrics,
  SettlementStatus,
  TrajStep,
  TrajTrade,
  Trajectory,
} from "../types";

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
  const jobs = useAsync(() => api.jobs(), [], 3000, "jobs");
  // Fleet numbers are this config across every wake. This page is one run.
  const configs = useAsync(() => api.configs(), [id], undefined, "configs");
  const configHash = traj.data?.run.config_hash ?? "";
  const history = useAsync<ConfigHistory | null>(
    () => (configHash ? api.configHistory(configHash) : Promise.resolve(null)),
    [configHash],
    undefined,
    configHash ? `config-history:${configHash}` : undefined,
  );
  const [stopping, setStopping] = useState(false);
  const [stopErr, setStopErr] = useState<string | null>(null);
  const [settling, setSettling] = useState(false);
  const [settleMsg, setSettleMsg] = useState<string | null>(null);
  const [settleErr, setSettleErr] = useState<string | null>(null);

  if (!id) return <ErrorBox message="missing run id" />;
  if (traj.error) return <ErrorBox message={traj.error} />;
  if (!traj.data) return <Loading what="run" />;

  const run = traj.data.run;
  const m = metrics.data;
  const record = (configs.data ?? []).find(
    (c) => c.config_hash === run.config_hash || c.run_ids.includes(run.run_id),
  );
  const manyWakes = (record?.runs ?? 0) > 1;
  const recordMetrics = manyWakes ? history.data?.metrics : undefined;
  const shown = recordMetrics ?? m;
  const shownTrades = recordMetrics && history.data ? history.data.trades : traj.data.trades;
  const job = (jobs.data ?? []).find(
    (j) =>
      !j.finished_at &&
      (j.run_id === run.run_id ||
        (j.run_ids ?? []).includes(run.run_id) ||
        (run.status === "running" && j.label === run.agent_name)),
  );
  const canStop = run.status === "running" || Boolean(job);

  async function stopAgent() {
    setStopErr(null);
    setStopping(true);
    try {
      await api.runStop(run.run_id);
      jobs.reload();
      traj.reload();
    } catch (e) {
      setStopErr(e instanceof Error ? e.message : String(e));
    } finally {
      setStopping(false);
    }
  }

  async function refreshSettlement() {
    setSettleErr(null);
    setSettleMsg(null);
    setSettling(true);
    try {
      const res = await api.settleTrades(run.agent_name);
      setSettleMsg(res.message);
      traj.reload();
      metrics.reload();
    } catch (e) {
      setSettleErr(e instanceof Error ? e.message : String(e));
    } finally {
      setSettling(false);
    }
  }

  return (
    <div>
      <div className="toolbar" style={{ alignItems: "flex-start", marginBottom: 8 }}>
        <div style={{ flex: 1 }}>
          <h1 style={{ marginBottom: 4 }}>{run.agent_name}</h1>
          <p className="subtitle" style={{ marginBottom: 0 }}>
            {run.archetype} · {modeBadge(run.mode)} · {statusBadge(run.status)} ·{" "}
            {run.model_identifier} · <span className="mono">{run.run_id.slice(0, 12)}…</span> ·{" "}
            {ts(run.started_at)}
          </p>
        </div>
        <div style={{ display: "flex", gap: 8, flexShrink: 0 }}>
          <button
            className="btn"
            disabled={settling}
            title="Ask Delphi which of this agent's markets have resolved; update won/lost and P&L"
            onClick={() => void refreshSettlement()}
          >
            {settling ? "Refreshing…" : "Refresh settlement"}
          </button>
          {canStop ? (
            <button
              className="btn btn-danger"
              disabled={stopping || job?.status === "stopping"}
              title={
                job
                  ? "Stop this agent after the current step finishes"
                  : "Clear this stale row (no worker in this dashboard process)"
              }
              onClick={() => void stopAgent()}
            >
              {stopping || job?.status === "stopping" ? "Stopping…" : "Stop agent"}
            </button>
          ) : null}
        </div>
      </div>
      {stopErr ? <ErrorBox message={stopErr} /> : null}
      {settleErr ? <ErrorBox message={settleErr} /> : null}
      {settleMsg ? <p className="muted" style={{ marginTop: 0 }}>{settleMsg}</p> : null}
      {run.error ? <ErrorBox message={run.error} /> : null}

      <AgentConfigSummary run={run} />

      {manyWakes && record ? (
        <ConfigRecord
          record={record}
          settledPnl={recordMetrics?.realized_pnl_usdc ?? record.last_pnl_usdc}
        />
      ) : null}

      <h2>{recordMetrics ? "Record" : "Metrics"}</h2>
      {recordMetrics ? (
        <p className="subtitle">
          These numbers cover every wake of this config. The two steps at the bottom are only
          the wake this page opened on, which is why that wake’s own P&amp;L is empty.
        </p>
      ) : null}
      {metrics.error && !recordMetrics ? <ErrorBox message={metrics.error} /> : null}
      {history.error && manyWakes ? <ErrorBox message={history.error} /> : null}
      {shown ? (
        <div className="grid-stats">
          <StatCard
            label="Realized P&amp;L"
            value={usd(shown.realized_pnl_usdc)}
            tone={shown.realized_pnl_usdc > 0 ? "pos" : shown.realized_pnl_usdc < 0 ? "neg" : ""}
            hint={`${shown.settled_trades} settled / ${shown.trades} filled`}
          />
          <StatCard
            label={run.mode === "live" ? "Unrealized" : "Unrealized (paper)"}
            value={usd(shown.final_pnl_usdc)}
            hint={
              recordMetrics
                ? "last mark of open positions"
                : run.mode === "live"
                  ? "not stored on this wake"
                  : "end-of-run mark"
            }
          />
          <StatCard
            label="Win rate"
            value={shown.win_rate === null ? "—" : pct(shown.win_rate)}
            hint={`${shown.won_trades}/${shown.settled_trades} settled`}
          />
          <StatCard
            label="Max drawdown"
            value={usd(shown.max_drawdown_usdc)}
            hint="peak-to-trough realized"
          />
          <StatCard
            label="Sharpe-style"
            value={shown.sharpe === null ? "—" : num(shown.sharpe, 3)}
            hint="mean / stdev per trade"
          />
          <StatCard
            label="Brier"
            value={shown.brier === null ? "—" : num(shown.brier, 3)}
            hint={`${shown.n_agent_estimates}/${shown.n_scored} from agent est.`}
          />
        </div>
      ) : (
        <Loading what="metrics" />
      )}

      {shown ? (
        <div className="grid-2">
          <div>
            <h2>Equity curve</h2>
            <EquityChart points={shown.equity_curve} />
          </div>
          <div>
            <h2>Calibration</h2>
            <CalibrationChart bins={shown.calibration} />
          </div>
        </div>
      ) : null}

      <h2>
        Trades (
        {recordMetrics && history.data
          ? `${shownTrades.length} of ${history.data.trade_count}`
          : traj.data.trades.length}
        )
      </h2>
      <SettlementBar
        runId={id}
        agentName={run.agent_name}
        onSettled={() => {
          traj.reload();
          metrics.reload();
        }}
      />
      {shownTrades.length ? (
        <TradesTable trades={shownTrades} />
      ) : (
        <div className="muted pad">No trades placed (the agent passed).</div>
      )}

      {recordMetrics && history.data ? (
        <>
          <h2>
            Decisions ({history.data.decisions.length} of {history.data.step_count})
          </h2>
          <p className="subtitle">Newest decisions across every wake, not just this page’s run.</p>
          <ol className="ev-list">
            {history.data.decisions.map((ev) => (
              <DecisionLine key={ev.step_id} ev={ev} />
            ))}
          </ol>
        </>
      ) : null}

      <h2>
        {recordMetrics ? "This wake" : "Trajectory"} ({traj.data.steps.length}{" "}
        {traj.data.steps.length === 1 ? "step" : "steps"})
      </h2>
      {recordMetrics ? (
        <p className="subtitle">
          Only the run you opened. A continuous agent starts a new run every wake, so this one
          can be a couple of steps while the record above holds the rest.
        </p>
      ) : null}
      {traj.data.steps.map((s) => (
        <StepRow key={s.step_id ?? s.step_idx} step={s} />
      ))}
    </div>
  );
}

function DecisionLine({ ev }: { ev: ActivityEvent }) {
  return (
    <li className="ev">
      <div className="ev-row">
        <span className="ev-ts">{clock(ev.timestamp)}</span>
        <ActionLine ev={ev} />
        <span className="spacer" />
        <Link className="ev-open" to={`/runs/${ev.run_id}`}>
          open →
        </Link>
      </div>
      {ev.reasoning ? <div className="ev-why">{ev.reasoning}</div> : null}
    </li>
  );
}

function ConfigRecord({
  record,
  settledPnl,
}: {
  record: ConfigSummary;
  settledPnl: number | null;
}) {
  return (
    <>
      <h2>Config record</h2>
      <p className="subtitle">
        These are the Fleet numbers: every run of this config, not this wake.
      </p>
      <div className="grid-stats">
        <StatCard label="Runs" value={String(record.runs)} />
        <StatCard label="Trades" value={String(record.total_trades)} hint="filled, all runs" />
        <StatCard
          label="Win rate"
          value={record.win_rate === null ? "—" : pct(record.win_rate)}
          hint={
            record.settled_trades
              ? `${record.won_trades}/${record.settled_trades} settled`
              : "nothing settled"
          }
        />
        <StatCard
          label="Settled P&L"
          value={usd(settledPnl)}
          tone={(settledPnl ?? 0) > 0 ? "pos" : (settledPnl ?? 0) < 0 ? "neg" : ""}
          hint="realized across settled trades"
        />
      </div>
    </>
  );
}

function asRecord(v: unknown): Record<string, unknown> | null {
  return v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : null;
}

function strList(v: unknown): string[] {
  if (!Array.isArray(v)) return [];
  return v.filter((x): x is string => typeof x === "string" && x.trim().length > 0);
}

function fmtVerifiable(v: unknown): string {
  if (v === true) return "verifiable only";
  if (v === false) return "non-verifiable only (legacy)";
  if (v === null || v === undefined) return "all markets";
  return String(v);
}

function fmtOrderBy(v: unknown): string {
  if (v === "created") return "most recent";
  if (v === "closes_soon") return "closing soon";
  if (v === "liquidity") return "high liquidity";
  return typeof v === "string" ? v : "high liquidity";
}

/** Surface the launch config so Live → open shows what the agent was told to trade. */
function AgentConfigSummary({ run }: { run: Trajectory["run"] }) {
  const cfg = asRecord(run.config_json);
  const ms = asRecord(cfg?.market_selection) ?? {};
  const scaffold = asRecord(cfg?.scaffold) ?? {};
  const params = asRecord(scaffold.params) ?? {};
  const risk = asRecord(cfg?.risk) ?? {};
  const model = asRecord(cfg?.model) ?? {};

  const categories = strList(ms.categories);
  // Legacy single category
  if (!categories.length && typeof ms.category === "string" && ms.category) {
    categories.push(ms.category);
  }
  const keywords = strList(ms.keywords);
  const archetype =
    (typeof scaffold.archetype === "string" && scaffold.archetype) || run.archetype || "—";
  const edge = typeof params.edge_threshold === "number" ? params.edge_threshold : null;
  const maxTrade = typeof risk.max_trade_usdc === "number" ? risk.max_trade_usdc : null;
  const maxBuys =
    typeof risk.max_buys === "number"
      ? risk.max_buys
      : typeof risk.max_trades === "number"
        ? risk.max_trades
        : null;
  const maxSells = typeof risk.max_sells === "number" ? risk.max_sells : null;
  const maxOpenMarkets =
    typeof risk.max_open_markets === "number" ? risk.max_open_markets : -1;
  const limit = typeof ms.limit === "number" ? ms.limit : null;
  const webSearch = model.web_search !== false;
  const searchMaxResults =
    typeof model.web_search_max_results === "number" ? model.web_search_max_results : 5;
  const searchMaxTotal =
    typeof model.web_search_max_total_results === "number"
      ? model.web_search_max_total_results
      : 10;

  return (
    <>
      <h2>Configuration</h2>
      <div className="card">
        <dl className="kv">
          <dt>Archetype</dt>
          <dd>
            <span className="mono">{archetype}</span>
          </dd>
          <dt>Model</dt>
          <dd>
            <span className="mono">{run.model_identifier || "—"}</span>
            {webSearch
              ? ` · web search on (OpenRouter; ${searchMaxResults}/${searchMaxTotal} results)`
              : " · web search off"}
          </dd>
          <dt>Categories</dt>
          <dd>
            {categories.length
              ? categories
                  .map((c) => {
                    const labels: Record<string, string> = {
                      crypto: "Crypto/Web3",
                      culture: "Culture",
                      economics: "Economics",
                      finance: "Finance",
                      miscellaneous: "Miscellaneous",
                      politics: "Politics",
                      sports: "Sports",
                      tech: "Tech",
                    };
                    return labels[c] ?? c;
                  })
                  .join(", ")
              : "all categories"}
          </dd>
          <dt>Keywords</dt>
          <dd>
            {keywords.length ? (
              keywords.join(", ")
            ) : (
              <span className="muted">none (no keyword filter)</span>
            )}
          </dd>
          <dt>Prioritize by</dt>
          <dd>{fmtOrderBy(ms.order_by)}</dd>
          <dt>Settlement</dt>
          <dd>{fmtVerifiable(ms.verifiable)}</dd>
          <dt>Markets shown / decision</dt>
          <dd>{limit ?? "—"}</dd>
          <dt>Edge threshold</dt>
          <dd>{edge ?? "—"}</dd>
          <dt>Max trade</dt>
          <dd>{maxTrade != null ? `$${maxTrade}` : "—"}</dd>
          <dt>Max filled buys / evaluation</dt>
          <dd>{maxBuys == null ? "—" : maxBuys < 0 ? "unlimited" : maxBuys}</dd>
          <dt>Max filled sells / evaluation</dt>
          <dd>{maxSells == null ? "—" : maxSells < 0 ? "unlimited" : maxSells}</dd>
          <dt>Max open markets</dt>
          <dd>{maxOpenMarkets < 0 ? "unlimited" : maxOpenMarkets}</dd>
          <dt>Network / mode</dt>
          <dd>
            {typeof cfg?.network === "string" ? cfg.network : "—"} · {run.mode}
          </dd>
        </dl>
      </div>
    </>
  );
}

/** Why a trade still reads "pending", and a way to ask the chain right now.
 *
 * Settlement is a poll — a market resolves long after the run ends — so this says when
 * the next automatic check is due and lets you jump the queue. Reads only; no funds move.
 */
function SettlementBar({
  runId,
  agentName,
  onSettled,
}: {
  runId: string;
  agentName: string;
  onSettled: () => void;
}) {
  const status = useAsync<SettlementStatus>(
    () => api.settlementStatus(runId),
    [runId],
    undefined,
    `settlement:${runId}`,
  );
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);

  const pending = status.data?.unsettled_trades ?? 0;
  if (!status.data || pending === 0) return null;

  async function settleNow() {
    setBusy(true);
    setErr(null);
    setMsg(null);
    try {
      const r = await api.settleTrades(agentName);
      setMsg(
        r.total_settled > 0
          ? r.message
          : r.message || "Checked the chain; no newly resolved trades.",
      );
      status.reload();
      onSettled();
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="toolbar" style={{ marginBottom: 8 }}>
      <span className="muted" style={{ fontSize: 13 }}>
        {pending} trade(s) awaiting an on-chain outcome across {status.data.unsettled_markets}{" "}
        market(s).{" "}
        {status.data.polling
          ? status.data.next_check_at
            ? `Next automatic check ${ts(status.data.next_check_at)}.`
            : "Due on the next automatic check."
          : "Automatic checks are off in this dashboard."}
      </span>
      <span className="spacer" />
      <button
        className="btn"
        disabled={busy}
        title="Ask the chain now whether these markets have resolved. Reads only — no funds move."
        onClick={() => void settleNow()}
      >
        {busy ? "Checking…" : "Check settlement now"}
      </button>
      {msg ? <div className="okbox">{msg}</div> : null}
      {err ? <ErrorBox message={err} /> : null}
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
          <th>Result</th>
          <th className="num">Realized</th>
        </tr>
      </thead>
      <tbody>
        {trades.map((t, i) => {
          let realized: number | null = null;
          if (t.market_settled) {
            const fill = t.fill_usdc ?? 0;
            const payout = t.payout_usdc ?? 0;
            // Buys: payout − cost. Sells: proceeds (fill) − cost basis (payout).
            realized = t.side === "sell" ? fill - payout : payout - fill;
          }
          return (
            <tr key={t.trade_id ?? i}>
              <td title={t.market_address}>{t.market_question || shortAddr(t.market_address)}</td>
              <td>{t.outcome_label ? `${t.outcome_idx} · ${t.outcome_label}` : t.outcome_idx}</td>
              <td className="num">{num(t.shares, 4)}</td>
              <td className="num">{usd(t.fill_usdc)}</td>
              <td>
                {t.side === "sell" ? "sell" : "buy"} · {t.status}
              </td>
              <td>
                {t.market_settled && t.winning_outcome_idx != null ? (
                  t.won ? (
                    <span className="pos">won</span>
                  ) : (
                    <span className="neg">lost</span>
                  )
                ) : t.side === "sell" && t.market_settled ? (
                  <span
                    className="muted"
                    title="Sold before the market resolved. Realized = sale proceeds − cost of the shares sold; the market itself may still be open."
                  >
                    sold early
                  </span>
                ) : t.market_settled ? (
                  <span
                    className="muted"
                    title="Every share from this buy was sold before the market resolved; its P&L is on the sell row."
                  >
                    exited
                  </span>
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
  const usage = step.llm_usage_json ?? {};
  const reasoning = typeof params.reasoning === "string" ? params.reasoning : "";
  const estimates = params.estimates;
  const resultStatus = typeof result.status === "string" ? result.status : "";
  const resultReason =
    typeof result.reason === "string"
      ? result.reason
      : typeof result.error === "string"
        ? result.error
        : "";
  const citations = Array.isArray(usage.web_citations)
    ? (usage.web_citations as { url?: string; title?: string }[])
    : [];
  const searchUnsupported = usage.web_search_unsupported === true;

  return (
    <div className="step">
      <div className="step-head" onClick={() => setOpen((o) => !o)}>
        <span className="step-idx">#{step.step_idx}</span>
        <span>{step.action_type}</span>
        {resultStatus ? <span className="muted">→ {resultStatus}</span> : null}
        {citations.length > 0 ? (
          <span className="muted">· {citations.length} web cite{citations.length === 1 ? "" : "s"}</span>
        ) : null}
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
            {searchUnsupported ? (
              <>
                <dt>web search</dt>
                <dd>model/endpoint does not support tools — retried without search</dd>
              </>
            ) : null}
            {citations.length > 0 ? (
              <>
                <dt>web sources</dt>
                <dd>
                  <ul style={{ margin: 0, paddingLeft: "1.2em" }}>
                    {citations.map((c, i) => (
                      <li key={c.url ?? i}>
                        {c.url ? (
                          <a href={c.url} target="_blank" rel="noreferrer">
                            {c.title || c.url}
                          </a>
                        ) : (
                          c.title || "—"
                        )}
                      </li>
                    ))}
                  </ul>
                </dd>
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
