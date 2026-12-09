import { Fragment, useEffect, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { api, errCode, errStr, runningJobFor } from "../api";
import { ActionLine } from "../components/ActivityFeed";
import { CalibrationChart } from "../components/CalibrationChart";
import { EquityChart } from "../components/EquityChart";
import { Markdown } from "../components/Markdown";
import { ErrorBox, Loading, StatCard, modeBadge, statusBadge } from "../components/common";
import { DuplicateLaunchModal, MainnetConfirmModal, launchFlash } from "../components/LaunchModals";
import { DELPHI_CATEGORIES, STEPS, runIsContinuous } from "./configure/form";
import {
  clock,
  delphiMarketUrl,
  endsAt,
  estimateRows,
  explorerAddressUrl,
  num,
  pct,
  pnlClass,
  isUserStop,
  shortAddr,
  stopReason,
  ts,
  usd,
  usdCost,
} from "../fmt";
import { useAsync } from "../hooks";
import type {
  ActivityEvent,
  AgentJournal,
  ConfigHistory,
  ConfigSummary,
  RunMetrics,
  LearningSummary,
  SettlementStatus,
  ShadowSummary,
  TrajStep,
  TrajTrade,
  Trajectory,
} from "../types";

/** The run page; History also embeds it inline by passing `runId`. */
export function RunDetail({ runId: embeddedId }: { runId?: string } = {}) {
  const { runId } = useParams();
  const id = embeddedId ?? runId ?? "";
  // Poll while running so the model-spend counter moves as the run goes. Held in state
  // because the run fetch itself polls on it; it flips off when the run ends.
  const [live, setLive] = useState(false);
  const poll = live ? 5000 : undefined;
  const traj = useAsync<Trajectory>(() => api.run(id), [id], poll, `run:${id}`);
  const status = traj.data?.run.status;
  useEffect(() => setLive(status === "running"), [status]);
  const metrics = useAsync<RunMetrics>(() => api.runMetrics(id), [id], poll, `run-metrics:${id}`);
  const jobs = useAsync(() => api.jobs(), [], 3000, "jobs");
  // Fleet numbers are this config across every wake. This page is one run.
  const configs = useAsync(() => api.configs(), [id], undefined, "configs");
  const configHash = traj.data?.run.config_hash ?? "";
  const history = useAsync<ConfigHistory | null>(
    () => (configHash ? api.configHistory(configHash) : Promise.resolve(null)),
    [configHash],
    poll,
    configHash ? `config-history:${configHash}` : undefined,
  );
  const [stopping, setStopping] = useState(false);
  const [stopErr, setStopErr] = useState<string | null>(null);
  const [settling, setSettling] = useState(false);
  const [settleMsg, setSettleMsg] = useState<string | null>(null);
  const [settleErr, setSettleErr] = useState<string | null>(null);
  const navigate = useNavigate();
  const networks = useAsync(() => api.sidecarNetworks(), [], undefined, "sidecar:networks");
  const [rerunAsk, setRerunAsk] = useState<"duplicate" | "mainnet" | null>(null);
  const [rerunning, setRerunning] = useState(false);
  const [rerunErr, setRerunErr] = useState<string | null>(null);
  const [rerunErrCode, setRerunErrCode] = useState<string | null>(null);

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
  // A per-agent stop leaves a fleet job running, so its status alone never says "stopping".
  const agentStopping =
    job?.status === "stopping" ||
    (run.status === "running" && Boolean(job?.stopped_agents?.includes(run.agent_name)));
  const userStop = isUserStop(run.error);
  const stopNote = [run.stop_reason, userStop ? run.error : null]
    .filter((t): t is string => Boolean(t))
    .map((t) => stopReason(t) ?? t)
    .join(" · ");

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

  // Re-run sends this run's exact saved config, so the agent name (and with it history, P&L
  // and the journal) carries over.
  const cfg = run.config_json;
  const continuous = runIsContinuous(run);
  const risk = (cfg?.risk ?? {}) as Record<string, number | undefined>;

  async function onRerunClick() {
    setRerunErr(null);
    setRerunning(true);
    const jobs = await api.jobs().catch(() => []);
    setRerunning(false);
    if (runningJobFor(jobs, run.agent_name)) setRerunAsk("duplicate");
    else rerunOrConfirm();
  }

  function rerunOrConfirm() {
    if (cfg?.network === "mainnet" && cfg?.mode === "live") setRerunAsk("mainnet");
    else void rerun();
  }

  async function rerun() {
    setRerunAsk(null);
    setRerunning(true);
    try {
      const r = await api.launchRun(cfg, continuous);
      navigate("/live", { state: { flash: launchFlash(run.agent_name, continuous, r.job_id) } });
    } catch (e) {
      setRerunErr(errStr(e));
      setRerunErrCode(errCode(e));
    } finally {
      setRerunning(false);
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
            {job?.ends_at ? <> · {endsAt(job.ends_at)}</> : null}
          </p>
        </div>
        <div style={{ display: "flex", gap: 8, flexShrink: 0 }}>
          {cfg ? (
            <>
              <button
                className="btn"
                disabled={rerunning}
                title={`Launch this exact config again, under the same agent name, as a ${continuous ? "continuous agent" : "single run"}.`}
                onClick={() => void onRerunClick()}
              >
                {rerunning ? "Launching…" : "Re-run"}
              </button>
              <button
                className="btn"
                title="Open Configure & Launch with this config, on the Review step"
                onClick={() =>
                  navigate(`/configure?run=${encodeURIComponent(run.run_id)}&step=${STEPS.length}`)
                }
              >
                Edit &amp; re-run
              </button>
            </>
          ) : null}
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
              disabled={stopping || agentStopping}
              title={
                job
                  ? "Stop this agent after the current step finishes"
                  : "Clear this stale row (no worker in this dashboard process)"
              }
              onClick={() => void stopAgent()}
            >
              {stopping || agentStopping ? "Stopping…" : "Stop agent"}
            </button>
          ) : null}
        </div>
      </div>
      {stopErr ? <ErrorBox message={stopErr} /> : null}
      {settleErr ? <ErrorBox message={settleErr} /> : null}
      {rerunErr ? <ErrorBox message={rerunErr} code={rerunErrCode} /> : null}
      {rerunAsk === "duplicate" ? (
        <DuplicateLaunchModal
          name={run.agent_name}
          busy={rerunning}
          hint="Use Edit & re-run to change the name first."
          onCancel={() => setRerunAsk(null)}
          onConfirm={rerunOrConfirm}
        />
      ) : null}
      {rerunAsk === "mainnet" ? (
        <MainnetConfirmModal
          maxTradeUsdc={risk.max_trade_usdc ?? 0}
          maxBuys={risk.max_buys ?? -1}
          maxSells={risk.max_sells ?? -1}
          mainnetAllowed={networks.data?.mainnet_allowed ?? false}
          busy={rerunning}
          onCancel={() => setRerunAsk(null)}
          onConfirm={() => void rerun()}
        />
      ) : null}
      {settleMsg ? <p className="muted" style={{ marginTop: 0 }}>{settleMsg}</p> : null}
      {run.error && !userStop ? <ErrorBox message={run.error} /> : null}
      {stopNote ? <p className="muted" style={{ marginTop: 0 }}>{stopNote}</p> : null}

      <AgentConfigSummary run={run} />

      {manyWakes && record ? (
        <ConfigRecord
          record={record}
          settledPnl={recordMetrics?.realized_pnl_usdc ?? record.last_pnl_usdc}
        />
      ) : null}

      <JournalSection agentName={run.agent_name} />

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
            label="Model spend"
            value={shown.model_spend_usd == null ? "not reported" : usdCost(shown.model_spend_usd)}
            small={shown.model_spend_usd == null}
            hint={
              shown.model_spend_usd == null
                ? "no cost reported for this run"
                : shown.model_calls_unreported
                  ? `${shown.model_calls_unreported} call(s) with no reported cost not counted`
                  : shown.trades > 0
                    ? `${usdCost(shown.model_spend_usd / shown.trades)} per filled trade`
                    : "no filled trade yet · as reported by OpenRouter"
            }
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
      {shown?.model_spend_usd != null ? (
        <p className="muted">
          Net after model costs:{" "}
          <span className={pnlClass(shown.realized_pnl_usdc - shown.model_spend_usd)}>
            {usd(shown.realized_pnl_usdc - shown.model_spend_usd)}
          </span>{" "}
          (realized P&amp;L minus model spend)
        </p>
      ) : null}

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
            Decision log ({history.data.decisions.length} of {history.data.step_count})
          </h2>
          <p className="subtitle">
            Every decision with the rationale the agent wrote at the time, newest first, across
            every wake. Once a bet resolves, that rationale and its outcome feed the journal above.
          </p>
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
      <p className="subtitle">
        {recordMetrics
          ? "Only the run you opened. A continuous agent starts a new run every wake, so this one can be a couple of steps while the record above holds the rest. "
          : null}
        Each step shows the reasoning the agent wrote when it decided. Click a step for its
        evidence, sources and raw model output.
      </p>
      {traj.data.steps.map((s) => (
        <StepRow
          key={s.step_id ?? s.step_idx}
          step={s}
          network={typeof cfg?.network === "string" ? cfg.network : null}
        />
      ))}
    </div>
  );
}

