"""
openai_compat_client.py — LLM client for OpenAI-compatible APIs.
Works with any provider that exposes /v1/chat/completions:
  OpenAI, DeepSeek, Ollama, vLLM, Together, Groq, etc.

Supports two modes:
  - text-only: chat() — standard chat completion, returns text/JSON
  - tool-enabled: chat_with_tools() — function-calling agent loop that can
    read/write files and run shell commands, just like Claude Code
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
from pathlib import Path
from typing import Any, Literal

import httpx

from core.config import Config
from core.models import LLMResponse

logger = logging.getLogger(__name__)

# ── Tool definitions (OpenAI function calling format) ──────────────────────

TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read the contents of a file. Returns the file content as a string.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Path to the file to read (relative to working directory)",
                    }
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Write content to a file. Creates the file and parent directories if they don't exist. Overwrites existing content.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Path to the file to write (relative to working directory)",
                    },
                    "content": {
                        "type": "string",
                        "description": "Content to write to the file",
                    },
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_files",
            "description": "List files and directories at the given path.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Directory path to list (relative to working directory). Defaults to '.'",
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "bash",
            "description": "Execute a shell command and return its output. Use for installing packages, running tests, building, etc.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {
                        "type": "string",
                        "description": "The shell command to execute",
                    }
                },
                "required": ["command"],
            },
        },
    },
]


def _execute_tool(name: str, arguments: dict[str, Any], working_dir: Path) -> str:
    """Execute a tool and return the result as a string."""
    try:
        if name == "read_file":
            filepath = working_dir / arguments["path"]
            if not filepath.exists():
                return f"Error: File not found: {arguments['path']}"
            content = filepath.read_text(encoding="utf-8", errors="replace")
            if len(content) > 50_000:
                return content[:50_000] + f"\n\n... (truncated, {len(content)} total chars)"
            return content

        elif name == "write_file":
            filepath = working_dir / arguments["path"]
            filepath.parent.mkdir(parents=True, exist_ok=True)
            filepath.write_text(arguments["content"], encoding="utf-8")
            return f"Successfully wrote {len(arguments['content'])} chars to {arguments['path']}"

        elif name == "list_files":
            dirpath = working_dir / arguments.get("path", ".")
            if not dirpath.exists():
                return f"Error: Directory not found: {arguments.get('path', '.')}"
            entries = sorted(dirpath.iterdir())
            lines = []
            for e in entries[:200]:
                prefix = "d " if e.is_dir() else "f "
                rel = e.relative_to(working_dir) if e.is_relative_to(working_dir) else e.name
                lines.append(f"{prefix}{rel}")
            result = "\n".join(lines)
            if len(entries) > 200:
                result += f"\n... ({len(entries)} total entries, showing first 200)"
            return result

        elif name == "bash":
            cmd = arguments["command"]
            # Safety: block dangerous commands
            dangerous = ["rm -rf /", "mkfs", "dd if=", "> /dev/sd"]
            if any(d in cmd for d in dangerous):
                return "Error: Command blocked for safety reasons"
            result = subprocess.run(
                cmd,
                shell=True,
                capture_output=True,
                text=True,
                timeout=120,
                cwd=str(working_dir),
            )
            output = result.stdout
            if result.stderr:
                output += f"\nSTDERR:\n{result.stderr}"
            if result.returncode != 0:
                output += f"\n(exit code: {result.returncode})"
            if len(output) > 30_000:
                output = output[:30_000] + "\n... (truncated)"
            return output or "(no output)"

        else:
            return f"Error: Unknown tool: {name}"

    except Exception as exc:
        return f"Error executing {name}: {exc}"


# ── Client ─────────────────────────────────────────────────────────────────

class OpenAICompatClient:
    """
    Async client for OpenAI-compatible chat completion APIs.
    Drop-in replacement for LLMClient / ClaudeCodeClient.

    - chat(): text-only mode (JSON/text output)
    - chat_with_tools(): function-calling agent loop with file/bash tools
    """

    MAX_TOOL_ROUNDS = 30  # Safety limit to prevent infinite loops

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

    # ── Text-only mode ─────────────────────────────────────────────────────

    async def chat(
        self,
        system: str,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        response_format: Literal["text", "json"] = "json",
    ) -> LLMResponse:
        """Standard chat completion — no tool use."""
        resolved_model = model or self._config.CLAUDE_MODEL

        api_messages = []
        if system:
            api_messages.append({"role": "system", "content": system})
        api_messages.extend(messages)

        if response_format == "json":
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

    # ── Tool-enabled agent loop ────────────────────────────────────────────

    async def chat_with_tools(
        self,
        system: str,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        response_format: Literal["text", "json"] = "json",
        allowed_tools: list[str] | None = None,
        working_dir: str | Path | None = None,
    ) -> LLMResponse:
        """
        Function-calling agent loop. Sends the prompt with tool definitions,
        executes any tool calls the model makes, feeds results back,
        and repeats until the model produces a final text response.
        """
        resolved_model = model or self._config.CLAUDE_MODEL
        cwd = Path(working_dir) if working_dir else Path(".")
        cwd.mkdir(parents=True, exist_ok=True)

        # Filter tools if specified
        tools = TOOL_DEFINITIONS
        if allowed_tools:
            tools = [t for t in tools if t["function"]["name"] in allowed_tools]

        # Build initial messages
        api_messages: list[dict[str, Any]] = []
        if system:
            tool_system = (
                f"{system}\n\n"
                f"You are a coding agent. Your working directory is: {cwd}\n"
                f"Use the provided tools to read files, write files, list directories, "
                f"and run shell commands to accomplish your task.\n"
                f"When you are done, provide a final text response summarizing what you did."
            )
            api_messages.append({"role": "system", "content": tool_system})

        for msg in messages:
            api_messages.append({"role": msg["role"], "content": msg["content"]})

        if response_format == "json":
            api_messages[-1]["content"] += (
                "\n\nAfter completing your work using tools, provide a final summary as a JSON object with: "
                '{"status": "success"|"error", "summary": "what you did", "files_changed": ["list"]}'
            )

        total_input_tokens = 0
        total_output_tokens = 0
        files_changed: list[str] = []

        logger.info(
            "Starting tool-enabled agent loop (model=%s, cwd=%s)…",
            resolved_model, cwd,
        )

        for round_num in range(1, self.MAX_TOOL_ROUNDS + 1):
            payload: dict[str, Any] = {
                "model": resolved_model,
                "messages": api_messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "tools": tools,
            }

            response = await self._call_api(payload)
            choice = response["choices"][0]
            message = choice["message"]
            finish_reason = choice.get("finish_reason", "stop")

            usage = response.get("usage", {})
            total_input_tokens += usage.get("prompt_tokens", 0)
            total_output_tokens += usage.get("completion_tokens", 0)

            tool_calls = message.get("tool_calls")

            if not tool_calls or finish_reason == "stop":
                # Model is done — return final text
                content = message.get("content", "") or ""
                logger.info(
                    "Agent loop finished after %d rounds (in=%d, out=%d, files=%d)",
                    round_num, total_input_tokens, total_output_tokens, len(files_changed),
                )
                return LLMResponse(
                    content=content,
                    input_tokens=total_input_tokens,
                    output_tokens=total_output_tokens,
                    model=response.get("model", resolved_model),
                    stop_reason=finish_reason,
                )

            # Append assistant message with tool calls
            api_messages.append(message)

            # Execute each tool call and append results
            for tc in tool_calls:
                func = tc["function"]
                tool_name = func["name"]
                try:
                    tool_args = json.loads(func["arguments"])
                except json.JSONDecodeError:
                    tool_args = {}

                logger.info(
                    "  [round %d] Tool call: %s(%s)",
                    round_num, tool_name,
                    json.dumps(tool_args, ensure_ascii=False)[:200],
                )

                result = await asyncio.to_thread(
                    _execute_tool, tool_name, tool_args, cwd
                )

                # Track file changes
                if tool_name == "write_file" and "path" in tool_args:
                    files_changed.append(tool_args["path"])

                api_messages.append({
                    "role": "tool",
                    "tool_call_id": tc["id"],
                    "content": result,
                })

                logger.info(
                    "  [round %d] Tool result: %s → %s",
                    round_num, tool_name, result[:200],
                )

        # Exceeded max rounds
        logger.warning("Agent loop hit max rounds (%d)", self.MAX_TOOL_ROUNDS)
        return LLMResponse(
            content=json.dumps({
                "status": "error",
                "summary": f"Agent loop exceeded {self.MAX_TOOL_ROUNDS} rounds",
                "files_changed": files_changed,
            }),
            input_tokens=total_input_tokens,
            output_tokens=total_output_tokens,
            model=resolved_model,
            stop_reason="max_rounds",
        )

    # ── API call helpers ───────────────────────────────────────────────────

    async def _call_api(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Single API call with retry logic. Returns the full response dict."""
        base_delay = 2.0
        retries = 3
        last_exc: Exception | None = None

        for attempt in range(1, retries + 1):
            try:
                resp = await self._http.post("/chat/completions", json=payload)

                if resp.status_code == 429 or resp.status_code >= 500:
                    delay = base_delay * (2 ** (attempt - 1))
                    logger.warning(
                        "API returned %d (attempt %d/%d). Retrying in %.1fs…",
                        resp.status_code, attempt, retries, delay,
                    )
                    last_exc = httpx.HTTPStatusError(
                        f"HTTP {resp.status_code}",
                        request=resp.request,
                        response=resp,
                    )
                    await asyncio.sleep(delay)
                    continue

                resp.raise_for_status()
                return resp.json()

            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in (429, 500, 502, 503):
                    last_exc = exc
                    delay = base_delay * (2 ** (attempt - 1))
                    logger.warning(
                        "API error %d (attempt %d/%d). Retrying in %.1fs…",
                        exc.response.status_code, attempt, retries, delay,
                    )
                    await asyncio.sleep(delay)
                else:
                    raise
            except (httpx.ConnectError, httpx.ReadTimeout) as exc:
                last_exc = exc
                delay = base_delay * (2 ** (attempt - 1))
                logger.warning(
                    "Connection error (attempt %d/%d). Retrying in %.1fs…",
                    attempt, retries, delay,
                )
                await asyncio.sleep(delay)

        raise RuntimeError(
            f"OpenAI-compat API call failed after {retries} retries. Last error: {last_exc}"
        ) from last_exc

    async def _call_with_retry(
        self,
        payload: dict[str, Any],
        resolved_model: str,
    ) -> LLMResponse:
        """Call API and return LLMResponse (for text-only chat)."""
        data = await self._call_api(payload)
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

    async def close(self) -> None:
        """Close the HTTP client."""
        await self._http.aclose()
