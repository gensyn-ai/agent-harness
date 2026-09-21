import { useEffect, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { ApiError, api } from "../api";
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
import { useAsync, type AsyncState } from "../hooks";
import type {
  BookPosition,
  JobInfo,
  PositionBooks,
  RunSummary,
  SidecarStatus,
} from "../types";

const BOOKS_NET_KEY = "livePositionsNetwork";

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

  // A stop blocked by the live-wallet guard is a dead end unless we offer the way out:
  // the agent holding the guard may be wedged in an RPC call that only dies with the
  // sidecar. Surface "Force stop" once the polite stop has actually been refused.
  const [blocked, setBlocked] = useState(false);

  async function act(fn: () => Promise<SidecarStatus>) {
    setBusy(true);
    setErr(null);
    setMsg(null);
    try {
      const r = await fn();
      setMsg(r.message ?? "done");
      setBlocked(false);
      status.reload();
      onChange();
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
      setBlocked(e instanceof ApiError && e.status === 409);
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
          <>
            <button className="btn" disabled={busy} onClick={() => act(() => api.sidecarStop())}>
              Stop sidecar
            </button>
            {blocked ? (
              <button
                className="btn btn-danger"
                disabled={busy}
                title="Stop every live agent and the sidecar, even if an agent is wedged"
                onClick={() => {
                  if (
                    window.confirm(
                      "Force stop? This marks every live agent stopped — including one whose " +
                        "worker is still mid-step — and kills the chain-access process. An " +
                        "in-flight transaction may still land on chain.",
                    )
                  ) {
                    void act(() => api.sidecarStop(true));
                  }
                }}
              >
                Force stop
              </button>
            ) : null}
          </>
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

function positionState(p: BookPosition) {
  if (p.market_available === false) return <Badge kind="muted">market unavailable</Badge>;
  if (p.redeemable) return <Badge kind="ok">redeemable</Badge>;
  if (p.liquidatable) return <Badge kind="idle">liquidatable</Badge>;
  if (p.won === false) return <Badge kind="muted">resolved · lost</Badge>;
  if (p.source === "store") return <Badge kind="muted">from trade history</Badge>;
  return <Badge kind="muted">{p.market_status ?? "—"}</Badge>;
}

function PositionRow({
  pos,
  network,
  allPositions,
  showAgent,
  actionsEnabled,
  onDone,
}: {
  pos: BookPosition;
  network?: string | null;
  allPositions: BookPosition[];
  showAgent?: boolean;
  actionsEnabled: boolean;
  onDone: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const isMainnet = network === "mainnet";
  const canAct = actionsEnabled && (pos.redeemable || pos.liquidatable);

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
      {showAgent ? (
        <td className="muted">{pos.agent_name ?? "Unattributed"}</td>
      ) : null}
      <td className="mono" title={label}>
        {pos.market_url ? (
          <a href={pos.market_url} target="_blank" rel="noreferrer">
            {display}
          </a>
        ) : (
          display
        )}
        {pos.market_available === false ? (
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
        {canAct && pos.redeemable ? (
          <button
            className={isMainnet ? "btn btn-danger" : "btn"}
            disabled={busy}
            onClick={() => act("redeem")}
          >
            {busy ? "…" : "Redeem"}
          </button>
        ) : canAct && pos.liquidatable ? (
          <button
            className={isMainnet ? "btn btn-danger" : "btn"}
            disabled={busy}
            onClick={() => act("liquidate")}
          >
            {busy ? "…" : "Liquidate"}
          </button>
        ) : null}
        {err ? <ErrorBox message={err} /> : null}
      </td>
    </tr>
  );
}

function agoLabel(iso: string | undefined | null, nowMs: number): string {
  if (!iso) return "—";
  const t = Date.parse(iso);
  if (Number.isNaN(t)) return "—";
  const s = Math.max(0, Math.floor((nowMs - t) / 1000));
  if (s < 5) return "just now";
  if (s < 60) return `${s}s ago`;
  const m = Math.floor(s / 60);
  return `${m}m ago`;
}

function filterPositions(rows: BookPosition[], agentFilter: string): BookPosition[] {
  if (agentFilter === "all") return rows;
  if (agentFilter === "__unattributed__") return rows.filter((r) => !r.agent_name);
  return rows.filter((r) => r.agent_name === agentFilter);
}

function groupByAgent(rows: BookPosition[]): { agent: string; rows: BookPosition[] }[] {
  const order: string[] = [];
  const map = new Map<string, BookPosition[]>();
  for (const r of rows) {
    const key = r.agent_name ?? "Unattributed";
    if (!map.has(key)) {
      map.set(key, []);
      order.push(key);
    }
    map.get(key)!.push(r);
  }
  const scored = order.map((agent) => {
    const list = map.get(agent)!;
    const value = list.reduce((s, p) => s + (p.value_usdc ?? 0), 0);
    return { agent, rows: list, value };
  });
  scored.sort((a, b) => {
    if (a.agent === "Unattributed") return 1;
    if (b.agent === "Unattributed") return -1;
    return b.value - a.value || a.agent.localeCompare(b.agent);
  });
  return scored.map(({ agent, rows: r }) => ({ agent, rows: r }));
}

function PositionsBook({
  title,
  emptyHint,
  rows,
  network,
  showAgentCol,
  actionsEnabled,
  onDone,
}: {
  title: string;
  emptyHint: string;
  rows: BookPosition[];
  network: string;
  showAgentCol: boolean;
  actionsEnabled: boolean;
  onDone: () => void;
}) {
  const [collapsed, setCollapsed] = useState<Set<string>>(() => new Set());
  const groups = groupByAgent(rows);
  const total = rows.reduce((s, p) => s + (p.value_usdc ?? 0), 0);

  function toggle(agent: string) {
    setCollapsed((prev) => {
      const next = new Set(prev);
      if (next.has(agent)) next.delete(agent);
      else next.add(agent);
      return next;
    });
  }

  return (
    <div className="positions-book">
      <div className="toolbar" style={{ marginBottom: 8 }}>
        <h3 style={{ margin: 0 }}>
          {title}{" "}
          <span className="muted">
            ({rows.length}
            {rows.length ? ` · ${usd(total)}` : ""})
          </span>
        </h3>
      </div>
      {!rows.length ? (
        <div className="muted pad">{emptyHint}</div>
      ) : (
        groups.map(({ agent, rows: groupRows }) => {
          const open = !collapsed.has(agent);
          const gVal = groupRows.reduce((s, p) => s + (p.value_usdc ?? 0), 0);
          return (
            <div key={agent} className="agent-pos-group">
              <button
                type="button"
                className="agent-pos-head"
                onClick={() => toggle(agent)}
                aria-expanded={open}
              >
                <span className="mono">{open ? "▾" : "▸"}</span> {agent}
                <span className="muted">
                  {" "}
                  · {groupRows.length} · {usd(gVal)}
                </span>
              </button>
              {open ? (
                <table>
                  <thead>
                    <tr>
                      {showAgentCol ? <th>Agent</th> : null}
                      <th>Market</th>
                      <th>Outcome</th>
                      <th className="num">Shares</th>
                      <th className="num">Value</th>
                      <th>State</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {groupRows.map((p, i) => (
                      <PositionRow
                        key={`${p.mode}-${p.market_address}-${p.outcome_idx}-${p.agent_name ?? "_"}-${i}`}
                        pos={p}
                        network={network}
                        allPositions={groupRows}
                        showAgent={showAgentCol}
                        actionsEnabled={actionsEnabled}
                        onDone={onDone}
                      />
                    ))}
                  </tbody>
                </table>
              ) : null}
            </div>
          );
        })
      )}
    </div>
  );
}

function PositionsPanel({
  booksNet,
  setBooksNet,
  books,
  onReload,
}: {
  booksNet: "mainnet" | "testnet";
  setBooksNet: (n: "mainnet" | "testnet") => void;
  books: AsyncState<PositionBooks>;
  onReload: () => void;
}) {
  const [agentFilter, setAgentFilter] = useState("all");
  const [nowMs, setNowMs] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setNowMs(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);

  const data = books.data;
  const sync = data?.sync_status;
  const mismatch =
    data?.sidecar_network && data.sidecar_network !== booksNet ? data.sidecar_network : null;

  useEffect(() => {
    // Reset agent filter when network tab changes (agent set differs).
    setAgentFilter("all");
  }, [booksNet]);

  const liveRows = filterPositions(data?.live ?? [], agentFilter);
  const paperRows = filterPositions(data?.paper ?? [], agentFilter);
  // Agent is shown in group headers; skip redundant per-row Agent column.
  const showAgentCol = false;
  const actionsEnabled = sync === "on_chain";

  return (
    <div className="card positions-panel">
      <div className="toolbar" style={{ marginBottom: 12 }}>
        <div className="net-tabs" role="tablist" aria-label="Network">
          {(["mainnet", "testnet"] as const).map((n) => (
            <button
              key={n}
              type="button"
              role="tab"
              aria-selected={booksNet === n}
              className={`net-tab${booksNet === n ? " active" : ""}${n === "mainnet" ? " mainnet" : ""}`}
              onClick={() => setBooksNet(n)}
            >
              {n === "mainnet" ? "Mainnet" : "Testnet"}
            </button>
          ))}
        </div>
        <span className="spacer" />
        <span className="muted" title={data?.fetched_at ?? ""}>
          Updated {agoLabel(data?.fetched_at, nowMs)}
        </span>
        <button className="btn" disabled={books.loading} onClick={() => onReload()}>
          {books.loading ? "Refreshing…" : "Refresh"}
        </button>
      </div>

      {books.error ? <ErrorBox message={books.error} /> : null}
      {books.loading && !data ? <Loading what="positions" /> : null}

      {data ? (
        <>
          {sync === "history_only" ? (
            <div className={`sync-banner${mismatch ? " warn" : ""}`}>
              {mismatch
                ? `Sidecar is on ${mismatch} — showing ${booksNet} live book from trade history. Switch the sidecar to ${booksNet} for on-chain sync and redeem.`
                : `Sidecar offline or not on ${booksNet} — showing ${booksNet} live book from trade history.`}
            </div>
          ) : (
            <div className="sync-banner ok">On-chain sync · {networkBadge(booksNet)}</div>
          )}

          <div className="grid-stats" style={{ marginTop: 12 }}>
            <StatCard
              label="Wallet"
              value={
                data.wallet_address ? (
                  <span className="mono" title={data.wallet_address}>
                    {shortAddr(data.wallet_address)}
                  </span>
                ) : (
                  <span className="muted">—</span>
                )
              }
              small
            />
            <StatCard
              label="ETH (gas)"
              value={data.eth != null ? num(data.eth, 4) : "—"}
              small
            />
            <StatCard
              label="USDC"
              value={data.token != null ? usd(data.token) : "—"}
              small
            />
            <StatCard
              label="Sync"
              value={sync === "on_chain" ? "on-chain" : "history only"}
              small
              tone={sync === "on_chain" ? "" : "neg"}
            />
          </div>

          <div className="field" style={{ maxWidth: 280, marginTop: 12 }}>
            <label>Agent</label>
            <select value={agentFilter} onChange={(e) => setAgentFilter(e.target.value)}>
              <option value="all">All agents</option>
              {(data.agents ?? []).map((a) => (
                <option
                  key={a.name}
                  value={a.name === "Unattributed" ? "__unattributed__" : a.name}
                >
                  {a.name}
                  {a.live_count || a.paper_count
                    ? ` (${a.live_count}L / ${a.paper_count}P)`
                    : ""}
                </option>
              ))}
            </select>
          </div>

          <PositionsBook
            title="Live positions"
            emptyHint={
              sync === "history_only"
                ? `No live positions on ${booksNet} in trade history.`
                : `No live positions on ${booksNet}.`
            }
            rows={liveRows}
            network={booksNet}
            showAgentCol={showAgentCol}
            actionsEnabled={actionsEnabled}
            onDone={onReload}
          />
          <PositionsBook
            title="Paper positions"
            emptyHint={`No paper positions on ${booksNet}.`}
            rows={paperRows}
            network={booksNet}
            showAgentCol={showAgentCol}
            actionsEnabled={false}
            onDone={onReload}
          />
        </>
      ) : null}
    </div>
  );
}

export function LivePanel() {
  const location = useLocation();
  const navigate = useNavigate();
  const [launchFlash, setLaunchFlash] = useState<string | null>(null);
  useEffect(() => {
    const flash = (location.state as { flash?: string } | null)?.flash;
    if (!flash) return;
    setLaunchFlash(flash);
    navigate("/live", { replace: true, state: null });
  }, [location.state, navigate]);

  const [booksNet, setBooksNet] = useState<"mainnet" | "testnet">(() => {
    try {
      const v = localStorage.getItem(BOOKS_NET_KEY);
      return v === "mainnet" || v === "testnet" ? v : "testnet";
    } catch {
      return "testnet";
    }
  });
  function chooseNet(n: "mainnet" | "testnet") {
    setBooksNet(n);
    try {
      localStorage.setItem(BOOKS_NET_KEY, n);
    } catch {
      /* ignore */
    }
  }

  // Books poll faster than balances alone — attribution + paper need freshness.
  const books = useAsync(
    () => api.liveBooks(booksNet),
    [booksNet],
    9000,
    `live:books:${booksNet}`,
  );
  const live = useAsync(() => api.liveRuns(), [], 5000, "live:runs");
  const jobs = useAsync(() => api.jobs(), [], 3000, "jobs");
  const runs = useAsync(() => api.runs(), [], 5000, "runs");
  // The detached background fleet daemon lives outside this process's job list, so it
  // needs its own status poll — otherwise an idle fleet is invisible (and unstoppable) here.
  const watch = useAsync(() => api.watchStatus(), [], 5000, "watch:status");
  const runById = new Map((runs.data ?? []).map((r) => [r.run_id, r]));

  const [stoppingIds, setStoppingIds] = useState<Set<string>>(new Set());
  const [stoppingAll, setStoppingAll] = useState(false);
  const [stoppingDaemon, setStoppingDaemon] = useState(false);
  const [stopErr, setStopErr] = useState<string | null>(null);
  const [stopTried, setStopTried] = useState(false);

  const aliveJobs = (jobs.data ?? []).filter((j) => !j.finished_at);
  const liveRuns = live.data ?? [];
  const stoppableCount = Math.max(aliveJobs.length, liveRuns.length);

  function reloadBooks() {
    books.reload();
  }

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
      const r = await api.runStop(runId);
      // A daemon-owned agent has no per-agent stop — the whole background fleet was
      // stopped. Tell the user instead of letting the row just blink out.
      if (r.mode !== "signal" && r.message) setStopErr(r.message);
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
      watch.reload();
    }
  }

  async function stopDaemon() {
    setStopErr(null);
    setStoppingDaemon(true);
    try {
      await api.watchStop();
    } catch (e) {
      setStopErr(e instanceof Error ? e.message : String(e));
    } finally {
      setStoppingDaemon(false);
      watch.reload();
      jobs.reload();
      live.reload();
    }
  }

  async function stopAll(force = false) {
    setStopErr(null);
    setStoppingAll(true);
    try {
      const r = await api.stopAllAgents(force);
      // Surface the outcome — especially force-clears of jobs that had no stop Event.
      if (r.message) setStopErr(r.message);
      // A polite stop only signals; a wedged worker never gets to the check, so offer
      // the force pass once the user has seen the normal one leave agents running.
      setStopTried(true);
    } catch (e) {
      setStopErr(e instanceof Error ? e.message : String(e));
    } finally {
      setStoppingAll(false);
      setStoppingIds(new Set());
      jobs.reload();
      live.reload();
      watch.reload();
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
            {stopTried ? (
              <button
                className="btn btn-danger"
                disabled={stoppingAll}
                title="Mark every live run stopped even if its worker thread is wedged"
                onClick={() => {
                  if (
                    window.confirm(
                      "Force stop? Agents that ignored the normal stop are marked stopped in " +
                        "the database even though their worker may still be mid-step. Use this " +
                        "when an agent is stuck in an RPC or model call.",
                    )
                  ) {
                    void stopAll(true);
                  }
                }}
              >
                Force stop all
              </button>
            ) : null}
          </div>
          {stopErr ? <ErrorBox message={stopErr} /> : null}
        </div>
      ) : null}

      {watch.data?.running ? (
        <div className="card stop-bar">
          <div className="toolbar" style={{ marginBottom: 0 }}>
            <div>
              <div className="stat-label">Background fleet</div>
              <div style={{ marginTop: 4 }}>
                <Badge kind="running">
                  <span className="live-dot" /> daemon running
                </Badge>
                <span className="muted" style={{ marginLeft: 8 }}>
                  pid {watch.data.pid} — detached process; its agents keep trading even if
                  this dashboard restarts. Stop shuts down the whole fleet.
                </span>
              </div>
            </div>
            <span className="spacer" />
            <button
              className="btn btn-danger"
              disabled={stoppingDaemon}
              title="Stop the detached background fleet daemon (all agents it runs wind down after their current step)"
              onClick={() => {
                if (
                  window.confirm(
                    "Stop the background fleet daemon? All agents it runs wind down after their current step.",
                  )
                ) {
                  void stopDaemon();
                }
              }}
            >
              {stoppingDaemon ? "Stopping…" : "Stop background fleet"}
            </button>
          </div>
          {!stoppableCount && stopErr ? <ErrorBox message={stopErr} /> : null}
        </div>
      ) : null}

      <h2>Activity</h2>
      <ActivityFeed
        jobs={jobs.data ?? []}
        liveRuns={liveRuns}
        agentsLoading={jobs.loading || live.loading}
      />

      <h2>Sidecar</h2>
      <SidecarControl onChange={reloadBooks} />

      <h2>Positions</h2>
      <PositionsPanel
        booksNet={booksNet}
        setBooksNet={chooseNet}
        books={books}
        onReload={reloadBooks}
      />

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

