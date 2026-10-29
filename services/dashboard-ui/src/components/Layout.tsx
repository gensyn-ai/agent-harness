import { useEffect, useState } from "react";
import { Link, NavLink, Outlet } from "react-router-dom";
import { api } from "../api";
import { useAsync } from "../hooks";
import { GuideChat } from "./GuideChat";

const linkClass = ({ isActive }: { isActive: boolean }) => (isActive ? "active" : "");

type Theme = "dark" | "light";

// Always-visible liveness signal: a continuous agent reads "running" while it's
// evaluating and "idle" while sleeping between wakes — so it never looks dead.
function RunningIndicator() {
  const jobs = useAsync(() => api.jobs(), [], 4000, "jobs");
  const watch = useAsync(() => api.watchStatus(), [], 6000, "watch:status");
  const js = jobs.data ?? [];
  const running = js.filter((j) => j.status === "running").length;
  const idle = js.filter((j) => j.status === "idle").length + (watch.data?.running ? 1 : 0);
  if (!running && !idle) return null;
  return (
    <Link to="/live" className="status-pills" title="Agents currently up (running or idle) — open Live">
      {running ? (
        <span className="status-pill run">
          <span className="live-dot" />
          {running} running
        </span>
      ) : null}
      {idle ? (
        <span className="status-pill idle">
          <span className="live-dot idle" />
          {idle} idle
        </span>
      ) : null}
    </Link>
  );
}

function readTheme(): Theme {
  const t = document.documentElement.getAttribute("data-theme");
  return t === "light" ? "light" : "dark";
}

export function Layout() {
  const [theme, setTheme] = useState<Theme>(readTheme);
  // The brand chip mirrors the chain the sidecar is actually on (red on mainnet).
  const nets = useAsync(() => api.sidecarNetworks(), [], 8000, "sidecar:networks");
  const net = nets.data?.current_network ?? null;

  useEffect(() => {
    document.documentElement.setAttribute("data-theme", theme);
    try {
      localStorage.setItem("dashboardTheme", theme);
    } catch {
      /* ignore */
    }
  }, [theme]);

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          Delphi Agent Dashboard{" "}
          <span className={`brand-net ${net === "mainnet" ? "brand-net-mainnet" : ""}`}>
            {net ?? "—"}
          </span>
        </div>
        <nav className="nav">
          <NavLink to="/" end className={linkClass}>
            Fleet
          </NavLink>
          <NavLink to="/live" className={linkClass}>
            Live
          </NavLink>
          <NavLink to="/configure" className={linkClass}>
            Configure &amp; Launch
          </NavLink>
          <NavLink to="/library" className={linkClass}>
            Library
          </NavLink>
          <NavLink to="/history" className={linkClass}>
            History
          </NavLink>
          <NavLink to="/credentials" className={linkClass}>
            Credentials
          </NavLink>
        </nav>
        <RunningIndicator />
        <button
          type="button"
          className="theme-toggle"
          onClick={() => setTheme((t) => (t === "dark" ? "light" : "dark"))}
          title="Toggle light / dark"
        >
          {theme === "dark" ? "◐ Light" : "◑ Dark"}
        </button>
      </header>
      <main className="content">
        <Outlet />
      </main>
      <GuideChat />
    </div>
  );
}