function JournalSection({ agentName }: { agentName: string }) {
  const j = useAsync<AgentJournal>(
    () => api.agentJournal(agentName),
    [agentName],
    30000,
    `journal:${agentName}`,
  );
  const [expanded, setExpanded] = useState(false);
  const d = j.data;
  const text = d?.text.trim() ?? "";
  const { hash } = useLocation();
  const loaded = Boolean(d);
  useEffect(() => {
    if (loaded && hash === "#journal") {
      document.getElementById("journal")?.scrollIntoView({ block: "start" });
    }
  }, [loaded, hash]);

  let status: string;
  if (!d) status = "";
  else if (!d.memory_enabled)
    status = "Memory is off for this config, so the agent doesn't learn from past bets.";
  else if (d.waiting_trades)
    status = `${d.waiting_trades} resolved trade(s) waiting. The next wake reviews up to ${d.batch_size} resolved markets.`;
  else if (d.reflected_trades) status = "Caught up with every resolved trade.";
  else status = "Nothing has resolved for this agent yet.";

  return (
    <>
      <h2 id="journal">Journal</h2>
      <p className="subtitle">
        Lessons the agent curates from its resolved bets: what it bet, why, and whether it won.
        Every wake reads this before it decides.
      </p>
      {j.error ? <ErrorBox message={j.error} /> : null}
      {!d ? (
        j.error ? null : <Loading what="journal" />
      ) : (
        <div className="card journal-card">
          <div className="journal-meta">
            {d.memory_enabled ? (
              <span className="badge badge-ok">memory on</span>
            ) : (
              <span className="badge badge-muted">memory off</span>
            )}
            <span className="muted">
              {[
                d.reflected_trades ? `${d.reflected_trades} trade(s) learned from` : null,
                d.updated_at ? `updated ${ts(d.updated_at)}` : null,
                text ? `${text.length}/${d.max_chars} chars` : null,
              ]
                .filter(Boolean)
                .join(" · ")}
            </span>
          </div>
          <div className="muted" style={{ margin: "6px 0 10px" }}>
            {status}
          </div>
          {text ? (
            <>
              <div className={`journal-text${text.length > 1200 && !expanded ? " collapsed" : ""}`}>
                <Markdown text={text} className="md journal-md" highlightOutcomes />
              </div>
              {text.length > 1200 ? (
                <button className="journal-toggle" onClick={() => setExpanded((v) => !v)}>
                  {expanded ? "▴ Collapse" : "▾ Show full journal"}
                </button>
              ) : null}
            </>
          ) : (
            <div className="muted">No journal written yet.</div>
          )}
        </div>
      )}
      <LearningSection agentName={agentName} />
      <ShadowSection agentName={agentName} />
    </>
  );
}

