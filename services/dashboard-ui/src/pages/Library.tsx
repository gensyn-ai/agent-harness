import { useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ApiError, api } from "../api";
import { ErrorBox, Loading, modeBadge, networkBadge } from "../components/common";
import { shortHash } from "../fmt";
import { useAsync } from "../hooks";
import type { LibraryListResponse, WatchStatus } from "../types";

function errStr(e: unknown): string {
  if (e instanceof ApiError) return typeof e.detail === "string" ? e.detail : e.message;
  return e instanceof Error ? e.message : String(e);
}

export function Library() {
  const navigate = useNavigate();
  const health = useAsync(() => api.health(), [], undefined, "health");
  const [dir, setDir] = useState<string>("");
  useEffect(() => {
    if (!dir && health.data?.configs_dir) setDir(health.data.configs_dir);
  }, [health.data, dir]);

  const list = useAsync<LibraryListResponse>(
    () => api.libraryList(dir || undefined),
    [dir],
    undefined,
    `library:${dir || ""}`,
  );
  const watch = useAsync<WatchStatus>(() => api.watchStatus(), [], 5000, "watch:status");

  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [live, setLive] = useState<string>(""); // fleet live trader (must be among selected)
  const [continuous, setContinuous] = useState(false); // background launch: watch vs one-shot
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  // Typed-MAINNET confirmation before launching a real-money (mainnet) live fleet.
  const [confirm, setConfirm] = useState<{ label: string; go: () => void } | null>(null);
  const [confirmText, setConfirmText] = useState("");

  const configs = list.data?.configs ?? [];
  const resolvedDir = list.data?.dir ?? dir;
  const validNames = useMemo(() => configs.filter((c) => c.valid).map((c) => c.name), [configs]);
  const selNames = Array.from(selected);
  const cfgOf = (name: string) => configs.find((c) => c.name === name);
  const isMainnet = (name: string) => !!name && cfgOf(name)?.network === "mainnet";
  // A mainnet live trader that hasn't acknowledged real money can't run (runner -> 422),
  // so block the launch up front rather than letting it error out.
  const blockedMainnet = (name: string) => isMainnet(name) && cfgOf(name)?.mainnet_ack !== true;
  // Run `go` directly, unless `liveName` is a mainnet config — then gate on typed MAINNET.
  function guardLive(liveName: string, go: () => void) {
    if (isMainnet(liveName)) {
      setConfirmText("");
      setConfirm({ label: liveName, go });
    } else {
      go();
    }
  }

  // The fleet live trader must stay within the current selection.
  useEffect(() => {
    if (live && !selected.has(live)) setLive("");
  }, [selected, live]);

  function toggle(name: string) {
    setSelected((s) => {
      const n = new Set(s);
      if (n.has(name)) n.delete(name);
      else n.add(name);
      return n;
    });
  }
  function toggleAll() {
    setSelected((s) => (s.size === validNames.length ? new Set() : new Set(validNames)));
  }

  async function run<T>(fn: () => Promise<T>, after?: (r: T) => void) {
    setBusy(true);
    setErr(null);
    setMsg(null);
    try {
      after?.(await fn());
    } catch (e) {
      setErr(errStr(e));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      <h1>Library</h1>
      <p className="subtitle">
        Saved agent configs. Select some to launch as a fleet — once in-process (Launch Fleet) or as
        a detached background daemon (one-shot, or continuous with the checkbox). Edit them back in
        the builder, or delete them.
      </p>

      <div className="toolbar">
        <div className="field" style={{ marginBottom: 0, minWidth: 280 }}>
          <label>Configs directory</label>
          <input
            value={dir}
            onChange={(e) => {
              setDir(e.target.value);
              setSelected(new Set());
            }}
          />
        </div>
        <button className="btn" disabled={busy} onClick={() => list.reload()}>
          Refresh
        </button>
      </div>

      {list.error ? <ErrorBox message={list.error} /> : null}
      {list.loading && !list.data ? <Loading what="library" /> : null}

      {list.data && configs.length === 0 ? (
        <div className="card muted">
          No saved configs in <span className="mono">{resolvedDir}</span>. Save one from{" "}
          <Link to="/configure">Configure &amp; Launch</Link>.
        </div>
      ) : null}

      {configs.length > 0 ? (
        <table>
          <thead>
            <tr>
              <th style={{ width: 28 }}>
                <input
                  type="checkbox"
                  style={{ width: "auto", boxShadow: "none" }}
                  checked={selected.size > 0 && selected.size === validNames.length}
                  onChange={toggleAll}
                  title="select all"
                />
              </th>
              <th>Name</th>
              <th>Agent</th>
              <th>Archetype</th>
              <th>Network</th>
              <th>Mode</th>
              <th>Config</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {configs.map((c) => (
              <tr key={c.path}>
                <td>
                  {c.valid ? (
                    <input
                      type="checkbox"
                      style={{ width: "auto", boxShadow: "none" }}
                      checked={selected.has(c.name)}
                      onChange={() => toggle(c.name)}
                    />
                  ) : null}
                </td>
                <td className="mono">{c.name}</td>
                <td>
                  {c.valid ? (
                    c.agent_name
                  ) : (
                    <span className="neg" title={c.error ?? ""}>
                      invalid
                    </span>
                  )}
                </td>
                <td className="muted">{c.archetype ?? "—"}</td>
                <td>{c.network ? networkBadge(c.network) : "—"}</td>
                <td>{c.mode ? modeBadge(c.mode) : "—"}</td>
                <td className="muted mono">{shortHash(c.config_hash, 10)}</td>
                <td>
                  {c.valid ? (
                    <>
                      <Link
                        to={`/configure?load=${encodeURIComponent(c.name)}&dir=${encodeURIComponent(resolvedDir)}`}
                      >
                        edit
                      </Link>
                      {" · "}
                    </>
                  ) : null}
                  <a
                    href="#"
                    onClick={(e) => {
                      e.preventDefault();
                      if (window.confirm(`Delete config "${c.name}"?`)) {
                        run(
                          () => api.libraryDelete(c.name, resolvedDir),
                          (r) => {
                            setMsg(`Deleted ${r.deleted}`);
                            setSelected(new Set());
                            list.reload();
                          },
                        );
                      }
                    }}
                  >
                    delete
                  </a>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}

      {configs.length > 0 ? (
        <div className="toolbar" style={{ marginTop: 12 }}>
          <div className="field" style={{ marginBottom: 0, minWidth: 240 }}>
            <label>Live trader (real funds)</label>
            <select
              value={live}
              disabled={selNames.length === 0}
              onChange={(e) => setLive(e.target.value)}
              title="At most one agent can trade live on the shared wallet; the rest run paper."
            >
              <option value="">none — all paper</option>
              {configs
                .filter((c) => c.valid && selected.has(c.name))
                .map((c) => (
                  <option key={c.name} value={c.name}>
                    {c.name} (live trade{c.network === "mainnet" ? " · MAINNET" : ""})
                  </option>
                ))}
            </select>
          </div>
          <label
            className="muted"
            style={{ display: "flex", alignItems: "center", gap: 6, fontSize: 13 }}
            title="Applies to the whole selected fleet. On: the background daemon keeps re-evaluating (wakes on price move / timer) until stopped. Off: it runs each agent once, then exits."
          >
            <input
              type="checkbox"
              style={{ width: "auto", boxShadow: "none" }}
              checked={continuous}
              onChange={(e) => setContinuous(e.target.checked)}
            />
            Run continuously
          </label>
          <span className="spacer" />
          <button
            className={live && isMainnet(live) ? "btn btn-danger" : "btn btn-primary"}
            disabled={busy || selNames.length === 0 || blockedMainnet(live)}
            title={
              blockedMainnet(live)
                ? "This mainnet config needs mainnet_ack: true — edit it and tick the acknowledgement."
                : "Run the checked configs in parallel, once each, in-process. The chosen live trader trades for real; everyone else paper."
            }
            onClick={() =>
              guardLive(live, () =>
                run(
                  () => api.launchBatch(resolvedDir, selNames, live || null),
                  (j) =>
                    // The fleet reports on Live from here on — follow it there.
                    navigate("/live", {
                      state: {
                        flash: `Launched ${selNames.length} config(s) (job ${j.job_id.slice(0, 8)}…).`,
                      },
                    }),
                ),
              )
            }
          >
            {busy ? "Launching…" : `Launch Fleet (${selNames.length})`}
          </button>
          <button
            className={live && isMainnet(live) ? "btn btn-danger" : "btn"}
            disabled={busy || selNames.length === 0 || blockedMainnet(live) || !!watch.data?.running}
            title={
              watch.data?.running
                ? "A background fleet is already running — stop it first."
                : blockedMainnet(live)
                  ? "This mainnet config needs mainnet_ack: true — edit it and tick the acknowledgement."
                  : continuous
                    ? "Run the checked configs continuously as a detached daemon (survives a dashboard restart) until stopped."
                    : "Run the checked configs once as a detached daemon (survives a dashboard restart), then exit."
            }
            onClick={() =>
              guardLive(live, () =>
                run(
                  () => api.launchBackground(resolvedDir, selNames, live || null, continuous),
                  () =>
                    navigate("/live", {
                      state: {
                        flash: `Background fleet started (${continuous ? "continuous" : "one-shot"}) with ${selNames.length} config(s).`,
                      },
                    }),
                ),
              )
            }
          >
            {busy ? "Launching…" : `Launch Fleet in Background (${selNames.length})`}
          </button>
          {blockedMainnet(live) ? (
            <span className="neg" style={{ fontSize: 12 }}>
              {live} needs <span className="mono">mainnet_ack</span> — edit &amp; acknowledge.
            </span>
          ) : null}
        </div>
      ) : null}

      {watch.data?.running ? (
        <div className="toolbar" style={{ marginTop: 8 }}>
          <span className="muted">
            Background fleet: running (pid {watch.data.pid})
          </span>
          <span className="spacer" />
          <button
            className="btn"
            disabled={busy}
            title="Stop the running background fleet daemon."
            onClick={() =>
              run(
                () => api.watchStop(),
                () => {
                  setMsg("Background fleet stopped.");
                  watch.reload();
                },
              )
            }
          >
            Stop background fleet
          </button>
        </div>
      ) : null}

      {msg ? <div className="okbox">{msg}</div> : null}
      {err ? <ErrorBox message={err} /> : null}

      {confirm ? (
        <div className="modal-backdrop" onClick={() => setConfirm(null)}>
          <div className="card modal" onClick={(e) => e.stopPropagation()}>
            <h3 className="neg">⚠ Real-money mainnet trade</h3>
            <p>
              <span className="mono">{confirm.label}</span> is a <b>mainnet</b> config. Launching it
              live trades <b>REAL money</b>. The config must have <span className="mono">mainnet_ack: true</span>{" "}
              and the sidecar must run with <span className="mono">ALLOW_MAINNET=1</span>, or the run
              is blocked.
            </p>
            <p>
              Type <b>MAINNET</b> to confirm:
            </p>
            <input value={confirmText} onChange={(e) => setConfirmText(e.target.value)} autoFocus />
            <div className="toolbar" style={{ marginTop: 10 }}>
              <button className="btn" onClick={() => setConfirm(null)}>
                Cancel
              </button>
              <span className="spacer" />
              <button
                className="btn btn-danger"
                disabled={confirmText !== "MAINNET"}
                onClick={() => {
                  const go = confirm.go;
                  setConfirm(null);
                  go();
                }}
              >
                Launch REAL-MONEY fleet
              </button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
