import { useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { api } from "./api";
import type { PreflightResult } from "./types";

/**
 * Launch gate: before the dashboard becomes usable, run a read-only credential check
 * for the active network (testnet creds on testnet, mainnet creds on mainnet). On a
 * definitively bad/missing key, block the whole dashboard with a modal telling the user
 * to fix their .env and relaunch. Closing the modal closes the dashboard (best-effort
 * window.close + a terminal locked screen).
 *
 * We hard-block ONLY on "invalid"/"not_configured". "unreachable" (couldn't reach the
 * Delphi API) and any error talking to our own API fail OPEN — a network blip must not
 * lock you out with no way back in (there is intentionally no Retry).
 */
type Phase =
  | { kind: "checking" }
  | { kind: "ok" }
  | { kind: "blocked"; result: PreflightResult }
  | { kind: "closed" };

export function LaunchGate({ children }: { children: ReactNode }) {
  const [phase, setPhase] = useState<Phase>({ kind: "checking" });

  useEffect(() => {
    let alive = true;
    api
      .preflight()
      .then((r) => {
        if (!alive) return;
        if (r.status === "invalid" || r.status === "not_configured") {
          setPhase({ kind: "blocked", result: r });
        } else {
          setPhase({ kind: "ok" }); // "ok" or "unreachable" → let the user in
        }
      })
      .catch(() => {
        if (alive) setPhase({ kind: "ok" }); // can't reach our own API → don't lock out
      });
    return () => {
      alive = false;
    };
  }, []);

  if (phase.kind === "checking") return <GateSplash />;
  if (phase.kind === "closed") return <ClosedScreen />;
  if (phase.kind === "blocked") {
    return (
      <BlockedModal
        result={phase.result}
        onClose={() => {
          setPhase({ kind: "closed" });
          try {
            window.close(); // best-effort; browsers block this for non-script-opened tabs
          } catch {
            /* ignore */
          }
        }}
      />
    );
  }
  return <>{children}</>;
}

function GateSplash() {
  return (
    <div className="gate-screen">
      <div className="gate-brand">Delphi Agent Dashboard</div>
      <div className="muted">Verifying credentials…</div>
    </div>
  );
}

function ClosedScreen() {
  return (
    <div className="gate-screen">
      <div className="gate-brand">Dashboard closed</div>
      <div className="muted">Update your .env and relaunch the dashboard.</div>
    </div>
  );
}

function BlockedModal({ result, onClose }: { result: PreflightResult; onClose: () => void }) {
  const closeRef = useRef<HTMLButtonElement>(null);
  const mainnet = result.network === "mainnet";

  useEffect(() => {
    closeRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const headline =
    result.status === "not_configured"
      ? "No credentials configured"
      : "Invalid credentials";
  const body =
    result.status === "not_configured"
      ? `No Delphi API access key is set for ${result.network}. Add it to your .env and relaunch.`
      : `The ${result.network} credentials were rejected. Please update your .env and relaunch.`;

  return (
    <div className="gate-screen">
      <div className="modal-backdrop">
        <div
          className={`card modal gate-modal ${mainnet ? "gate-modal-mainnet" : ""}`}
          role="alertdialog"
          aria-modal="true"
          aria-labelledby="gate-title"
          aria-describedby="gate-body"
        >
          <div className="gate-modal-head" id="gate-title">
            <span aria-hidden="true">⛔</span> {headline}
            <span className={`badge badge-${mainnet ? "mainnet" : "muted"}`}>{result.network}</span>
          </div>
          <p id="gate-body" className="gate-modal-body">
            {body}
          </p>
          <p className="muted gate-modal-detail">{result.detail}</p>
          <div className="gate-modal-actions">
            <button ref={closeRef} type="button" className="btn btn-danger" onClick={onClose}>
              Close dashboard
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
