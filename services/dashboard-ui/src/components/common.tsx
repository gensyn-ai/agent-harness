import type { ReactNode } from "react";

export function Loading({ what }: { what?: string }) {
  return <div className="muted pad">Loading{what ? ` ${what}` : ""}…</div>;
}

export function ErrorBox({ message }: { message: string }) {
  return <div className="errorbox">⚠ {message}</div>;
}

export function StatCard({
  label,
  value,
  hint,
  tone,
  small,
}: {
  label: string;
  value: ReactNode;
  hint?: string;
  tone?: "pos" | "neg" | "";
  small?: boolean;
}) {
  return (
    <div className="card stat">
      <div className="stat-label">{label}</div>
      <div className={`stat-value ${tone ?? ""} ${small ? "small" : ""}`}>{value}</div>
      {hint ? <div className="stat-hint">{hint}</div> : null}
    </div>
  );
}

export function Badge({
  kind,
  children,
  title,
}: {
  kind: string;
  children: ReactNode;
  title?: string;
}) {
  return (
    <span className={`badge badge-${kind}`} title={title}>
      {children}
    </span>
  );
}

// Execution *mode* (does it place real trades?) — deliberately NOT the literal
// word "live", which testers read as "the agent is on/running". "live trade"
// names the trading behaviour; the run *status* (running/idle) is separate.
export function modeBadge(mode: string) {
  if (mode === "live") {
    return (
      <Badge kind="live" title="Live trading — places real on-chain trades (not a simulation)">
        live trade
      </Badge>
    );
  }
  return (
    <Badge kind="paper" title="Paper — simulated fills only; never touches the chain">
      paper
    </Badge>
  );
}

// Network (chain) badge — mainnet is real money, so it gets a loud red treatment.
export function networkBadge(network?: string | null) {
  if (!network) return null;
  return <Badge kind={network === "mainnet" ? "mainnet" : "muted"}>{network}</Badge>;
}

// Run *status* (is it active right now?) — independent of whether it trades for
// real. "running" = evaluating; "idle" = a continuous agent up but between wakes;
// "ongoing" = a launched agent/job still alive (covers both running and idle, so
// the fleet view can show live agents whose per-wake runs have all finalized).
export function statusBadge(status: string) {
  if (status === "ongoing") {
    return (
      <Badge kind="ongoing" title="Agent is still alive (running or sleeping between wakes)">
        <span className="live-dot ongoing" /> ongoing
      </Badge>
    );
  }
  if (status === "running") {
    return (
      <Badge kind="running" title="Currently evaluating (this is activity, not the trading mode)">
        <span className="live-dot" /> running
      </Badge>
    );
  }
  if (status === "idle") {
    return (
      <Badge kind="idle" title="Up but sleeping between wakes (continuous agent)">
        <span className="live-dot idle" /> idle
      </Badge>
    );
  }
  if (status === "stopping") {
    return (
      <Badge kind="idle" title="Stop requested — finishing the current step, then exiting">
        stopping…
      </Badge>
    );
  }
  if (status === "stopped") {
    return (
      <Badge kind="muted" title="Stopped by user">
        stopped
      </Badge>
    );
  }
  const kind =
    status === "completed"
      ? "ok"
      : status === "failed" || status === "error"
        ? "fail"
        : "muted";
  return <Badge kind={kind}>{status}</Badge>;
}
