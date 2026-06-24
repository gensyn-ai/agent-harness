import { useEffect, useState } from "react";
import type { LeaderboardRow } from "./types";

/**
 * DEMO-only "accelerated time" replay. Purely client-side over the `series` the API
 * already returns — no backend involvement. A playhead sweeps the full time window;
 * the chart + standings are derived from each agent's series clipped to `playhead`.
 */

// Real wall-clock seconds for a 1x sweep of the ENTIRE window (any span).
const BASE_SWEEP_SECONDS = 26;
const TICK_MS = 50;

export interface ReplayState {
  playhead: number | null; // epoch ms; null = live (show full data)
  playing: boolean;
  speed: number;
  domain: [number, number] | null;
  toggle: () => void; // play/pause (restarts from the start if at the end or live)
  toLive: () => void; // clear the playhead → live view
  scrub: (t: number) => void; // drag the playhead (pauses)
  setSpeed: (s: number) => void;
}

export function useReplay(domain: [number, number] | null): ReplayState {
  const [playhead, setPlayhead] = useState<number | null>(null);
  const [playing, setPlaying] = useState(false);
  const [speed, setSpeed] = useState(4);

  // Advance the playhead while playing.
  useEffect(() => {
    if (!playing || !domain) return;
    const [t0, t1] = domain;
    const span = t1 - t0;
    if (span <= 0) return;
    const perTick = (span / (BASE_SWEEP_SECONDS * 1000)) * speed * TICK_MS;
    const id = setInterval(() => {
      setPlayhead((p) => {
        const cur = p == null ? t0 : p;
        const next = cur + perTick;
        return next >= t1 ? t1 : next;
      });
    }, TICK_MS);
    return () => clearInterval(id);
  }, [playing, domain, speed]);

  // Stop when the playhead reaches the end.
  useEffect(() => {
    if (domain && playhead != null && playhead >= domain[1]) setPlaying(false);
  }, [playhead, domain]);

  const toggle = () => {
    if (!domain) return;
    if (playing) {
      setPlaying(false);
      return;
    }
    // From a fresh/live state or after finishing, (re)start at the beginning.
    if (playhead == null || playhead >= domain[1]) setPlayhead(domain[0]);
    setPlaying(true);
  };

  const toLive = () => {
    setPlaying(false);
    setPlayhead(null);
  };

  const scrub = (t: number) => {
    if (!domain) return;
    setPlaying(false);
    setPlayhead(Math.min(domain[1], Math.max(domain[0], t)));
  };

  return { playhead, playing, speed, domain, toggle, toLive, scrub, setSpeed };
}

/** The global [min,max] timestamp across all agents' series (ms), or null if empty. */
export function seriesDomain(rows: LeaderboardRow[]): [number, number] | null {
  let lo = Infinity;
  let hi = -Infinity;
  for (const r of rows) {
    for (const p of r.series ?? []) {
      const t = new Date(p.ts).getTime();
      if (Number.isNaN(t)) continue;
      if (t < lo) lo = t;
      if (t > hi) hi = t;
    }
  }
  return lo <= hi ? [lo, hi] : null;
}

/**
 * The leaderboard "as of" `playhead`: each agent's series truncated to that instant,
 * its current value/return recomputed from the last visible point, and the whole board
 * re-ranked — so standings reorder live as agents overtake one another during replay.
 * `playhead == null` returns rows unchanged (live view).
 */
export function clipRows(rows: LeaderboardRow[], playhead: number | null): LeaderboardRow[] {
  if (playhead == null) return rows;
  const clipped = rows.map((r) => {
    const series = (r.series ?? []).filter((p) => new Date(p.ts).getTime() <= playhead);
    const last = series.length ? series[series.length - 1] : null;
    const value = last ? last.value_usdc : r.starting_capital_usdc;
    return {
      ...r,
      series,
      current_value_usdc: value,
      pct_return: last ? last.pct : 0,
      abs_pnl_usdc: value - r.starting_capital_usdc,
    };
  });
  clipped.sort((a, b) => b.current_value_usdc - a.current_value_usdc);
  clipped.forEach((r, i) => {
    r.rank = i + 1;
  });
  return clipped;
}
