import json
import os
from typing import Any

import httpx
import openai
from openai import OpenAI

from harness.llm.base import CompletionResult, LLMAuthError, LLMError, LLMRateLimitError

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"

# Retries for transient upstream failures (429/5xx/timeout).
DEFAULT_MAX_RETRIES = 5

WEB_SEARCH_MAX_RESULTS = 5
WEB_SEARCH_MAX_TOTAL_RESULTS = 10


def _resolve_max_retries(override: "int | None") -> int:
    if override is not None:
        return override
    raw = os.environ.get("OPENROUTER_MAX_RETRIES")
    if raw is None:
        return DEFAULT_MAX_RETRIES
    try:
        return max(0, int(raw))
    except ValueError:
        return DEFAULT_MAX_RETRIES


def _is_tool_unsupported(e: Exception) -> bool:
    """Did the model reject tool use? OpenRouter answers 404 ("No endpoints found that
    support tool use") — or, for some providers, a 400 mentioning tools. Treated as a
    capability gap we fail open on, not a hard error."""
    if isinstance(e, openai.NotFoundError):
        return True
    return "tool" in str(e).lower()


def _extract_citations(message: Any) -> list[dict[str, str]]:
    """Pull web-search sources (url + title) off an OpenRouter assistant message. Citations
    arrive as `annotations`, which the typed SDK message doesn't always expose, so read them
    via model_dump() with a getattr fallback."""
    try:
        annotations = message.model_dump().get("annotations")
    except AttributeError:
        annotations = getattr(message, "annotations", None)
    out: list[dict[str, str]] = []
    for a in annotations or []:
        if not isinstance(a, dict):
            continue
        cite = a.get("url_citation") or {}
        url = cite.get("url") or a.get("url")
        if not url:
            continue
        out.append({"url": url, "title": cite.get("title") or a.get("title") or ""})
    return out


def check_openrouter_key(
    api_key: str, *, base_url: str = OPENROUTER_BASE_URL, timeout: float = 8.0
) -> tuple[str, str]:
    """Read-only auth check for an OpenRouter API key — the LLM-side analogue of the Delphi
    preflight probe. `GET /key` returns the key's own metadata (200) or 401/403 if it's bad,
    so it validates the key without spending tokens. Returns (status, detail) where status is
    "ok" | "invalid" | "unreachable"."""
    url = base_url.rstrip("/") + "/key"
    try:
        resp = httpx.get(url, headers={"Authorization": f"Bearer {api_key}"}, timeout=timeout)
    except httpx.HTTPError as e:
        # Couldn't reach OpenRouter — can't conclude the key is bad. Fail open upstream.
        return ("unreachable", f"could not reach OpenRouter: {e}")
    if resp.status_code in (401, 403):
        return ("invalid", f"OpenRouter rejected the key ({resp.status_code})")
    if resp.status_code >= 400:
        return ("unreachable", f"OpenRouter returned {resp.status_code}")
    return ("ok", "OpenRouter accepted the key")


