import { useEffect, useState } from "react";
import type { ReactNode } from "react";
import { api } from "./api";
import { CredentialSetup } from "./CredentialSetup";
import { ThemeToggle } from "./components/ThemeToggle";
import type { PreflightResult } from "./types";

/**
 * Launch gate: before the dashboard becomes usable, run a read-only credential check for the
 * active network (testnet creds on testnet, mainnet creds on mainnet). On a missing/bad key we
 * no longer dead-end the user — we show the in-place Credential Setup wizard so they can enter
 * their keys right here, then re-run preflight and unblock. "Close dashboard" remains only as a
 * secondary escape hatch.
 *
 * We block (show setup) ONLY on "invalid"/"not_configured". "unreachable" (couldn't reach the
 * Delphi API) and any error talking to our own API fail OPEN — a network blip must not lock you
 * out.
 */
type Phase =
  | { kind: "checking" }
  | { kind: "ok" }
  | { kind: "blocked"; result: PreflightResult }
  | { kind: "closed" };

export function LaunchGate({ children }: { children: ReactNode }) {
  const [phase, setPhase] = useState<Phase>({ kind: "checking" });

  // Resolve a preflight result into a phase. Returns true when the gate is open (ok).
  function applyPreflight(r: PreflightResult): boolean {
    if (r.status === "invalid" || r.status === "not_configured") {
      setPhase({ kind: "blocked", result: r });
      return false;
    }
    setPhase({ kind: "ok" }); // "ok" or "unreachable" → let the user in
    return true;
  }

  useEffect(() => {
    let alive = true;
    api
      .preflight()
      .then((r) => alive && applyPreflight(r))
      .catch(() => alive && setPhase({ kind: "ok" })); // can't reach our own API → don't lock out
    return () => {
      alive = false;
    };
  }, []);

  if (phase.kind === "checking") return <GateSplash />;
  if (phase.kind === "closed") return <ClosedScreen />;
  if (phase.kind === "blocked") {
    return (
      <SetupGate
        result={phase.result}
        onSaved={() => {
          // Re-validate with the freshly-entered creds; unblock on success.
          api.preflight().then(applyPreflight).catch(() => setPhase({ kind: "ok" }));
        }}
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
      <div className="muted">Reload the page to set up your credentials and continue.</div>
    </div>
  );
}

function SetupGate({
  result,
  onSaved,
  onClose,
}: {
  result: PreflightResult;
  onSaved: () => void;
  onClose: () => void;
}) {
  const headline =
    result.status === "not_configured"
      ? "Let's set up your credentials"
      : "Your credentials were rejected";
  return (
    <div className="gate-screen">
      <div style={{ position: "fixed", top: 16, right: 16, zIndex: 201 }}>
        <ThemeToggle />
      </div>
      <div style={{ width: "100%", maxWidth: 560 }}>
        <img
          src="/favicon.ico"
          alt="Gensyn"
          width={44}
          height={44}
          style={{ display: "block", margin: "0 auto 10px" }}
        />
        <div className="gate-brand" style={{ marginBottom: 4 }}>{headline}</div>
        <p className="muted" style={{ marginBottom: 12 }}>
          {result.status === "not_configured"
            ? "Set up testnet and/or mainnet below to start using the dashboard."
            : result.detail}
        </p>
        <CredentialSetup initialNetwork={result.network} onSaved={onSaved} />
        <div className="toolbar" style={{ marginTop: 10 }}>
          <span className="spacer" />
          <button type="button" className="btn" onClick={onClose}>
            Close dashboard instead
          </button>
        </div>
      </div>
    </div>
  );
}
