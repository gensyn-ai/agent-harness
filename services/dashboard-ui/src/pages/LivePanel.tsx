import { useEffect, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { api } from "../api";
import { CredentialSetup } from "../CredentialSetup";
import { ActivityFeed } from "../components/ActivityFeed";
import {
  Badge,
  ErrorBox,
  Loading,
  StatCard,
  modeBadge,
  networkBadge,
  statusBadge,
} from "../components/common";
import { num, pnlClass, shortAddr, ts, usd } from "../fmt";
import { useAsync } from "../hooks";
import type { JobInfo, RunSummary, SidecarStatus, WalletPosition } from "../types";

function SidecarControl({ onChange }: { onChange: () => void }) {
  const status = useAsync<SidecarStatus>(() => api.sidecarStatus(), [], 4000, "sidecar:status");
  const nets = useAsync(() => api.sidecarNetworks(), [], 8000, "sidecar:networks");
  const [network, setNetwork] = useState<string>("testnet");
  const [allowTrades, setAllowTrades] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [showCreds, setShowCreds] = useState(false);

  // Default the selector to whatever chain the sidecar is already on; if it's down, fall
  // back to mainnet only when testnet has no creds (so the pre-selected option isn't a
  // disabled one the user can't start). Keyed on stable booleans so a poll refresh never
  // clobbers a manual choice.
  useEffect(() => {
    if (nets.data?.current_network) {
      setNetwork(nets.data.current_network);
    } else if (nets.data && !nets.data.testnet_configured && nets.data.mainnet_configured) {
      setNetwork("mainnet");
    }
  }, [nets.data?.current_network, nets.data?.testnet_configured, nets.data?.mainnet_configured]);

  async function act(fn: () => Promise<SidecarStatus>) {
    setBusy(true);
    setErr(null);
    setMsg(null);
    try {
      const r = await fn();
      setMsg(r.message ?? "done");
      status.reload();
      onChange();
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  const s = status.data;
  const healthy = !!s?.healthy;
  const mainnetConfigured = nets.data?.mainnet_configured ?? false;
  const mainnetAllowed = nets.data?.mainnet_allowed ?? false;
  // Default testnet enabled until we positively learn it's unconfigured — never lock the
  // safe path out on a transient load/error (the launch gate is the authoritative guard).
  const testnetConfigured = nets.data?.testnet_configured ?? true;
  const startingMainnetTrades = network === "mainnet" && allowTrades;
  return (
    <div className="card">
      <div className="toolbar" style={{ marginBottom: msg || err ? 10 : 0 }}>
        <div>
          <div className="stat-label">Sidecar (chain access)</div>
          <div style={{ marginTop: 6 }}>
            {healthy ? (
              <Badge kind="ok">healthy</Badge>
            ) : s?.running ? (
              <Badge kind="running">starting…</Badge>
            ) : (
              <Badge kind="fail">offline</Badge>
            )}
            {nets.data?.current_network ? <> {networkBadge(nets.data.current_network)}</> : null}
            {s?.pid ? <span className="muted"> · pid {s.pid}</span> : null}
            {s?.base_url ? <span className="muted"> · {s.base_url}</span> : null}
          </div>
        </div>
        <span className="spacer" />
        <button className="btn" onClick={() => setShowCreds(true)} title="Set or update wallet / API keys">
          Credentials
        </button>
        {!healthy ? (
          <>
            <div className="field" style={{ marginBottom: 0, minWidth: 150 }}>
              <label>Network</label>
              <select value={network} onChange={(e) => setNetwork(e.target.value)}>
                <option value="testnet" disabled={!testnetConfigured}>
                  testnet{testnetConfigured ? "" : " — no creds"}
                </option>
                <option value="mainnet" disabled={!mainnetConfigured}>
                  mainnet{mainnetConfigured ? "" : " — no creds"}
                </option>
              </select>
            </div>
            <label
              className="muted"
              style={{ display: "flex", alignItems: "center", gap: 6 }}
              title="Permit real /trade. Required for live trading; leave off for read-only balances."
            >
              <input
                type="checkbox"
                style={{ width: "auto", boxShadow: "none" }}
                checked={allowTrades}
                onChange={(e) => setAllowTrades(e.target.checked)}
              />
              allow trades
            </label>
            <button
              className={startingMainnetTrades ? "btn btn-danger" : "btn btn-primary"}
              disabled={busy}
              onClick={() => {
                if (
                  startingMainnetTrades &&
                  !window.confirm(
                    "Start the sidecar on MAINNET with trading enabled? This arms the chain-access " +
                      "process for REAL-money trades.",
                  )
                ) {
                  return;
                }
                act(() => api.sidecarStart(allowTrades, network));
              }}
            >
              {startingMainnetTrades ? "Start (MAINNET, real money)" : "Start sidecar"}
            </button>
          </>
        ) : (
          <button className="btn" disabled={busy} onClick={() => act(() => api.sidecarStop())}>
            Stop sidecar
          </button>
        )}
      </div>
      {startingMainnetTrades && !mainnetAllowed ? (
        <div className="errorbox">
          ⚠ Mainnet trades need <span className="mono">ALLOW_MAINNET=1</span> in the server env —
          the sidecar will reject /trade otherwise.
        </div>
      ) : null}
      {msg ? <div className="muted">{msg}</div> : null}
      {err ? <ErrorBox message={err} /> : null}
      {showCreds ? (
        <div className="modal-backdrop scroll" onClick={() => setShowCreds(false)}>
          <div onClick={(e) => e.stopPropagation()}>
            <CredentialSetup
              initialNetwork={nets.data?.current_network ?? network}
              onClose={() => setShowCreds(false)}
              onSaved={() => {
                // Pick up newly-configured networks in the selector + the mainnet-allowed hint.
                nets.reload();
                status.reload();
              }}
            />
          </div>
        </div>
      ) : null}
    </div>
  );
}

function JobRow({
  job,
  runById,
  onStop,
  onWake,
  stopping,
}: {
  job: JobInfo;
  runById: Map<string, RunSummary>;
  onStop: (id: string) => void;
  onWake: (id: string) => Promise<void>;
  stopping?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [waking, setWaking] = useState(false);
  const history = job.run_ids ?? [];
  const isWatch = job.kind === "watch";
  // A continuous agent makes one run per wake; >1 means there's a history to expand.
  const canExpand = isWatch && history.length > 1;
  // Alive job — one-shot or continuous — until finished_at is set.
  const isAlive = !job.finished_at;
  const canStop = isAlive && (job.status === "running" || job.status === "idle" || job.status === "stopping" || job.status === "queued");
  const canWake = isWatch && isAlive && job.status !== "stopping";

  return (
    <>
      <tr>
        <td className="muted">{ts(job.started_at)}</td>
        <td>{job.kind}</td>
        <td>{job.label}</td>
        <td>{job.mode ? modeBadge(job.mode) : "—"}</td>
        <td>
          {statusBadge(job.status)}
          {job.error ? <div className="neg">{job.error}</div> : null}
          {!job.error && job.last_wake_error ? (
            <div className="warn-text" title="The agent is still running; its last wake failed and it will retry.">
              ⚠ last wake: {job.last_wake_error}
            </div>
          ) : null}
        </td>
        <td>
          {job.run_id ? (
            <Link to={`/runs/${job.run_id}`}>{isWatch ? "latest →" : "open →"}</Link>
          ) : (
            "—"
          )}
          {canExpand ? (
            <button
              className="linkbtn"
              onClick={() => setOpen((o) => !o)}
              title="Show every decision this continuous agent made across wakes"
            >
              {history.length} decisions {open ? "▾" : "▸"}
            </button>
          ) : null}
        </td>
        <td>
          {canStop || canWake ? (
            <div className="row-actions">
              {canWake ? (
                <button
                  className="btn"
                  disabled={waking}
                  title="Evaluate now instead of waiting for the next price-move/timer wake"
                  onClick={async () => {
                    setWaking(true);
                    try {
                      await onWake(job.job_id);
                    } finally {
                      setWaking(false);
                    }
                  }}
                >
                  {waking ? "Waking…" : "Wake"}
                </button>
              ) : null}
              {canStop ? (
                <button
                  className="btn btn-danger"
                  disabled={stopping || job.status === "stopping"}
                  title="Stop this agent after the current step finishes"
                  onClick={() => onStop(job.job_id)}
                >
                  {job.status === "stopping" || stopping ? "Stopping…" : "Stop"}
                </button>
              ) : null}
            </div>
          ) : null}
        </td>
      </tr>
      {open ? (
        <tr>
          <td colSpan={7}>
            <ol className="wake-list">
              {history
                .map((rid, i) => ({ rid, wake: i + 1 }))
                .reverse()
                .map(({ rid, wake }) => {
                  const r = runById.get(rid);
                  return (
                    <li key={rid}>
                      <span className="muted">wake {wake}</span>
                      {r ? <span className="muted"> · {ts(r.started_at)}</span> : null}
                      {r ? <> · {statusBadge(r.status)}</> : null}
                      {r && r.final_pnl_usdc != null ? (
                        <span className={pnlClass(r.final_pnl_usdc)}> · {usd(r.final_pnl_usdc)}</span>
                      ) : null}{" "}
                      <Link to={`/runs/${rid}`}>open →</Link>
                    </li>
                  );
                })}
            </ol>
          </td>
        </tr>
      ) : null}
    </>
  );
}

function positionState(p: WalletPosition) {
  if (!p.market_available) return <Badge kind="muted">market unavailable</Badge>;
  if (p.redeemable) return <Badge kind="ok">redeemable</Badge>;
  if (p.liquidatable) return <Badge kind="idle">liquidatable</Badge>;
  if (p.won === false) return <Badge kind="muted">resolved · lost</Badge>;
  return <Badge kind="muted">{p.market_status ?? "—"}</Badge>;
}

function PositionRow({
  pos,
  network,
  allPositions,
  onDone,
}: {
  pos: WalletPosition;
  network?: string | null;
  allPositions: WalletPosition[];
  onDone: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const isMainnet = network === "mainnet";

  async function act(kind: "redeem" | "liquidate") {
    const label = kind === "redeem" ? "Redeem" : "Liquidate";
    const real = isMainnet ? " on MAINNET — this spends/moves REAL money" : "";
    if (!window.confirm(`${label} this position${real}? It submits an on-chain transaction.`)) {
      return;
    }
    setBusy(true);
    setErr(null);
    try {
      if (kind === "redeem") {
        await api.redeem(pos.market_address);
      } else {
        // Liquidate every outcome the wallet still holds in this market.
        const outcomes = Array.from(
          new Set(
            allPositions
              .filter((p) => p.market_address === pos.market_address)
              .map((p) => p.outcome_idx),
          ),
        );
        await api.liquidate(pos.market_address, outcomes);
      }
      onDone();
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  const label = pos.market_question ?? pos.market_address;
  const display = pos.market_question
    ? pos.market_question.length > 48
      ? pos.market_question.slice(0, 47) + "…"
      : pos.market_question
    : pos.market_address;
  return (
    <tr>
      <td className="mono" title={pos.market_url ?? label}>
        {pos.market_url ? (
          <a href={pos.market_url} target="_blank" rel="noreferrer">
            {display}
          </a>
        ) : (
          display
        )}
        {!pos.market_available ? (
          <div className="muted" style={{ fontFamily: "inherit", fontSize: 12, marginTop: 4 }}>
            Not found on the current factory; wallet shares may remain visible, but cannot be
            redeemed here.
          </div>
        ) : null}
      </td>
      <td>{pos.outcome_label ?? `#${pos.outcome_idx}`}</td>
      <td className="num">{num(pos.shares, 4)}</td>
      <td className="num">{usd(pos.value_usdc)}</td>
      <td>{positionState(pos)}</td>
      <td>
        {pos.redeemable ? (
          <button
            className={isMainnet ? "btn btn-danger" : "btn"}
            disabled={busy}
            onClick={() => act("redeem")}
          >
            {busy ? "…" : "Redeem"}
          </button>
        ) : pos.liquidatable ? (
          <button
            className={isMainnet ? "btn btn-danger" : "btn"}
            disabled={busy}
            onClick={() => act("liquidate")}
          >
            {busy ? "…" : "Liquidate"}
          </button>
        ) : null}
        {err ? <div className="neg" style={{ fontSize: 12, marginTop: 4 }}>{err}</div> : null}
      </td>
    </tr>
  );
}

export function LivePanel() {
  // A launch elsewhere (Configure & Launch, Library) routes here and passes what it started.
  const location = useLocation();
  const navigate = useNavigate();
  const [launchFlash, setLaunchFlash] = useState<string | null>(null);
  useEffect(() => {
    const flash = (location.state as { flash?: string } | null)?.flash;
    if (!flash) return;
    setLaunchFlash(flash);
    // Drop it from history so a reload or Back doesn't replay a stale banner.
    navigate("/live", { replace: true, state: null });
  }, [location.state, navigate]);

  // Wallet balance/positions reach the chain through the sidecar (health + positions
  // + per-market reads), so this is the one poll with real per-tick cost. Balances
  // don't move second-to-second — a slow cadence is plenty (and a trade reloads it).
  const wallet = useAsync(() => api.wallet(), [], 20000, "live:wallet");
  const live = useAsync(() => api.liveRuns(), [], 5000, "live:runs");
  const jobs = useAsync(() => api.jobs(), [], 3000, "jobs");
  // Per-wake metadata (timestamp/status/P&L) for a continuous job's decision history.
  const runs = useAsync(() => api.runs(), [], 5000, "runs");
  const runById = new Map((runs.data ?? []).map((r) => [r.run_id, r]));

  const [stoppingIds, setStoppingIds] = useState<Set<string>>(new Set());
  const [stoppingAll, setStoppingAll] = useState(false);
  const [stopErr, setStopErr] = useState<string | null>(null);

  const aliveJobs = (jobs.data ?? []).filter((j) => !j.finished_at);
  const liveRuns = live.data ?? [];
  // Count of stoppable agents: live jobs OR orphaned DB runs left `running` after restart.
  const stoppableCount = Math.max(aliveJobs.length, liveRuns.length);

  function findJobForRun(runId: string, agentName: string): JobInfo | undefined {
    const list = jobs.data ?? [];
    return (
      list.find((j) => !j.finished_at && (j.run_id === runId || (j.run_ids ?? []).includes(runId))) ||
      list.find((j) => !j.finished_at && j.label === agentName)
    );
  }

  async function stopJob(id: string) {
    setStopErr(null);
    setStoppingIds((prev) => new Set(prev).add(id));
    try {
      await api.jobStop(id);
    } catch (e) {
      setStopErr(e instanceof Error ? e.message : String(e));
    } finally {
      setStoppingIds((prev) => {
        const next = new Set(prev);
        next.delete(id);
        return next;
      });
      jobs.reload();
      live.reload();
    }
  }

  /** Prefer run-id stop so orphaned DB rows (no live job after restart) clear too. */
  async function stopRun(runId: string) {
    setStopErr(null);
    setStoppingIds((prev) => new Set(prev).add(runId));
    try {
      await api.runStop(runId);
    } catch (e) {
      setStopErr(e instanceof Error ? e.message : String(e));
    } finally {
      setStoppingIds((prev) => {
        const next = new Set(prev);
        next.delete(runId);
        return next;
      });
      jobs.reload();
      live.reload();
    }
  }

  async function stopAll() {
    setStopErr(null);
    setStoppingAll(true);
    try {
      await api.stopAllAgents();
    } catch (e) {
      setStopErr(e instanceof Error ? e.message : String(e));
    } finally {
      setStoppingAll(false);
      setStoppingIds(new Set());
      jobs.reload();
      live.reload();
    }
  }

  async function wakeJob(id: string) {
    try {
      await api.jobWake(id);
    } finally {
      jobs.reload();
    }
  }

  return (
    <div>
      <h1>Live</h1>
      <p className="subtitle">What the fleet is doing right now.</p>

      {launchFlash ? (
        <div className="okbox">
          {launchFlash}{" "}
          <a
            href="#"
            onClick={(e) => {
              e.preventDefault();
              setLaunchFlash(null);
            }}
          >
            dismiss
          </a>
        </div>
      ) : null}

      {stoppableCount > 0 ? (
        <div className="card stop-bar">
          <div className="toolbar" style={{ marginBottom: 0 }}>
            <div>
              <div className="stat-label">Agents</div>
              <div style={{ marginTop: 4 }}>
                <Badge kind="running">
                  <span className="live-dot" /> {stoppableCount} active
                </Badge>
                <span className="muted" style={{ marginLeft: 8 }}>
                  {aliveJobs.length === 0 && liveRuns.length > 0
                    ? "Orphaned after restart — Stop clears them from the DB."
                    : "Stop takes effect after the current decision step."}
                </span>
              </div>
            </div>
            <span className="spacer" />
            <button
              className="btn btn-danger"
              disabled={stoppingAll || stoppingIds.size > 0}
              title="Stop every running one-shot and continuous agent"
              onClick={() => {
                if (
                  window.confirm(
                    `Stop all ${stoppableCount} active agent(s)? Live agents finish the current step; orphans are cleared immediately.`,
                  )
                ) {
                  void stopAll();
                }
              }}
            >
              {stoppingAll || stoppingIds.size > 0
                ? "Stopping…"
                : `Stop all (${stoppableCount})`}
            </button>
          </div>
          {stopErr ? <ErrorBox message={stopErr} /> : null}
        </div>
      ) : null}

      <h2>Activity</h2>
      <ActivityFeed
        jobs={jobs.data ?? []}
        liveRuns={liveRuns}
        agentsLoading={jobs.loading || live.loading}
      />

      <h2>Sidecar</h2>
      <SidecarControl onChange={() => wallet.reload()} />

      <h2>Wallet</h2>
      {wallet.loading && !wallet.data ? <Loading what="wallet" /> : null}
      {wallet.data && !wallet.data.available ? (
        <div className="card muted">
          Wallet unavailable — the sidecar isn't up yet. Use <b>Start sidecar</b> above (balances
          load a few seconds after it boots).
        </div>
      ) : null}
      {wallet.data && wallet.data.available ? (
        <>
          <div className="grid-stats">
            <StatCard
              label="Network"
              value={wallet.data.network ?? "—"}
              small
              tone={wallet.data.network === "mainnet" ? "neg" : ""}
              hint={wallet.data.network === "mainnet" ? "REAL MONEY" : undefined}
            />
            <StatCard
              label="Wallet"
              value={
                <span className="mono" title={wallet.data.wallet_address ?? ""}>
                  {shortAddr(wallet.data.wallet_address)}
                </span>
              }
              small
            />
            <StatCard label="ETH (gas)" value={num(wallet.data.eth, 4)} small />
            <StatCard label="USDC" value={usd(wallet.data.token)} small />
          </div>
          <h2>Positions</h2>
          {wallet.data.positions.length ? (
            <table>
              <thead>
                <tr>
                  <th>Market</th>
                  <th>Outcome</th>
                  <th className="num">Shares</th>
                  <th className="num">Value</th>
                  <th>State</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {wallet.data.positions.map((p, i) => (
                  <PositionRow
                    key={`${p.market_address}-${p.outcome_idx}-${i}`}
                    pos={p}
                    network={wallet.data?.network}
                    allPositions={wallet.data?.positions ?? []}
                    onDone={() => wallet.reload()}
                  />
                ))}
              </tbody>
            </table>
          ) : (
            <div className="muted pad">No positions.</div>
          )}
        </>
      ) : null}

      <h2>Running agents</h2>
      {live.error ? <ErrorBox message={live.error} /> : null}
      {live.data && live.data.length ? (
        <table>
          <thead>
            <tr>
              <th>Agent</th>
              <th>Archetype</th>
              <th>Mode</th>
              <th>Started</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {live.data.map((r) => {
              const job = findJobForRun(r.run_id, r.agent_name);
              const stopping =
                stoppingIds.has(r.run_id) || (job ? stoppingIds.has(job.job_id) : false);
              const jobStopping = job?.status === "stopping";
              return (
                <tr key={r.run_id}>
                  <td>
                    {r.agent_name}
                    {!job ? (
                      <span className="muted" title="No live worker — leftover after dashboard restart">
                        {" "}
                        (orphaned)
                      </span>
                    ) : null}
                  </td>
                  <td className="muted">{r.archetype}</td>
                  <td>{modeBadge(r.mode)}</td>
                  <td className="muted">{ts(r.started_at)}</td>
                  <td>
                    <div className="row-actions">
                      <button
                        className="btn btn-danger"
                        disabled={stopping || jobStopping}
                        title={
                          job
                            ? "Stop this agent after the current step finishes"
                            : "Clear this orphaned run (no live worker after restart)"
                        }
                        onClick={() => void stopRun(r.run_id)}
                      >
                        {stopping || jobStopping ? "Stopping…" : "Stop"}
                      </button>
                      <Link to={`/runs/${r.run_id}`}>open →</Link>
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      ) : (
        <div className="muted pad">No agents currently running.</div>
      )}

      <h2>Recent launches</h2>
      {jobs.error ? <ErrorBox message={jobs.error} /> : null}
      {jobs.data && jobs.data.length ? (
        <table>
          <thead>
            <tr>
              <th>Started</th>
              <th>Kind</th>
              <th>Label</th>
              <th>Mode</th>
              <th>Status</th>
              <th>Run</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {jobs.data.map((j) => (
              <JobRow
                key={j.job_id}
                job={j}
                runById={runById}
                onStop={(id) => void stopJob(id)}
                onWake={wakeJob}
                stopping={stoppingIds.has(j.job_id)}
              />
            ))}
          </tbody>
        </table>
      ) : (
        <div className="muted pad">No launches this session.</div>
      )}
    </div>
  );
}
