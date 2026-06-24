import { useMemo, useState } from "react";
import { api } from "./api";
import { DetailDrawer } from "./components/DetailDrawer";
import { HeroChart, type Metric } from "./components/HeroChart";
import { Standings } from "./components/Standings";
import { useAsync } from "./hooks";
import { clipRows, seriesDomain, useReplay, type ReplayState } from "./replay";
import type { LeaderboardRow } from "./types";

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
  const [metric, setMetric] = useState<Metric>("usd"); // USDC is the primary view; % is secondary
  const [selected, setSelected] = useState<LeaderboardRow | null>(null);

  const full = board.data ?? [];
  const domain = useMemo(() => seriesDomain(full), [full]);
  const replay = useReplay(domain);
  const replaying = replay.playhead != null;

  // Clip every agent's series to the playhead (and re-rank) during replay; live otherwise.
  const rows = useMemo(() => clipRows(full, replay.playhead), [full, replay.playhead]);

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
        <div className="brand">
          <span className="brand-mark">◆</span>
          <span>Gensyn Delphi — Agent Leaderboard</span>
        </div>
        <div className="brand-sub muted small">
          {full.length} agents competing live on mainnet · updates as outcomes resolve
        </div>
      </header>

      {board.error && <div className="errorbox">⚠ {board.error}</div>}
      {board.loading && !full.length && <div className="muted pad">Loading leaderboard…</div>}

      <section className="card hero">
        <div className="hero-head">
          <h1>Portfolio value over time</h1>
          <div className="toggle">
            <button className={metric === "usd" ? "on" : ""} onClick={() => setMetric("usd")}>
              USDC
            </button>
            <button className={metric === "pct" ? "on" : ""} onClick={() => setMetric("pct")}>
              % return
            </button>
          </div>
        </div>
        <HeroChart
          rows={rows}
          metric={metric}
          xDomain={replaying && domain ? domain : undefined}
          yDomain={yDomain}
        />
        <ReplayBar replay={replay} />
      </section>

      <section className="card">
        <h2>Standings{replaying ? ` · ${fmtPlayhead(replay.playhead as number)}` : ""}</h2>
        <Standings rows={rows} onSelect={setSelected} />
      </section>

      {selected && <DetailDrawer row={selected} onClose={() => setSelected(null)} />}

      <footer className="pagefoot muted small">Read-only public demo · Powered by Gensyn Delphi</footer>
    </div>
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
