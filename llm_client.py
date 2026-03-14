"""
llm_client.py — Async wrapper around the Anthropic Python SDK.
Handles retries, JSON extraction, and token counting.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Callable, Literal

import anthropic

from config import Config
from models import LLMResponse
from utils import extract_json

logger = logging.getLogger(__name__)


class LLMClient:
    """
    Thin async wrapper around anthropic.AsyncAnthropic.
    Handles: model selection, retry logic, token counting, error normalisation.
    """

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
        """
        Core LLM call method with retry logic and optional JSON extraction.

        Args:
            system: System prompt string.
            messages: List of {"role": ..., "content": ...} dicts.
            model: Model override; defaults to config.CLAUDE_MODEL.
            temperature: Sampling temperature.
            max_tokens: Maximum output tokens.
            response_format: If "json", attempts to extract JSON from response.

        Returns:
            LLMResponse with content, token counts, model, and stop_reason.
        """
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
            "LLM call complete: model=%s in=%d out=%d",
            resolved_model,
            llm_response.input_tokens,
            llm_response.output_tokens,
        )
        return llm_response

    def _extract_json(self, text: str) -> dict[str, Any] | list[Any]:
        """Extract JSON from raw LLM text."""
        return extract_json(text)

    async def _retry_with_backoff(
        self,
        coro_fn: Callable[[], Any],
        retries: int = 3,
    ) -> Any:
        """
        Wraps an async callable with exponential backoff.
        Retries on rate-limit, overload, or transient API errors.
        """
        base_delay = 2.0
        backoff_multiplier = 2.0
        last_exc: Exception | None = None

        for attempt in range(1, retries + 1):
            try:
                return await coro_fn()
            except anthropic.RateLimitError as exc:
                last_exc = exc
                delay = base_delay * (backoff_multiplier ** (attempt - 1))
                logger.warning(
                    "Rate limit hit (attempt %d/%d). Retrying in %.1fs…",
                    attempt,
                    retries,
                    delay,
                )
                await asyncio.sleep(delay)
            except anthropic.APIStatusError as exc:
                # Retry on 529 (overloaded) and 5xx server errors
                if exc.status_code in (429, 500, 502, 503, 529):
                    last_exc = exc
                    delay = base_delay * (backoff_multiplier ** (attempt - 1))
                    logger.warning(
                        "API error %d (attempt %d/%d). Retrying in %.1fs…",
                        exc.status_code,
                        attempt,
                        retries,
                        delay,
                    )
                    await asyncio.sleep(delay)
                else:
                    raise
            except anthropic.APIConnectionError as exc:
                last_exc = exc
                delay = base_delay * (backoff_multiplier ** (attempt - 1))
                logger.warning(
                    "Connection error (attempt %d/%d). Retrying in %.1fs…",
                    attempt,
                    retries,
                    delay,
                )
                await asyncio.sleep(delay)

        raise RuntimeError(
            f"LLM call failed after {retries} retries. Last error: {last_exc}"
        ) from last_exc
