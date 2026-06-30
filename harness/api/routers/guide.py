from fastapi import APIRouter, Depends, HTTPException

from harness.api import guide as guide_logic
from harness.api.deps import get_llm_client, require_auth
from harness.api.schemas import GuideChatRequest, GuideChatResponse
from harness.llm.base import LLMAuthError, LLMClient, LLMError

"""
The dashboard's in-app guide assistant: a single request/response chat endpoint backed by
the existing LLM client and grounded by `guide_context.md`. Read-only — it never mutates
state and only answers questions about how to use the dashboard.
"""

router = APIRouter(tags=["guide"])


@router.post(
    "/guide/chat",
    response_model=GuideChatResponse,
    dependencies=[Depends(require_auth)],
)
def guide_chat(
    req: GuideChatRequest,
    client: LLMClient = Depends(get_llm_client),
) -> GuideChatResponse:
    if not req.messages or req.messages[-1].role != "user":
        raise HTTPException(
            status_code=400, detail="messages must be non-empty and end with a user turn"
        )
    try:
        reply = guide_logic.generate_reply(
            client,
            req.messages,
            page=req.page,
            model_identifier=guide_logic.guide_model_identifier(),
        )
    except LLMAuthError:
        # A bad key isn't retryable — surface 503 so the UI disables the guide for the
        # session (same treatment as a missing key) rather than offering a futile retry.
        raise HTTPException(
            status_code=503,
            detail="The guide's language model rejected the configured API key.",
        )
    except LLMError:
        # Transient upstream failure (rate limit, provider 5xx, timeout). 502 keeps the UI's
        # inline error + Retry path (a 503 would hide the guide) — matching that a retry works.
        raise HTTPException(
            status_code=502,
            detail="The guide is temporarily unavailable. Please try again.",
        )
    return GuideChatResponse(reply=reply)
