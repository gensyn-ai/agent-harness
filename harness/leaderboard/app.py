from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from harness.api.deps import build_settings
from harness.api.routers import read
from harness.leaderboard import router as leaderboard_router

"""
The PUBLIC leaderboard app — read-only BY CONSTRUCTION.

It mounts ONLY the read + leaderboard routers. The control / live / sidecar / guide
routers are NEVER mounted here, so every privileged path is a real 404 — there is no
PUBLIC_READONLY flag to forget and the internal dashboard app is untouched. Serves the
SEPARATE Vite app from services/leaderboard-ui/dist.
"""

API_VERSION = "0.1.0"


def _default_dist_dir() -> Optional[str]:
    # harness/leaderboard/app.py -> parents[2] is the repo root.
    candidate = Path(__file__).resolve().parents[2] / "services" / "leaderboard-ui" / "dist"
    return str(candidate) if candidate.is_dir() else None


def create_public_app(
    *,
    db_path: str = "./data/leaderboard.db",
    cors_origins: Optional[list[str]] = None,
    dist_dir: Optional[str] = None,
) -> FastAPI:
    settings = build_settings(
        db_path=db_path,
        configs_dir="",                      # the public app has no config library
        cors_origins=cors_origins,
        dist_dir=dist_dir if dist_dir is not None else _default_dist_dir(),
    )

    app = FastAPI(title="Gensyn Delphi Leaderboard", version=API_VERSION)
    app.state.settings = settings

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET"],               # read-only surface
        allow_headers=["*"],
    )

    # ONLY read + leaderboard. No control/live/sidecar/guide => those paths 404.
    app.include_router(read.router, prefix="/api")
    app.include_router(leaderboard_router.router, prefix="/api")

    _mount_frontend(app, settings.dist_dir)
    return app


def _mount_frontend(app: FastAPI, dist_dir: Optional[str]) -> None:
    if not dist_dir:
        return
    dist = Path(dist_dir)
    index = dist / "index.html"
    if not index.is_file():
        return

    assets = dist / "assets"
    if assets.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets)), name="assets")

    @app.get("/", include_in_schema=False)
    def _spa_root() -> FileResponse:
        return FileResponse(str(index))

    @app.get("/{full_path:path}", include_in_schema=False)
    def _spa_fallback(full_path: str) -> FileResponse:
        # Keep /api and /assets as real 404s (JSON), never the SPA shell.
        if full_path == "api" or full_path.startswith(("api/", "assets/")):
            raise HTTPException(status_code=404, detail="Not Found")
        candidate = dist / full_path
        if full_path and candidate.is_file():
            return FileResponse(str(candidate))
        return FileResponse(str(index))
