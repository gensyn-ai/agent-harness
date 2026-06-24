import os
from pathlib import Path

from harness.api.schemas import GuideMessage
from harness.llm.base import LLMClient

"""
The in-dashboard guide assistant: answers user questions about how to use the dashboard.

Pure logic (no FastAPI imports) so it's unit-testable offline. It reuses the existing
`LLMClient.complete(system, user, ...)` interface unchanged — multi-turn chat is achieved
by flattening the visible history into the `user` message, so the shared LLM protocol (and
`MockLLMClient`) stay valid.
"""

_DOC_PATH = Path(__file__).resolve().parent / "guide_context.md"

# If the curated doc is somehow missing (e.g. packaging slip), degrade to a minimal
# grounding rather than failing the endpoint.
_FALLBACK_GROUNDING = (
    "The Delphi Agent Dashboard runs AI agents that trade on prediction markets. "
    "Pages: Fleet (overview), Live (real-time feed, wallet, sidecar), Configure & Launch "
    "(build and launch an agent), Library (saved configs), and Run detail (metrics for one "
    "run). Testnet uses play money; mainnet is real money; paper trades are simulated and "
    "live trades are real."
)

MAX_HISTORY_TURNS = 12       # keep at most this many recent messages
MAX_HISTORY_CHARS = 6000     # then trim oldest turns until the transcript fits

GUIDE_SYSTEM_INSTRUCTIONS = """\
You are the in-dashboard guide for the Delphi Agent Dashboard. You help people who are new
to the dashboard (and to prediction-market trading) understand and navigate it.

Rules:
- Be concise and friendly. Prefer short paragraphs or short bullet lists.
- Assume no crypto or trading background; explain any jargon in plain language.
- When giving directions, name the exact page and top-nav label (Fleet, Live,
  Configure & Launch, Library) and the on-screen control.
- You can ONLY explain and guide. You cannot click buttons, launch runs, place or cancel
  trades, move funds, start/stop the sidecar, or change any setting. If asked to perform an
  action, explain where on the dashboard the user can do it themselves.
- Use only the reference below. Never invent metrics, numbers, pages, or features that
  aren't described there. If you don't know or it's outside the dashboard, say so briefly."""

# Map known routes to the human page names the user sees in the nav.
_PAGE_NAMES = {
    "/": "Fleet",
    "/live": "Live",
    "/configure": "Configure & Launch",
    "/library": "Library",
}


def load_grounding() -> str:
    """Read the curated grounding doc; fall back to a minimal string if it's missing."""
    try:
        return _DOC_PATH.read_text(encoding="utf-8")
    except OSError:
        return _FALLBACK_GROUNDING


# Cached at import — the doc is static, so there's no benefit to re-reading per request.
_GROUNDING = load_grounding()


def guide_model_identifier() -> str:
    """The model the guide uses. Prefer a dedicated model, fall back to the trading model,
    then a cheap default so the guide works with only OPENROUTER_API_KEY set (the trading
    path needs OPENROUTER_MODEL, but the guide shouldn't force that on the user)."""
    return (
        os.environ.get("OPENROUTER_GUIDE_MODEL")
        or os.environ.get("OPENROUTER_MODEL")
        or "openai/gpt-4o-mini"
    )


def build_system_prompt(grounding: str = _GROUNDING) -> str:
    return f"{GUIDE_SYSTEM_INSTRUCTIONS}\n\n--- DASHBOARD REFERENCE ---\n{grounding}"


def _pretty_page(page: str | None) -> str | None:
    if not page:
        return None
    page = page[:80]  # bound length (untrusted client input)
    if page in _PAGE_NAMES:
        return _PAGE_NAMES[page]
    if page.startswith("/runs/"):
        return "Run detail"
    return page  # unknown route: pass through, already length-bounded


def _render_transcript(messages: list[GuideMessage]) -> str:
    body = "\n".join(
        f"{'User' if m.role == 'user' else 'Assistant'}: {m.content}" for m in messages
    )
    # The trailing "Assistant:" cue nudges the model to answer in role.
    return f"Conversation so far:\n{body}\nAssistant:"


def build_user_message(messages: list[GuideMessage], page: str | None = None) -> str:
    """Flatten the visible history into a single user message (with optional page context),
    bounded by MAX_HISTORY_TURNS then MAX_HISTORY_CHARS. The latest turn is always kept."""
    lines: list[str] = []
    pretty = _pretty_page(page)
    if pretty:
        lines.append(f"The user is currently on the {pretty} page.")
        lines.append("")

    recent = messages[-MAX_HISTORY_TURNS:]
    while len(recent) > 1 and len(_render_transcript(recent)) > MAX_HISTORY_CHARS:
        recent = recent[1:]
    lines.append(_render_transcript(recent))
    return "\n".join(lines)


def generate_reply(
    client: LLMClient,
    messages: list[GuideMessage],
    *,
    page: str | None = None,
    model_identifier: str,
    max_tokens: int = 800,
    temperature: float = 0.3,
) -> str:
    result = client.complete(
        build_system_prompt(),
        build_user_message(messages, page),
        model_identifier=model_identifier,
        temperature=temperature,
        max_tokens=max_tokens,
    )
    return result.text.strip()
