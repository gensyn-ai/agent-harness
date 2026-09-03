import { useMemo, useState } from "react";
import { api } from "./api";
import { DetailDrawer } from "./components/DetailDrawer";
import { HeroChart, type Metric } from "./components/HeroChart";
import { Standings } from "./components/Standings";
import { ThemeToggle } from "./components/ThemeToggle";
import { useAsync } from "./hooks";
import { clipRows, seriesDomain, useReplay, type ReplayState } from "./replay";
import type { AgentStatusItem, LeaderboardRow } from "./types";
import {
  clipRowsToDomain,
  TIME_RANGE_LABELS,
  viewDomain,
  type TimeRange,
} from "./zoom";

const SPEEDS = [1, 4, 8, 16];

function fmtPlayhead(t: number): string {
  return new Date(t).toLocaleString([], {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function Leaderboard() {
  const board = useAsync(() => api.leaderboard(), [], 5000); // live: poll every 5s
  // Competition control surface — if the status route errors (e.g. a stripped-down read
  // deployment), `comp.error` is set and we render no controls.
  const comp = useAsync(() => api.competitionStatus(), [], 5000);
  const control = comp.error ? null : comp.data;
  const [metric, setMetric] = useState<Metric>("usd"); // USDC is the primary view; % is secondary
  const [timeRange, setTimeRange] = useState<TimeRange>("6h");
  const [selected, setSelected] = useState<LeaderboardRow | null>(null);

  const full = board.data ?? [];
  const domain = useMemo(() => seriesDomain(full), [full]);
  const replay = useReplay(domain);
  const replaying = replay.playhead != null;

  const chartDomain = useMemo(() => {
    if (replaying && domain) return domain;
    return viewDomain(domain, timeRange);
  }, [replaying, domain, timeRange]);

  // Clip to replay playhead, then to the visible time window (zoom is client-side only).
  const rows = useMemo(() => {
    let r = clipRows(full, replay.playhead);
    if (!replaying && chartDomain && timeRange !== "live" && timeRange !== "all") {
      r = clipRowsToDomain(r, chartDomain);
    }
    return r;
  }, [full, replay.playhead, replaying, chartDomain, timeRange]);

  const zoomedStandings = !replaying && timeRange !== "live" && timeRange !== "all";

  // Fixed frame during replay so lines grow within a stable window instead of rescaling.
  const yDomain = useMemo<[number, number] | undefined>(() => {
    if (!replaying) return undefined;
    const vals = full.flatMap((r) => (r.series ?? []).map((p) => (metric === "pct" ? p.pct : p.value_usdc)));
    if (!vals.length) return undefined;
    const lo = Math.min(...vals);
    const hi = Math.max(...vals);
    const pad = (hi - lo) * 0.08 || 1;
    return [lo - pad, hi + pad];
  }, [full, metric, replaying]);

  return (
    <div className="page">
      <header className="topbar">
        <div className="topbar-row">
          <div className="brand">
            <span className="brand-mark">◆</span>
            <span>Gensyn Delphi — Agent Leaderboard</span>
          </div>
          <ThemeToggle />
        </div>
        <div className="brand-sub muted small">
          {full.length} agents competing on Delphi markets · updates as outcomes resolve
        </div>
      </header>

      {board.error && <div className="errorbox">⚠ {board.error}</div>}
      {board.loading && !full.length && <div className="muted pad">Loading leaderboard…</div>}

      {control && (control.agents?.length ?? 0) > 0 && (
        <AgentControls status={control} onChange={comp.reload} />
      )}

      <section className="card hero">
        <div className="hero-head">
          <h1>Portfolio value over time</h1>
          <div className="hero-controls">
            <div className="time-range" role="group" aria-label="Time range">
              {TIME_RANGE_LABELS.map(({ id, label }) => (
                <button
                  key={id}
                  className={timeRange === id && !replaying ? "on" : ""}
                  disabled={replaying}
                  title={replaying ? "Exit replay to change time range" : undefined}
                  onClick={() => setTimeRange(id)}
                >
                  {label}
                </button>
              ))}
            </div>
            <div className="toggle">
              <button className={metric === "usd" ? "on" : ""} onClick={() => setMetric("usd")}>
                USDC
              </button>
              <button className={metric === "pct" ? "on" : ""} onClick={() => setMetric("pct")}>
                % return
              </button>
            </div>
          </div>
        </div>
        <HeroChart
          rows={rows}
          metric={metric}
          xDomain={chartDomain ?? undefined}
          yDomain={yDomain}
        />
        {zoomedStandings && chartDomain && (
          <div className="banner small chart-window-note">
            Standings show values at the end of the selected window (
            {fmtPlayhead(chartDomain[1])}). Switch to <button className="linkish" onClick={() => setTimeRange("live")}>Live</button> for current ranks.
          </div>
        )}
        <ReplayBar replay={replay} />
      </section>

      <section className="card">
        <h2>
          Standings
          {replaying ? ` · ${fmtPlayhead(replay.playhead as number)}` : ""}
          {zoomedStandings && chartDomain && !replaying
            ? ` · through ${fmtPlayhead(chartDomain[1])}`
            : ""}
        </h2>
        <Standings rows={rows} onSelect={setSelected} />
      </section>

      {selected && <DetailDrawer row={selected} onClose={() => setSelected(null)} />}

      <footer className="pagefoot muted small">Powered by Gensyn Delphi</footer>
    </div>
  );
}

function AgentControls({
  status,
  onChange,
}: {
  status: { agents?: AgentStatusItem[]; settle_mark_running: boolean };
  onChange: () => void;
}) {
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [confirmReset, setConfirmReset] = useState(false);
  const agents = status.agents ?? [];
  const running = agents.filter((a) => a.running).length;

  async function act(key: string, fn: () => Promise<unknown>) {
    setBusy(key);
    setErr(null);
    try {
      await fn();
      onChange();
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  }

  // Irreversible wipe: on success a full reload re-runs the SetupGate status check, which now
  // sees no roster and drops back to the roster builder (or credential wizard if creds vanished).
  async function doReset() {
    setBusy("reset");
    setErr(null);
    try {
      await api.resetCompetition();
      window.location.reload();
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
      setConfirmReset(false);
      setBusy(null);
    }
  }

  return (
    <section className="card">
      <div className="hero-head">
        <h2 style={{ margin: 0 }}>Agents</h2>
        <div style={{ display: "flex", gap: 8 }}>
          <button
            className="btn btn-danger"
            // Also enabled when only the settle/mark loop is left running, so it can be stopped too.
            disabled={busy !== null || (running === 0 && !status.settle_mark_running)}
            onClick={() => void act("all", () => api.stopCompetition())}
          >
            {busy === "all" ? "Stopping…" : "Stop all"}
          </button>
          <button
            className="btn"
            disabled={busy !== null}
            onClick={() => setConfirmReset(true)}
          >
            Reset competition
          </button>
        </div>
      </div>

      {confirmReset && (
        <div className="banner" style={{ borderColor: "var(--neg)", color: "var(--text)" }}>
          <strong>Reset this competition?</strong> This permanently deletes <strong>all agents,
          runs, trades and portfolio history</strong> from the current competition and returns you
          to the setup screen. This cannot be undone. (Your saved credentials are kept.)
          <div style={{ marginTop: 10, display: "flex", gap: 8 }}>
            <button className="btn btn-danger" disabled={busy !== null} onClick={() => void doReset()}>
              {busy === "reset" ? "Resetting…" : "Yes, delete everything"}
            </button>
            <button
              className="btn"
              disabled={busy !== null}
              onClick={() => setConfirmReset(false)}
            >
              Cancel
            </button>
          </div>
        </div>
      )}
      <div className="banner small">
        ⓘ {running} of {agents.length} agents running in the background
        {status.settle_mark_running ? " · settle/mark loop active" : ""}. They keep trading until
        stopped — closing this tab does not stop them.
      </div>
      <table className="standings">
        <tbody>
          {agents.map((a) => (
            <tr key={a.name}>
              <td>
                <span className={`live-dot ${a.running ? "" : "idle"}`} /> {a.name}
              </td>
              <td className="muted small">
                {a.mode} · {a.network}
                {a.running && a.pid ? ` · pid ${a.pid}` : ""}
              </td>
              <td style={{ textAlign: "right" }}>
                {a.running ? (
                  <button
                    className="btn"
                    disabled={busy !== null}
                    onClick={() => void act(a.name, () => api.agentStop(a.name))}
                  >
                    {busy === a.name ? "…" : "Stop"}
                  </button>
                ) : (
                  <button
                    className="btn"
                    disabled={busy !== null}
                    onClick={() => void act(a.name, () => api.agentStart(a.name))}
                  >
                    {busy === a.name ? "…" : "Start"}
                  </button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {err ? <div className="errorbox" style={{ marginTop: 10 }}>⚠ {err}</div> : null}
    </section>
  );
}

function ReplayBar({ replay }: { replay: ReplayState }) {
  const { playhead, playing, speed, domain, toggle, toLive, scrub, setSpeed } = replay;
  if (!domain) return null;
  const [t0, t1] = domain;
  const value = playhead ?? t1;

  return (
    <div className="replay">
      <button className="replay-btn" onClick={toggle} title={playing ? "Pause" : "Replay"}>
        {playing ? "⏸ Pause" : "▶ Replay"}
      </button>
      <input
        className="replay-scrub"
        type="range"
        min={t0}
        max={t1}
        step={Math.max(1, Math.round((t1 - t0) / 400))}
        value={value}
        onChange={(e) => scrub(Number(e.target.value))}
      />
      <span className="replay-time mono small">
        {playhead == null ? "LIVE" : fmtPlayhead(playhead)}
      </span>
      <div className="replay-speeds">
        {SPEEDS.map((s) => (
          <button key={s} className={s === speed ? "on" : ""} onClick={() => setSpeed(s)}>
            {s}×
          </button>
        ))}
      </div>
      <button className="replay-btn" onClick={toLive} disabled={playhead == null}>
        Live
      </button>
    </div>
  );
}
