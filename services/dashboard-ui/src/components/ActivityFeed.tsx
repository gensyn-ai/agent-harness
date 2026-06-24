import { Link } from "react-router-dom";
import { api } from "../api";
import { clock } from "../fmt";
import { useAsync } from "../hooks";
import type { ActivityEvent } from "../types";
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
      {ev.reasoning ? <div className="ev-why">{ev.reasoning}</div> : null}
    </li>
  );
}

// Collective, auto-refreshing console of what every agent is doing across the
// fleet — newest first. Cached + polled, so switching tabs and coming back is
// instant (no reload flash).
export function ActivityFeed() {
  const feed = useAsync<ActivityEvent[]>(() => api.activity(120), [], 2500, "activity");
  const events = feed.data ?? [];

  return (
    <div className="card terminal">
      <div className="terminal-head">
        <span className="live-dot" /> live activity
        <span className="spacer" />
        <span className="muted">{events.length ? `${events.length} recent steps` : ""}</span>
      </div>
      {feed.error ? <ErrorBox message={feed.error} /> : null}
      {events.length ? (
        <ol className="ev-list">
          {events.map((ev) => (
            <EventLine key={ev.step_id} ev={ev} />
          ))}
        </ol>
      ) : (
        <div className="muted pad">
          No agent activity yet. Launch one from Configure &amp; Launch — its decisions and
          trades stream here.
        </div>
      )}
    </div>
  );
}
