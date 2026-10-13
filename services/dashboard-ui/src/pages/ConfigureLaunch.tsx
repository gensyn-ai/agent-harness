import { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { ApiError, api, getToken, setToken } from "../api";
import { ErrorBox } from "../components/common";
import { useArchetypeEditor } from "./ArchetypeForm";
import { useAsync } from "../hooks";
import type { ValidateResponse } from "../types";
import { DEFAULTS, STEPS, buildConfig, formFromConfig, stepIssues, type FormState } from "./configure/form";
import { Stepper } from "./configure/Stepper";
import {
  AgentStep,
  MarketsStep,
  ModelStep,
  NetworkStep,
  ReviewStep,
  RulesStep,
  ScheduleStep,
} from "./configure/steps";

// A launch hands the page over to /live, so the "you already launched this exact config"
// guard has to outlive the unmount — keep the signature for the browser session.
const LAUNCHED_SIG_KEY = "configure:lastLaunchedConfig";

function readLaunchedSig(): string | null {
  try {
    return sessionStorage.getItem(LAUNCHED_SIG_KEY);
  } catch {
    return null;
  }
}

function writeLaunchedSig(sig: string) {
  try {
    sessionStorage.setItem(LAUNCHED_SIG_KEY, sig);
  } catch {
    /* ignore */
  }
}

function errStr(e: unknown): string {
  if (e instanceof ApiError) {
    const d = e.detail;
    if (Array.isArray(d)) {
      return d
        .map((x) =>
          x && typeof x === "object" && "msg" in x
            ? `${(x as { loc?: string }).loc ?? ""} ${(x as { msg?: string }).msg ?? ""}`.trim()
            : String(x),
        )
        .join("; ");
    }
    return typeof d === "string" ? d : e.message;
  }
  return e instanceof Error ? e.message : String(e);
}

const REVIEW = STEPS.length - 1;

export function ConfigureLaunch() {
  const navigate = useNavigate();
  const archetypes = useAsync(() => api.archetypes(), [], undefined, "archetypes");
  const [f, setF] = useState<FormState>(DEFAULTS);
  const archetypeEditor = useArchetypeEditor({
    selected: f.archetype,
    custom: archetypes.data?.custom?.includes(f.archetype) ?? false,
    onSaved: (name, edge) => {
      set("archetype", name);
      set("edgeThreshold", edge);
      archetypes.reload();
    },
    onDeleted: () => {
      set("archetype", "base");
      set("edgeThreshold", archetypes.data?.edge_defaults?.base ?? 0.03);
      archetypes.reload();
    },
  });
  const [validation, setValidation] = useState<ValidateResponse | null>(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [token, setTok] = useState(getToken());
  const networks = useAsync(() => api.sidecarNetworks(), [], undefined, "sidecar:networks");
  const mainnetConfigured = networks.data?.mainnet_configured ?? false;
  const mainnetAllowed = networks.data?.mainnet_allowed ?? false;
  // Enabled until we positively learn it's unconfigured (don't disable the safe default on load).
  const testnetConfigured = networks.data?.testnet_configured ?? true;
  // The chain the sidecar is actually on (null when it's down). A run whose `network` disagrees
  // is rejected at launch (NetworkMismatchError) — one sidecar speaks one chain — so when the
  // sidecar is up we LOCK the selector to it rather than let the operator build a config that
  // can't run. With the sidecar down we fall back to creds-based enabling (build offline).
  const currentNetwork = networks.data?.current_network ?? null;
  const testnetSelectable = testnetConfigured && (!currentNetwork || currentNetwork === "testnet");
  const mainnetSelectable = mainnetConfigured && (!currentNetwork || currentNetwork === "mainnet");
  const isMainnetLive = f.network === "mainnet" && f.mode === "live";
  const [confirmText, setConfirmText] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [lastLaunched, setLastLaunched] = useState<string | null>(readLaunchedSig);
  const [relaunching, setRelaunching] = useState(false);
  // Edit-from-library: ?load=<name>&dir=<dir> prefills the form. ?step=<n> keeps the section.
  const [params, setParams] = useSearchParams();
  const loadName = params.get("load");
  const loadDir = params.get("dir") ?? undefined;
  const rawStep = Number(params.get("step") ?? 1) - 1;
  const step = Number.isInteger(rawStep) ? Math.min(Math.max(rawStep, 0), REVIEW) : 0;
  const [loaded, setLoaded] = useState(false);

  function goTo(i: number) {
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        next.set("step", String(i + 1));
        return next;
      },
      { replace: false },
    );
    window.scrollTo({ top: 0 });
  }

  useEffect(() => {
    if (!loadName) return;
    api.libraryItem(loadName, loadDir).then(
      (d) => {
        setF(formFromConfig(d.config));
        setLoaded(true);
        setMsg(`Loaded "${loadName}" for editing — change and Save to library to overwrite.`);
      },
      (e) => setErr(errStr(e)),
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loadName, loadDir]);

  // With only mainnet configured, default the picker to mainnet (testnet is disabled) so the
  // form isn't pre-set to a network the operator can't run. Skip when editing a saved config;
  // the functional update leaves a non-testnet selection (incl. a later manual one) untouched.
  useEffect(() => {
    if (loadName || !networks.data) return;
    if (!networks.data.testnet_configured && networks.data.mainnet_configured) {
      setF((p) => (p.network === "testnet" ? { ...p, network: "mainnet" } : p));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loadName, networks.data?.testnet_configured, networks.data?.mainnet_configured]);

  // When the sidecar is up, pin the network to the chain it's actually on — even a loaded saved
  // config must match the running sidecar to launch, so the selector shouldn't sit on the other
  // chain. (Takes precedence over the only-mainnet default above; both no-op once they agree.)
  useEffect(() => {
    if (!currentNetwork) return;
    setF((p) => (p.network === currentNetwork ? p : { ...p, network: currentNetwork }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [currentNetwork]);

  function set<K extends keyof FormState>(k: K, v: FormState[K]) {
    setF((p) => ({ ...p, [k]: v }));
    setValidation(null);
  }

  const issues = stepIssues(f, validation);
  const blocking = Object.entries(issues).filter(([, v]) => v?.length);

  function flash(m: string) {
    setMsg(m);
    setErr(null);
  }
  function fail(e: unknown) {
    setErr(errStr(e));
    setMsg(null);
  }

  async function run<T>(fn: () => Promise<T>, after?: (r: T) => void) {
    setBusy(true);
    setErr(null);
    setMsg(null);
    try {
      const r = await fn();
      after?.(r);
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  }

  function doLaunch() {
    const sig = JSON.stringify(buildConfig(f));
    run(
      () => api.launchRun(buildConfig(f), f.cadence === "continuous"),
      (r) => {
        setLastLaunched(sig);
        writeLaunchedSig(sig);
        // Hand over to Live — that's where the agent now reports, and where it's stopped.
        navigate("/live", {
          state: {
            flash:
              f.cadence === "continuous"
                ? `Launched continuous agent "${f.name}" (job ${r.job_id.slice(0, 8)}…). Stop it here when you're done.`
                : `Launched run "${f.name}" (job ${r.job_id.slice(0, 8)}…).`,
          },
        });
      },
    );
  }

  // Mainnet live launches require the persisted acknowledgement AND a typed-MAINNET
  // confirmation. Everything else launches straight away — unless this exact config was
  // already launched this session, in which case confirm the duplicate first.
  function onLaunchClick() {
    if (blocking.length) {
      fail(
        `Fix the marked step${blocking.length > 1 ? "s" : ""} first: ` +
          blocking.map(([id]) => STEPS.find((s) => s.id === id)?.label).join(", ") +
          ".",
      );
      return;
    }
    if (isMainnetLive) {
      setConfirmText("");
      setConfirming(true);
      return;
    }
    // The mainnet path already gates every launch behind a typed-MAINNET confirm, so the
    // duplicate check only matters for the straight-through (testnet / paper) launches.
    if (lastLaunched !== null && lastLaunched === JSON.stringify(buildConfig(f))) {
      setRelaunching(true);
      return;
    }
    doLaunch();
  }

  const stepBody = (() => {
    switch (STEPS[step].id) {
      case "agent":
        return (
          <AgentStep
            f={f}
            set={set}
            archetypes={archetypes.data ?? null}
            editor={archetypeEditor}
          />
        );
      case "network":
        return (
          <NetworkStep
            f={f}
            set={set}
            net={{
              testnetConfigured,
              mainnetConfigured,
              testnetSelectable,
              mainnetSelectable,
              currentNetwork,
            }}
          />
        );
      case "markets":
        return <MarketsStep f={f} set={set} />;
      case "rules":
        return <RulesStep f={f} set={set} />;
      case "schedule":
        return <ScheduleStep f={f} set={set} />;
      case "model":
        return <ModelStep f={f} set={set} />;
      case "review":
        return (
          <>
            <ReviewStep
              f={f}
              issues={issues}
              archetypeSummary={archetypes.data?.summaries?.[f.archetype]}
              onEdit={(id) => goTo(STEPS.findIndex((s) => s.id === id))}
            />
            <details className="token-details">
              <summary>Server access token (only if the server requires one)</summary>
              <div className="field" style={{ maxWidth: 360 }}>
                <input
                  type="password"
                  value={token}
                  placeholder="X-Dashboard-Token"
                  onChange={(e) => {
                    setTok(e.target.value);
                    setToken(e.target.value);
                  }}
                />
              </div>
            </details>
          </>
        );
    }
  })();

  const stepIssuesHere = issues[STEPS[step].id] ?? [];

  return (
    <div>
      <h1>Configure &amp; Launch</h1>
      <p className="subtitle">
        Build an agent step by step, then review and launch it, or save it to the library. Click
        any step to jump to it.
      </p>

      <Stepper current={step} issues={issues} onSelect={goTo} />

      <div className="card step-card">
        <h2 className="step-title">
          <span className="step-title-num">
            {step + 1}/{STEPS.length}
          </span>{" "}
          {STEPS[step].label}
        </h2>
        {stepBody}
        {stepIssuesHere.length ? (
          <div className="errorbox" style={{ marginTop: 12 }}>
            {stepIssuesHere.map((m, i) => (
              <div key={i}>⚠ {m}</div>
            ))}
          </div>
        ) : null}

        {/* Sticky so the step actions (and the feedback right under them) stay in view. */}
        <div className="toolbar form-actions">
          <button className="btn" disabled={step === 0} onClick={() => goTo(step - 1)}>
            ← Back
          </button>
          <span className="spacer" />
          {step === REVIEW ? (
            <>
              <button
                className="btn"
                disabled={busy}
                title="Check this config against the schema without running anything — shows the config hash if valid, or the exact field errors if not."
                onClick={() => run(() => api.validateConfig(buildConfig(f)), setValidation)}
              >
                Validate
              </button>
              <button
                className="btn"
                disabled={busy}
                title="Validate, then save this config as a reusable YAML file in the library (configs/ui) — usable later as a fleet or re-launched."
                onClick={() =>
                  run(
                    () => api.saveConfig(f.name, buildConfig(f)),
                    (r) => flash(`Saved to ${r.path}`),
                  )
                }
              >
                Save to library
              </button>
              <button
                className={isMainnetLive ? "btn btn-danger" : "btn btn-primary"}
                disabled={busy}
                title={
                  f.cadence === "continuous"
                    ? "Start this agent continuously: it re-evaluates on a price move or the timer and keeps trading until you stop it from the Live page."
                    : "Run this agent once, end-to-end, writing a retrievable trajectory."
                }
                onClick={onLaunchClick}
              >
                {busy
                  ? "Launching…"
                  : isMainnetLive
                    ? "Launch (MAINNET, real money)"
                    : f.cadence === "continuous"
                      ? "Launch (continuous)"
                      : "Launch run"}
              </button>
            </>
          ) : (
            <button className="btn btn-primary" onClick={() => goTo(step + 1)}>
              Next: {STEPS[step + 1].label} →
            </button>
          )}
        </div>
        {msg ? (
          <div className="okbox">
            {msg}
            {loaded && step !== REVIEW ? (
              <>
                {" "}
                <button type="button" className="review-edit" onClick={() => goTo(REVIEW)}>
                  Jump to review →
                </button>
              </>
            ) : null}
          </div>
        ) : null}
        {err ? <ErrorBox message={err} /> : null}
        {isMainnetLive && !mainnetAllowed ? (
          <div className="errorbox" style={{ marginTop: 8 }}>
            ⚠ The sidecar must run with <span className="mono">ALLOW_MAINNET=1</span> or this run's
            trades will be rejected. Start it from the Live page with the network set to mainnet.
          </div>
        ) : null}
        {validation?.valid ? (
          <div className="okbox">
            Valid. config_hash <span className="mono">{validation.config_hash?.slice(0, 16)}…</span>
          </div>
        ) : null}
      </div>

      <p className="subtitle" style={{ marginTop: 16 }}>
        Want to launch several configs at once? Save them, then use the{" "}
        <Link to="/library">Library</Link> to select &amp; launch a fleet.
      </p>

      {relaunching ? (
        <div className="modal-backdrop" onClick={() => setRelaunching(false)}>
          <div className="card modal" onClick={(e) => e.stopPropagation()}>
            <h3>Launch another agent?</h3>
            <p>
              You already launched an agent with this exact configuration this session. Launching
              again starts a <b>separate</b> agent using the same config — both run concurrently.
              Edit any field if you meant to launch a different one.
            </p>
            <div className="toolbar" style={{ marginTop: 10 }}>
              <button className="btn" onClick={() => setRelaunching(false)}>
                Cancel
              </button>
              <span className="spacer" />
              <button
                className="btn btn-primary"
                disabled={busy}
                onClick={() => {
                  setRelaunching(false);
                  doLaunch();
                }}
              >
                Launch another
              </button>
            </div>
          </div>
        </div>
      ) : null}

      {confirming ? (
        <div className="modal-backdrop" onClick={() => setConfirming(false)}>
          <div className="card modal" onClick={(e) => e.stopPropagation()}>
            <h3 className="neg">⚠ Real-money mainnet trade</h3>
            <p>
              You are about to launch a <b>live</b> agent on <b>mainnet</b>. This trades{" "}
              <b>REAL money</b> — up to {f.maxTradeUsdc} USDC per trade,{" "}
              {f.maxBuys < 0 ? "unlimited" : f.maxBuys} buy(s)
              {f.maxSells < 0 ? ", unlimited sells" : `, ${f.maxSells} sell(s)`}.
            </p>
            {!mainnetAllowed ? (
              <div className="errorbox">
                Heads up: the sidecar isn't started with <span className="mono">ALLOW_MAINNET=1</span>,
                so trades will be rejected until it is.
              </div>
            ) : null}
            <p>
              Type <b>MAINNET</b> to confirm:
            </p>
            <input value={confirmText} onChange={(e) => setConfirmText(e.target.value)} autoFocus />
            <div className="toolbar" style={{ marginTop: 10 }}>
              <button className="btn" onClick={() => setConfirming(false)}>
                Cancel
              </button>
              <span className="spacer" />
              <button
                className="btn btn-danger"
                disabled={confirmText !== "MAINNET" || busy}
                onClick={() => {
                  setConfirming(false);
                  doLaunch();
                }}
              >
                Launch REAL-MONEY run
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
