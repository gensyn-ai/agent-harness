import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";
import { clock } from "../fmt";
import { useAsync } from "../hooks";
import type { ActivityEvent, JobInfo, RunSummary } from "../types";
import { ErrorBox } from "./common";

// Map a step's status to a terminal "glyph" colour, so trades/holds/rejects are
// scannable at a glance without opening the run.
function toneFor(status: string): string {
  if (status === "filled") return "pos";
  if (status === "failed" || status === "rejected") return "neg";
  if (status === "hold") return "muted";
  return "";
}

function EventLine({ ev }: { ev: ActivityEvent }) {
  return (
    <li className="ev">
      <div className="ev-row">
        <span className="ev-ts">{clock(ev.timestamp)}</span>
        <span className={`ev-dot ${toneFor(ev.status)}`} />
        <span className="ev-agent" title={`${ev.archetype} · ${ev.network}/${ev.mode}`}>
          {ev.agent_name}
        </span>
        <span className={`ev-summary ${toneFor(ev.status)}`}>{ev.summary}</span>
        <span className="spacer" />
        <Link className="ev-open" to={`/runs/${ev.run_id}`}>
          open →
        </Link>
      </div>
      {ev.reasoning ? (
        <div className="ev-why">
          <span className="muted">Portfolio review + action rationale: </span>
          {ev.reasoning}
        </div>
      ) : null}
    </li>
  );
}

// Collective, auto-refreshing console of what every agent is doing across the
// fleet — newest first. Cached + polled, so switching tabs and coming back is
// instant (no reload flash).
export function ActivityFeed({
  jobs,
  liveRuns,
  agentsLoading,
}: {
  jobs: JobInfo[];
  liveRuns: RunSummary[];
  agentsLoading: boolean;
}) {
  const feed = useAsync<ActivityEvent[]>(() => api.activity(120), [], 2500, "activity");
  const events = feed.data ?? [];
  const aliveJobs = jobs.filter((j) => !j.finished_at);
  const activeNames = Array.from(
    new Set([
      ...aliveJobs.map((j) => j.label),
      ...liveRuns.map((r) => r.agent_name),
    ]),
  );
  const activeCount = activeNames.length;

  let emptyState: ReactNode;
  if (feed.loading || agentsLoading) {
    emptyState = "Loading agent activity…";
  } else if (activeCount > 0) {
    const agents =
      activeCount === 1
        ? `"${activeNames[0]}" is running`
        : `${activeCount} agents are running`;
    emptyState = (
      <>
        {agents}, but {activeCount === 1 ? "it has" : "they have"} not recorded a decision yet.
        Activity appears after a decision step finishes; LLM reasoning and web search can take
        several minutes.
      </>
    );
  } else {
    emptyState = (
      <>
        No agents are running. Launch one from Configure &amp; Launch — its completed decisions
        and trades will stream here.
      </>
    );
  }

  return (
    <div className="card terminal">
      <div className="terminal-head">
        {activeCount > 0 ? <span className="live-dot" /> : null} live activity
        <span className="spacer" />
        <span className="muted">
          {events.length
            ? `${events.length} recent steps`
            : activeCount
              ? `${activeCount} active · waiting for first step`
              : ""}
        </span>
      </div>
      {feed.error ? <ErrorBox message={feed.error} /> : null}
      {events.length ? (
        <ol className="ev-list">
          {events.map((ev) => (
            <EventLine key={ev.step_id} ev={ev} />
          ))}
        </ol>
      ) : (
        <div className="muted pad">{emptyState}</div>
      )}
    </div>
  );
}