class OpenRouterClient:
    def __init__(
        self,
        api_key_env: str = "OPENROUTER_API_KEY",
        *,
        pin_provider: bool = True,
        base_url: str = OPENROUTER_BASE_URL,
        max_retries: "int | None" = None,
    ):
        api_key = os.environ.get(api_key_env)
        if not api_key:
            raise RuntimeError(
                f"Missing LLM API key: environment variable {api_key_env} is not set."
            )
        self._client = OpenAI(
            api_key=api_key, base_url=base_url, max_retries=_resolve_max_retries(max_retries)
        )
        self._pin_provider = pin_provider

    def complete(
        self,
        system: str,
        user: str,
        *,
        model_identifier: str,
        temperature: float = 0.2,
        max_tokens: int = 1500,
        web_search: bool = False,
        web_search_max_results: int | None = None,
        web_search_max_total_results: int | None = None,
    ) -> CompletionResult:
        base_extra: dict[str, Any] = {}
        if self._pin_provider:
            # Pin to the model slug's provider (e.g. anthropic/… → anthropic).
            # allow_fallbacks=false alone can yield "No endpoints found" when OR
            # has many hosts; `only` keeps BYOK on that provider and blocks
            # silent cross-provider fallback.
            slug = model_identifier.split("/", 1)[0].strip()
            if slug:
                base_extra["provider"] = {"only": [slug], "allow_fallbacks": False}
            else:
                base_extra["provider"] = {"allow_fallbacks": False}

        # Per-request overrides from HarnessConfig; fall back to the module defaults.
        max_results = (
            WEB_SEARCH_MAX_RESULTS
            if web_search_max_results is None
            else max(1, min(25, int(web_search_max_results)))
        )
        max_total = (
            WEB_SEARCH_MAX_TOTAL_RESULTS
            if web_search_max_total_results is None
            else max(1, min(100, int(web_search_max_total_results)))
        )
        # A total below per-search is useless; bump so one search can fill its quota.
        max_total = max(max_total, max_results)

        def create(with_tools: bool):
            extra_body = dict(base_extra)
            if with_tools:
                # OpenRouter server tool: OpenRouter runs the search itself within this one
                # request and the MODEL decides whether to call it (0..N times). Cap results per
                # search AND cumulatively across the whole request, so an eager searcher can't
                # balloon the prompt (and the bill) — see the WEB_SEARCH_* constants above.
                extra_body["tools"] = [
                    {
                        "type": "openrouter:web_search",
                        "parameters": {
                            "max_results": max_results,
                            "max_total_results": max_total,
                        },
                    }
                ]
            return self._client.chat.completions.create(
                model=model_identifier,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                temperature=temperature,
                max_tokens=max_tokens,
                extra_body=extra_body or None,
            )

        web_search_unsupported = False
        # One extra attempt when the upstream body isn't valid JSON (blank/truncated gateway
        # responses). The SDK can raise json.JSONDecodeError directly — it is NOT an APIError.
        for attempt in range(2):
            try:
                try:
                    resp = create(with_tools=web_search)
                except (openai.NotFoundError, openai.BadRequestError) as e:
                    # A model that can't use tools shouldn't fail the whole run: retry once
                    # without web search and record that it was unavailable.
                    if not web_search or not _is_tool_unsupported(e):
                        raise
                    web_search_unsupported = True
                    resp = create(with_tools=False)
                choice = resp.choices[0]
                # For reasoning models, the final answer is in `.message.content`
                text = choice.message.content or ""
                usage = resp.usage.model_dump() if resp.usage else {}
                citations = _extract_citations(choice.message)
                break
            except openai.AuthenticationError as e:
                raise LLMAuthError(str(e)) from e
            except openai.RateLimitError as e:
                # 429 — survived the SDK's retries/backoff, so the throttle is sustained.
                # A distinct type lets continuous agents treat it as a transient skipped wake.
                raise LLMRateLimitError(str(e)) from e
            except json.JSONDecodeError as e:
                if attempt == 0:
                    continue
                raise LLMError(
                    f"OpenRouter returned a non-JSON response body: {e}"
                ) from e
            except (openai.APIError, httpx.HTTPError) as e:
                # Upstream 5xx, timeout, connection error — transient/retryable.
                raise LLMError(str(e)) from e
            except (IndexError, AttributeError) as e:
                # Empty `choices` or a malformed message object — a bad response, not a crash.
                raise LLMError(f"malformed LLM response: {e}") from e
        # Citations + the unsupported flag ride the usage dict into Step.llm_usage_json
        # (free-form JSON), so web research is auditable in the trajectory without a migration.
        if citations:
            usage["web_citations"] = citations
        if web_search_unsupported:
            usage["web_search_unsupported"] = True
        return CompletionResult(text=text, usage=usage, model=resp.model or model_identifier)
