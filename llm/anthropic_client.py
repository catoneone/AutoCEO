"""Async wrapper around the Anthropic Python SDK."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable, Literal

import anthropic

from core.config import Config
from core.models import LLMResponse

logger = logging.getLogger(__name__)


class AnthropicClient:
    """Thin async wrapper with retry logic and token counting."""

    def __init__(self, config: Config) -> None:
        self._config = config
        self._client = anthropic.AsyncAnthropic(api_key=config.ANTHROPIC_API_KEY)

    async def chat(
        self,
        system: str,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        response_format: Literal["text", "json"] = "json",
    ) -> LLMResponse:
        resolved_model = model or self._config.CLAUDE_MODEL

        async def _call() -> LLMResponse:
            response = await self._client.messages.create(
                model=resolved_model,
                system=system,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
            )
            content = response.content[0].text if response.content else ""
            return LLMResponse(
                content=content,
                input_tokens=response.usage.input_tokens,
                output_tokens=response.usage.output_tokens,
                model=response.model,
                stop_reason=response.stop_reason or "end_turn",
            )

        llm_response = await self._retry_with_backoff(_call)
        logger.debug(
            "LLM call: model=%s in=%d out=%d",
            resolved_model,
            llm_response.input_tokens,
            llm_response.output_tokens,
        )
        return llm_response

    async def _retry_with_backoff(
        self, coro_fn: Callable[[], Any], retries: int = 3
    ) -> Any:
        base_delay = 2.0
        last_exc: Exception | None = None

        for attempt in range(1, retries + 1):
            try:
                return await coro_fn()
            except anthropic.RateLimitError as exc:
                last_exc = exc
            except anthropic.APIStatusError as exc:
                if exc.status_code in (429, 500, 502, 503, 529):
                    last_exc = exc
                else:
                    raise
            except anthropic.APIConnectionError as exc:
                last_exc = exc

            delay = base_delay * (2.0 ** (attempt - 1))
            logger.warning(
                "API error (attempt %d/%d). Retrying in %.1fs: %s",
                attempt, retries, delay, last_exc,
            )
            await asyncio.sleep(delay)

        raise RuntimeError(
            f"LLM call failed after {retries} retries: {last_exc}"
        ) from last_exc