const CATEGORY_LABEL: Record<string, string> = {
  wrong_source: "wrong source",
  stale_data: "stale data",
  misread_rules: "misread rules",
  miscalibrated: "miscalibrated",
  sizing: "sizing",
  timing: "timing",
  sound_unlucky: "sound, unlucky",
  sound_correct: "sound, correct",
  lucky_win: "lucky win",
};
const GOOD_PROCESS = new Set(["sound_unlucky", "sound_correct"]);

function LearningSection({ agentName }: { agentName: string }) {
  const s = useAsync<LearningSummary>(
    () => api.agentLearning(agentName),
    [agentName],
    30000,
    `learning:${agentName}`,
  );
  const d = s.data;
  if (s.error) return <ErrorBox message={s.error} />;
  if (!d || (d.decisions === 0 && d.resolved === 0 && d.diagnosed === 0)) return null;
  const weeks = (d.weeks ?? []).slice(-8);
  const recent = d.recent ?? [];

  return (
    <>
      <h3 id="learning">How it decides</h3>
      <p className="subtitle">
        Process, not just results: does the agent read the source each market settles on, are
        its probabilities calibrated, and does it repeat mistakes reflection already diagnosed?
      </p>
      <div className="grid-stats">
        <StatCard
          label="Official source used"
          value={d.official_rate != null ? pct(d.official_rate) : "—"}
          hint={
            d.with_sources
              ? `${d.official_used} of ${d.with_sources} sourced decisions`
              : d.decisions
                ? `${d.decisions} decision(s), none recorded sources`
                : "no decisions on markets with data sources yet"
          }
        />
        <StatCard
          label="Brier (resolved)"
          value={d.brier != null ? num(d.brier, 3) : "—"}
          hint={d.resolved ? `${d.resolved} resolved · 0.25 = coin flip` : "nothing resolved yet"}
        />
        <StatCard
          label="Repeat mistakes"
          value={d.repeat_rate != null ? pct(d.repeat_rate) : "—"}
          hint={
            d.mistakes
              ? `${d.repeat_mistakes} of ${d.mistakes} diagnosed mistakes were already known`
              : "no diagnosed mistakes yet"
          }
        />
        <StatCard
          label="Cases diagnosed"
          value={String(d.diagnosed)}
          hint={
            Object.entries(d.categories ?? {})
              .sort((a, b) => b[1] - a[1])
              .slice(0, 3)
              .map(([k, v]) => `${CATEGORY_LABEL[k] ?? k} ${v}`)
              .join(" · ") || "resolved markets are reviewed on wakes with memory on"
          }
        />
      </div>
      {weeks.length > 1 ? (
        <div className="card" style={{ marginTop: 12 }}>
          <table>
            <thead>
              <tr>
                <th>Week of</th>
                <th className="num">Official source</th>
                <th className="num">Brier</th>
                <th className="num">Resolved</th>
                <th>Diagnoses</th>
              </tr>
            </thead>
            <tbody>
              {weeks.map((w) => (
                <tr key={w.week}>
                  <td>{w.week}</td>
                  <td className="num">
                    {w.with_sources ? `${w.official_used}/${w.with_sources}` : "—"}
                  </td>
                  <td className="num">{w.brier != null ? num(w.brier, 3) : "—"}</td>
                  <td className="num">{w.resolved || "—"}</td>
                  <td className="muted">
                    {Object.entries(w.categories ?? {})
                      .map(([k, v]) => `${CATEGORY_LABEL[k] ?? k} ${v}`)
                      .join(" · ") || "—"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      {recent.length ? (
        <div className="card" style={{ marginTop: 12 }}>
          <div className="muted" style={{ marginBottom: 6 }}>
            Recent case reviews
          </div>
          <ul className="diagnoses">
            {recent.map((r, i) => (
              <li key={i}>
                <span className={`badge ${GOOD_PROCESS.has(r.category) ? "badge-ok" : "badge-fail"}`}>
                  {CATEGORY_LABEL[r.category] ?? r.category}
                </span>{" "}
                <b>{r.question ?? "market"}</b>
                {r.pnl_usdc != null ? (
                  <span className={pnlClass(r.pnl_usdc)}> {usd(r.pnl_usdc)}</span>
                ) : null}
                <div className="muted">{r.note}</div>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </>
  );
}

const SHADOW_KIND: Record<string, string> = {
  different_trade: "different trade",
  memory_only_traded: "only with journal",
  shadow_only_traded: "only without journal",
};

function ShadowSection({ agentName }: { agentName: string }) {
  const s = useAsync<ShadowSummary>(
    () => api.agentShadow(agentName),
    [agentName],
    30000,
    `shadow:${agentName}`,
  );
  const d = s.data;
  if (s.error) return <ErrorBox message={s.error} />;
  if (!d || d.compared + d.errors === 0) return null;
  const pnlOrPending = (v: number | null | undefined) =>
    v == null ? <span className="muted">—</span> : <span className={pnlClass(v)}>{usd(v)}</span>;

  return (
    <>
      <h3 id="shadow">
        With vs without the journal{" "}
        <span className="badge badge-muted">experimental</span>
      </h3>
      <p className="subtitle">
        Each decision was also asked without the journal, on the identical market snapshot. Only
        the with-journal answer traded. Scores price both answers at the quote they saw, once
        the market resolves. Model output is random, so a single disagreement proves nothing;
        look at the totals as they grow.
      </p>
      <div className="grid-stats">
        <StatCard
          label="Compared"
          value={String(d.compared)}
          hint={d.errors ? `${d.errors} shadow call(s) failed` : undefined}
        />
        <StatCard
          label="Agreed"
          value={d.compared ? pct(d.same / d.compared) : "—"}
          hint={`${d.same} same · ${d.compared - d.same} differ`}
        />
        <StatCard
          label="Journal effect (net of noise)"
          value={d.net_effect_rate != null ? pct(d.net_effect_rate) : "—"}
          hint={
            d.noise_compared
              ? `${pct(d.disagree_rate)} differ with vs without; ${pct(d.noise_disagree_rate)} differ by chance (${d.noise_compared} noise checks)`
              : "needs noise checks: two no-journal answers on the same step"
          }
        />
        {(["with", "without"] as const).map((side) => {
          const pnl = side === "with" ? d.with_pnl_usdc : d.without_pnl_usdc;
          return (
            <StatCard
              key={`pnl-${side}`}
              label={`P&L ${side} journal`}
              value={d.scored ? usd(pnl) : "—"}
              tone={d.scored ? (pnl > 0 ? "pos" : pnl < 0 ? "neg" : "") : ""}
              hint={d.scored ? `hypothetical · ${d.scored} resolved` : "waiting for markets to resolve"}
            />
          );
        })}
        {(["with", "without"] as const).map((side) => {
          const b = side === "with" ? d.with_brier : d.without_brier;
          return (
            <StatCard
              key={`brier-${side}`}
              label={`Brier ${side} journal`}
              value={d.paired_brier_n ? num(b, 3) : "—"}
              hint={d.paired_brier_n ? `lower is better · ${d.paired_brier_n} paired` : "no paired estimates yet"}
            />
          );
        })}
        <StatCard label="Comparison tokens" value={d.shadow_tokens.toLocaleString()} hint="extra cost" />
      </div>
      {d.disagreements.length ? (
        <div className="card" style={{ marginTop: 12 }}>
          <table>
            <thead>
              <tr>
                <th>When</th>
                <th>Kind</th>
                <th>With journal (traded)</th>
                <th>Without journal (shadow)</th>
                <th className="num">With</th>
                <th className="num">Without</th>
              </tr>
            </thead>
            <tbody>
              {d.disagreements.map((r) => (
                <tr key={r.step_id}>
                  <td className="muted">{r.timestamp ? ts(r.timestamp) : "—"}</td>
                  <td>{SHADOW_KIND[r.kind] ?? r.kind}</td>
                  <td>{r.with_journal}</td>
                  <td>{r.without_journal}</td>
                  <td className="num">{pnlOrPending(r.with_pnl_usdc)}</td>
                  <td className="num">{pnlOrPending(r.without_pnl_usdc)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="muted">No disagreements yet.</div>
      )}
    </>
  );
}

/** The agent's rationale for one decision: three lines, click for the rest. */
function Why({ text, className = "" }: { text: string; className?: string }) {
  const [open, setOpen] = useState(false);
  return (
    <div
      className={`why ${className}${open ? "" : " clamped"}`}
      title={open ? undefined : "Click to read the full reasoning"}
      onClick={() => setOpen((o) => !o)}
    >
      {text}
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
      {ev.reasoning ? <Why text={ev.reasoning} className="ev-why" /> : null}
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

function fmtOrderBy(v: unknown): string {
  if (v === "mixed") return "mix of liquidity and closing soon";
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
                  .map((c) => DELPHI_CATEGORIES.find((d) => d.slug === c)?.label ?? c)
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
          <dt>Max time to close</dt>
          <dd>
            {typeof ms.max_hours_to_close === "number"
              ? `${ms.max_hours_to_close} hours`
              : "none"}
          </dd>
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
          <th>Time</th>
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
            <Fragment key={t.trade_id ?? i}>
            <tr className={t.reasoning ? "has-why" : undefined}>
              <td className="muted">{ts(t.created_at)}</td>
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
            {t.reasoning ? (
              <tr className="trade-why">
                <td colSpan={8}>
                  <Why text={t.reasoning} />
                </td>
              </tr>
            ) : null}
            </Fragment>
          );
        })}
      </tbody>
    </table>
  );
}

interface EvidenceItem {
  claim: string;
  value?: string | null;
  source_url?: string | null;
  as_of?: string | null;
}

function hostOf(url: string | null | undefined): string {
  if (!url) return "";
  try {
    return new URL(url).hostname.replace(/^www\./, "");
  } catch {
    return "";
  }
}

interface MarketView {
  id?: string;
  question?: string;
  market_url?: string | null;
  outcomes?: string[];
  implied_probabilities?: number[];
  data_sources?: string[];
}

/** The decided market as the agent saw it, from the step's own snapshot. */
function stepMarket(step: TrajStep, market: unknown): MarketView | undefined {
  const markets = (step.observation_json?.markets ?? []) as MarketView[];
  return markets.find((x) => String(x.id ?? "").toLowerCase() === String(market ?? "").toLowerCase());
}

/** Hosts of the decided market's settlement data sources. */
function marketSourceHosts(view: MarketView | undefined): Set<string> {
  return new Set((view?.data_sources ?? []).map(hostOf).filter(Boolean));
}

/** A probability gap in percentage points: 0.08 -> "+8 pts". */
function signedPoints(gap: number): string {
  const pts = Math.round(gap * 100);
  return `${pts > 0 ? "+" : ""}${pts} pts`;
}

function EvidenceList({ items, officialHosts }: { items: EvidenceItem[]; officialHosts: Set<string> }) {
  return (
    <ul style={{ margin: 0, paddingLeft: "1.2em" }}>
      {items.map((e, i) => {
        const host = hostOf(e.source_url);
        return (
          <li key={i}>
            {e.claim}
            {e.value ? <b> — {e.value}</b> : null}
            {e.source_url ? (
              <>
                {" · "}
                <a href={e.source_url} target="_blank" rel="noreferrer">
                  {host || e.source_url}
                </a>
              </>
            ) : null}
            {e.as_of ? <span className="muted"> · as of {e.as_of}</span> : null}
            {host && officialHosts.has(host) ? (
              <span className="badge badge-ok" style={{ marginLeft: 6 }}>
                official source
              </span>
            ) : null}
          </li>
        );
      })}
    </ul>
  );
}

function StepRow({ step, network }: { step: TrajStep; network?: string | null }) {
  const [open, setOpen] = useState(false);
  const params: Record<string, unknown> = step.action_params_json ?? {};
  const result: Record<string, unknown> = step.action_result_json ?? {};
  const usage = step.llm_usage_json ?? {};
  // BYOK keys report OpenRouter's fee in `cost` and the provider's charge separately.
  // Keep in step with usage_cost() in harness/metrics.py.
  const details = usage.cost_details as { upstream_inference_cost?: unknown } | undefined;
  const upstream = details?.upstream_inference_cost;
  const cost = typeof usage.cost === "number" ? usage.cost : undefined;
  const stepCost =
    typeof upstream === "number" && (usage.is_byok === true || !cost) ? (cost ?? 0) + upstream : cost;
  const reasoning = typeof params.reasoning === "string" ? params.reasoning : "";
  const resultStatus = typeof result.status === "string" ? result.status : "";
  const resultReason =
    typeof result.reason === "string"
      ? result.reason
      : typeof result.error === "string"
        ? result.error
        : "";
  const citations = Array.isArray(usage.web_citations)
    ? (usage.web_citations as { url?: string; title?: string; snippet?: string }[])
    : [];
  const searchUnsupported = usage.web_search_unsupported === true;
  const evidence = Array.isArray(params.evidence) ? (params.evidence as EvidenceItem[]) : [];
  const dataUsed = Array.isArray(params.data_used) ? (params.data_used as EvidenceItem[]) : [];
  const view = stepMarket(step, params.market_address);
  const officialHosts = marketSourceHosts(view);
  const estimates = estimateRows(params.estimates, view?.outcomes, view?.implied_probabilities);
  const address = params.market_address ? String(params.market_address) : "";
  const marketUrl = delphiMarketUrl(network, address, view?.market_url);
  const explorerUrl = explorerAddressUrl(network, address);
  const outcomeIdx = typeof params.outcome_idx === "number" ? params.outcome_idx : null;
  const outcomeName = outcomeIdx === null ? undefined : view?.outcomes?.[outcomeIdx];
  const checked = params.official_source_checked;
  const searches = Number(
    (usage.server_tool_use_details as Record<string, unknown> | undefined)?.web_search_requests ?? 0,
  );

  return (
    <div className="step">
      <div className="step-head" onClick={() => setOpen((o) => !o)}>
        <span className="step-idx">#{step.step_idx}</span>
        <span>{step.action_type}</span>
        {resultStatus ? <span className="muted">→ {resultStatus}</span> : null}
        {searches > 0 ? (
          <span className="muted">· {searches} web search{searches === 1 ? "" : "es"}</span>
        ) : null}
        {citations.length > 0 ? (
          <span className="muted">· {citations.length} web cite{citations.length === 1 ? "" : "s"}</span>
        ) : null}
        {evidence.length > 0 ? (
          <span className="muted">· {evidence.length} evidence</span>
        ) : null}
        <span className="spacer" />
        <span className="muted" title="Model cost of this step's decision call, as reported by the provider">
          {typeof stepCost === "number" ? usdCost(stepCost) : "cost not reported"}
        </span>
        {step.latency_ms != null ? <span className="muted">{step.latency_ms} ms</span> : null}
        <span className="muted">{open ? "▾" : "▸"}</span>
      </div>
      {reasoning ? <Why text={reasoning} className="step-why" /> : null}
      {open ? (
        <div className="step-body">
          <dl className="kv">
            {address ? (
              <>
                <dt>market</dt>
                <dd>
                  {view?.question ? (
                    <div>
                      {marketUrl ? (
                        <a href={marketUrl} target="_blank" rel="noreferrer" title="Open this market on Delphi">
                          {view.question}
                        </a>
                      ) : (
                        view.question
                      )}
                    </div>
                  ) : marketUrl ? (
                    <div>
                      <a href={marketUrl} target="_blank" rel="noreferrer">
                        open on Delphi
                      </a>
                    </div>
                  ) : null}
                  {explorerUrl ? (
                    <a
                      className="mono muted"
                      href={explorerUrl}
                      target="_blank"
                      rel="noreferrer"
                      title="Open the market contract on the block explorer"
                    >
                      {address}
                    </a>
                  ) : (
                    <span className="mono muted">{address}</span>
                  )}
                </dd>
              </>
            ) : null}
            {params.outcome_idx != null ? (
              <>
                <dt>outcome</dt>
                <dd>
                  {outcomeName ? (
                    <>
                      {outcomeName} <span className="muted">(outcome {String(params.outcome_idx)})</span>
                    </>
                  ) : (
                    String(params.outcome_idx)
                  )}
                </dd>
              </>
            ) : null}
            {estimates.length > 0 ? (
              <>
                <dt title="The probability the agent gave each outcome when it decided. Its edge is the gap to the market price.">
                  agent's odds
                </dt>
                <dd>
                  <table className="estimates">
                    <thead>
                      <tr>
                        <th>outcome</th>
                        <th className="num">agent</th>
                        <th className="num">market</th>
                        <th className="num">gap</th>
                      </tr>
                    </thead>
                    <tbody>
                      {estimates.map((e) => (
                        <tr key={e.label} className={e.label === outcomeName ? "picked" : undefined}>
                          <td>{e.label}</td>
                          <td className="num">{pct(e.estimate)}</td>
                          <td className="num">{pct(e.market)}</td>
                          <td className={`num ${e.market === null ? "" : pnlClass(e.estimate - e.market)}`}>
                            {e.market === null ? "—" : signedPoints(e.estimate - e.market)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </dd>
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
            {dataUsed.length > 0 ? (
              <>
                <dt title="Prices the harness fetched and put in the prompt for this market">data given</dt>
                <dd>
                  <EvidenceList items={dataUsed} officialHosts={officialHosts} />
                </dd>
              </>
            ) : null}
            {evidence.length > 0 ? (
              <>
                <dt>evidence</dt>
                <dd>
                  <EvidenceList items={evidence} officialHosts={officialHosts} />
                </dd>
              </>
            ) : null}
            {typeof checked === "boolean" ? (
              <>
                <dt>official source</dt>
                <dd>{checked ? "agent says it read a market data source" : "agent says it did not read a market data source"}</dd>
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
                      <li key={c.url ?? i} title={c.snippet}>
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
