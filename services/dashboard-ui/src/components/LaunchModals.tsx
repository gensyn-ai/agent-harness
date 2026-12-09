import { useState } from "react";
import type { ReactNode } from "react";
import type { CostEstimate } from "../types";

/** The "Launched …" message the Live page shows after a launch. */
export function launchFlash(name: string, continuous: boolean, jobId: string): string {
  return continuous
    ? `Launched continuous agent "${name}" (job ${jobId.slice(0, 8)}…). Stop it here when you're done.`
    : `Launched run "${name}" (job ${jobId.slice(0, 8)}…).`;
}

/** Confirm starting a second agent under a name that is already running. */
export function DuplicateLaunchModal({
  name,
  busy,
  onCancel,
  onConfirm,
  hint = "Change the name if you meant to launch a different one.",
}: {
  name: string;
  busy: boolean;
  onCancel: () => void;
  onConfirm: () => void;
  hint?: string;
}) {
  return (
    <div className="modal-backdrop" onClick={onCancel}>
      <div className="card modal" onClick={(e) => e.stopPropagation()}>
        <h3>Launch another agent?</h3>
        <p>
          An agent named <b>{name}</b> is already running. Launching again starts a{" "}
          <b>separate</b> agent under the same name — both run concurrently. {hint}
        </p>
        <div className="toolbar" style={{ marginTop: 10 }}>
          <button className="btn" onClick={onCancel}>
            Cancel
          </button>
          <span className="spacer" />
          <button className="btn btn-primary" disabled={busy} onClick={onConfirm}>
            Launch another
          </button>
        </div>
      </div>
    </div>
  );
}

/** Confirm a dangerous action by typing `word`; the confirm button stays disabled until then. */
export function TypedConfirmModal({
  title,
  word,
  confirmLabel,
  busy,
  onCancel,
  onConfirm,
  children,
}: {
  title: string;
  word: string;
  confirmLabel: string;
  busy: boolean;
  onCancel: () => void;
  onConfirm: () => void;
  children: ReactNode;
}) {
  const [confirmText, setConfirmText] = useState("");
  return (
    <div className="modal-backdrop" onClick={onCancel}>
      <div className="card modal" onClick={(e) => e.stopPropagation()}>
        <h3 className="neg">{title}</h3>
        {children}
        <p>
          Type <b>{word}</b> to confirm:
        </p>
        <input value={confirmText} onChange={(e) => setConfirmText(e.target.value)} autoFocus />
        <div className="toolbar" style={{ marginTop: 10 }}>
          <button className="btn" onClick={onCancel}>
            Cancel
          </button>
          <span className="spacer" />
          <button
            className="btn btn-danger"
            disabled={confirmText !== word || busy}
            onClick={onConfirm}
          >
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}

/** Typed-MAINNET confirmation for a live mainnet launch. */
export function MainnetConfirmModal({
  maxTradeUsdc,
  maxBuys,
  maxSells,
  mainnetAllowed,
  busy,
  onCancel,
  onConfirm,
}: {
  maxTradeUsdc: number;
  maxBuys: number;
  maxSells: number;
  mainnetAllowed: boolean;
  busy: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  return (
    <TypedConfirmModal
      title="⚠ Real-money mainnet trade"
      word="MAINNET"
      confirmLabel="Launch REAL-MONEY run"
      busy={busy}
      onCancel={onCancel}
      onConfirm={onConfirm}
    >
      <p>
        You are about to launch a <b>live</b> agent on <b>mainnet</b>. This trades{" "}
        <b>REAL money</b> — up to {maxTradeUsdc} USDC per trade,{" "}
        {maxBuys < 0 ? "unlimited" : maxBuys} buy(s)
        {maxSells < 0 ? ", unlimited sells" : `, ${maxSells} sell(s)`}.
      </p>
      {!mainnetAllowed ? (
        <div className="errorbox">
          Heads up: the sidecar isn't started with <span className="mono">ALLOW_MAINNET=1</span>,
          so trades will be rejected until it is.
        </div>
      ) : null}
    </TypedConfirmModal>
  );
}

/** Typed-SPEND confirmation for a launch whose worst-case model spend is above the
 *  server's threshold (#108). */
export function SpendConfirmModal({
  estimate,
  busy,
  onCancel,
  onConfirm,
}: {
  estimate: CostEstimate;
  busy: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  return (
    <TypedConfirmModal
      title="This launch can spend a lot on model calls"
      word="SPEND"
      confirmLabel="Launch anyway"
      busy={busy}
      onCancel={onCancel}
      onConfirm={onConfirm}
    >
      <p>
        With these settings the agent can spend up to{" "}
        <b>${estimate.worst_case_usd.toFixed(2)}</b> on model calls before its caps stop it
        (expected: about ${estimate.expected_usd.toFixed(2)}). Launches above $
        {estimate.confirm_threshold_usd.toFixed(0)} need this confirmation.
      </p>
      {estimate.warnings.map((w, i) => (
        <div key={i} className="cost-estimate-warning">
          ⚠ {w}
        </div>
      ))}
      <p className="muted">{estimate.advice}</p>
    </TypedConfirmModal>
  );
}
