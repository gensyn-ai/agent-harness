import os
from dataclasses import dataclass
from typing import Iterator, Optional

from fastapi import Depends, Header, HTTPException, Request

from harness.delphi.client import default_base_url
from harness.store.repository import Repository

"""
Shared dependencies + settings for the dashboard API.
"""


@dataclass
class Settings:
    db_path: str
    configs_dir: str          # where the UI config library is saved (and a default fleet dir)
    sidecar_base_url: str
    auth_token: Optional[str]  # if set, write endpoints require X-Dashboard-Token
    cors_origins: list[str]
    dist_dir: Optional[str]    # built SPA to serve (None / missing -> dev uses Vite proxy)


def get_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_repo(settings: Settings = Depends(get_settings)) -> Iterator[Repository]:
    repo = Repository.from_sqlite(settings.db_path)  # creates an empty schema if missing
    try:
        yield repo
    finally:
        repo.engine.dispose()


def require_auth(
    settings: Settings = Depends(get_settings),
    x_dashboard_token: Optional[str] = Header(default=None),
) -> None:
    """Guard write endpoints. No-op when no token is configured (localhost default)."""
    if settings.auth_token and x_dashboard_token != settings.auth_token:
        raise HTTPException(status_code=401, detail="invalid or missing X-Dashboard-Token")


def build_settings(
    *,
    db_path: str,
    configs_dir: str,
    sidecar_base_url: Optional[str] = None,
    auth_token: Optional[str] = None,
    cors_origins: Optional[list[str]] = None,
    dist_dir: Optional[str] = None,
) -> Settings:
    default_origins = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]
    return Settings(
        db_path=db_path,
        configs_dir=configs_dir,
        sidecar_base_url=sidecar_base_url or default_base_url(),
        auth_token=auth_token if auth_token is not None else os.environ.get("DASHBOARD_TOKEN"),
        cors_origins=cors_origins or default_origins,
        dist_dir=dist_dir,
    )


def get_llm_client():  # -> LLMClient (annotated loosely to avoid importing the protocol here)
    """Construct the guide assistant's LLM client. Returns 503 (not 500) when no API key is
    configured, so the *optional* guide degrades gracefully in deployments that don't set
    OPENROUTER_API_KEY — the rest of the dashboard is unaffected."""
    try:
        from harness.llm.openrouter_client import OpenRouterClient

        return OpenRouterClient(pin_provider=False)  # raises RuntimeError if OPENROUTER_API_KEY is unset
    except RuntimeError as e:
        raise HTTPException(status_code=503, detail=str(e))
