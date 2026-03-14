"""
openai_compat_client.py — LLM client for OpenAI-compatible APIs.
Works with any provider that exposes /v1/chat/completions:
  OpenAI, DeepSeek, Ollama, vLLM, Together, Groq, etc.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Literal

import httpx

from config import Config
from models import LLMResponse

logger = logging.getLogger(__name__)


class OpenAICompatClient:
    """
    Async client for OpenAI-compatible chat completion APIs.
    Drop-in replacement for LLMClient / ClaudeCodeClient — same chat() interface.
    """

    def __init__(self, config: Config) -> None:
        self._config = config
        base_url = config.API_BASE_URL.rstrip("/")
        if not base_url.endswith("/v1"):
            base_url += "/v1"
        self._base_url = base_url
        self._api_key = config.API_KEY
        self._http = httpx.AsyncClient(
            base_url=self._base_url,
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
            },
            timeout=httpx.Timeout(300.0, connect=10.0),
        )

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
        Send a chat completion request to an OpenAI-compatible API.
        """
        resolved_model = model or self._config.CLAUDE_MODEL

        api_messages = []
        if system:
            api_messages.append({"role": "system", "content": system})
        api_messages.extend(messages)

        if response_format == "json":
            # Nudge model to produce JSON
            api_messages[-1]["content"] += (
                "\n\nIMPORTANT: Respond with ONLY a valid JSON object. "
                "No markdown fences, no extra text."
            )

        payload: dict[str, Any] = {
            "model": resolved_model,
            "messages": api_messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }

        logger.info(
            "Calling OpenAI-compat API (model=%s, url=%s)…",
            resolved_model,
            self._base_url,
        )

        return await self._call_with_retry(payload, resolved_model)

    async def _call_with_retry(
        self,
        payload: dict[str, Any],
        resolved_model: str,
        retries: int = 3,
    ) -> LLMResponse:
        """Call API with exponential backoff retry."""
        base_delay = 2.0
        last_exc: Exception | None = None

        for attempt in range(1, retries + 1):
            try:
                resp = await self._http.post("/chat/completions", json=payload)

                if resp.status_code == 429 or resp.status_code >= 500:
                    delay = base_delay * (2 ** (attempt - 1))
                    logger.warning(
                        "API returned %d (attempt %d/%d). Retrying in %.1fs…",
                        resp.status_code,
                        attempt,
                        retries,
                        delay,
                    )
                    last_exc = httpx.HTTPStatusError(
                        f"HTTP {resp.status_code}",
                        request=resp.request,
                        response=resp,
                    )
                    await asyncio.sleep(delay)
                    continue

                resp.raise_for_status()
                data = resp.json()

                choice = data["choices"][0]
                content = choice["message"]["content"] or ""
                usage = data.get("usage", {})

                return LLMResponse(
                    content=content,
                    input_tokens=usage.get("prompt_tokens", 0),
                    output_tokens=usage.get("completion_tokens", 0),
                    model=data.get("model", resolved_model),
                    stop_reason=choice.get("finish_reason", "stop"),
                )

            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in (429, 500, 502, 503):
                    last_exc = exc
                    delay = base_delay * (2 ** (attempt - 1))
                    logger.warning(
                        "API error %d (attempt %d/%d). Retrying in %.1fs…",
                        exc.response.status_code,
                        attempt,
                        retries,
                        delay,
                    )
                    await asyncio.sleep(delay)
                else:
                    raise
            except (httpx.ConnectError, httpx.ReadTimeout) as exc:
                last_exc = exc
                delay = base_delay * (2 ** (attempt - 1))
                logger.warning(
                    "Connection error (attempt %d/%d). Retrying in %.1fs…",
                    attempt,
                    retries,
                    delay,
                )
                await asyncio.sleep(delay)

        raise RuntimeError(
            f"OpenAI-compat API call failed after {retries} retries. Last error: {last_exc}"
        ) from last_exc

    async def close(self) -> None:
        """Close the HTTP client."""
        await self._http.aclose()
