import os
from typing import Any

from openai import OpenAI

from harness.llm.base import CompletionResult

OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"


class OpenRouterClient:
    def __init__(
        self,
        api_key_env: str = "OPENROUTER_API_KEY",
        *,
        pin_provider: bool = True,
        base_url: str = OPENROUTER_BASE_URL,
    ):
        api_key = os.environ.get(api_key_env)
        if not api_key:
            raise RuntimeError(
                f"Missing LLM API key: environment variable {api_key_env} is not set."
            )
        self._client = OpenAI(api_key=api_key, base_url=base_url)
        self._pin_provider = pin_provider

    def complete(
        self,
        system: str,
        user: str,
        *,
        model_identifier: str,
        temperature: float = 0.2,
        max_tokens: int = 1500,
    ) -> CompletionResult:
        extra_body: dict[str, Any] = {}
        if self._pin_provider:
            # Pin routing for reproducibility; don't silently fall back to a
            # different upstream provider than the one the snapshot recorded.
            extra_body["provider"] = {"allow_fallbacks": False}

        resp = self._client.chat.completions.create(
            model=model_identifier,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            temperature=temperature,
            max_tokens=max_tokens,
            extra_body=extra_body or None,
        )
        choice = resp.choices[0]
        # For reasoning models, the final answer is in `.message.content`
        text = choice.message.content or ""
        usage = resp.usage.model_dump() if resp.usage else {}
        return CompletionResult(text=text, usage=usage, model=resp.model or model_identifier)
