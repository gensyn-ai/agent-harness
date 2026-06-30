import { api } from "./api";
import { CredentialSetup } from "./CredentialSetup";
import { Leaderboard } from "./Leaderboard";
import { RosterBuilder } from "./RosterBuilder";
import { ThemeToggle } from "./components/ThemeToggle";
import { useAsync } from "./hooks";

/**
 * Decides what a local user sees when they open the leaderboard "organically":
 *
 *   roster already launched   -> the Leaderboard (skip setup)
 *   no credentials            -> the CredentialSetup wizard
 *   creds, but no roster       -> the RosterBuilder
 *   status errors / no route   -> the Leaderboard (no control surface — just show the board)
 *
 * The single source of truth is GET /api/competition/status; saving creds / launching a roster
 * reloads it and advances the gate.
 */
export function SetupGate() {
  const status = useAsync(() => api.competitionStatus(), []);

  // No control surface (status route missing) or a transient error -> just show the board.
  if (status.error) return <Leaderboard />;
  if (status.loading && !status.data) {
    return (
      <div className="page">
        <div className="muted pad">Loading…</div>
      </div>
    );
  }

  const s = status.data;
  if (!s || s.roster_exists) return <Leaderboard />;

  const showCreds = !s.credentials_configured;

  return (
    <div className="page">
      <header className="topbar">
        <div className="topbar-row">
          <div className="brand">
            <span className="brand-mark">◆</span>
            <span>Gensyn Delphi — Set up your competition</span>
          </div>
          <ThemeToggle />
        </div>
        <div className="brand-sub muted small">
          {showCreds ? "Step 1 of 2 · credentials" : "Step 2 of 2 · pick your agents"}
        </div>
      </header>

      <div className="setup-center">
        {showCreds ? (
          <CredentialSetup onSaved={status.reload} />
        ) : (
          <RosterBuilder onLaunched={status.reload} />
        )}
      </div>

      <footer className="pagefoot muted small">
        Runs locally · agents trade in the background once launched
      </footer>
    </div>
  );
}
