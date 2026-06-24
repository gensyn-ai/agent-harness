"""Public leaderboard bundle — detachable.

Everything net-new and SPECIFIC to the public competition site lives here: the
leaderboard aggregation, its read-only API + app, and the settle+mark daemon.

Dependency rule: this package imports core (`metrics`, `reflection`, `repository`,
`watcher`, `daemon`, `api`) but core NEVER imports `harness.leaderboard`. To detach
the public site, delete this package + `services/leaderboard-ui/` + the thin
`leaderboard-serve`/`leaderboard-daemon` registrations in `harness/cli.py`.
"""
