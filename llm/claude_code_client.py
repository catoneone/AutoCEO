"""LLM backend that uses the Claude Code CLI (`claude -p`)."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Literal

from core.models import LLMResponse

logger = logging.getLogger(__name__)


class ClaudeCodeClient:
    """Spawns `claude -p` subprocesses. Supports text-only and tool-enabled modes."""

    def __init__(self, config: Any = None) -> None:
        self._config = config
        self._workspace_dir: Path | None = None
        if config and hasattr(config, "WORKSPACE_DIR"):
            self._workspace_dir = config.WORKSPACE_DIR

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def chat(
        self,
        system: str,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int = 4096,
        response_format: Literal["text", "json"] = "json",
    ) -> LLMResponse:
        """Text-only mode: no tool use."""
        prompt = self._combine_messages(messages)
        cmd = [
            "claude", "-p",
            "--output-format", "json",
            "--no-session-persistence",
            "--tools", "",
        ]
        if system:
            cmd.extend(["--system-prompt", system])

        resolved_model = model or (self._config.CLAUDE_MODEL if self._config else None)
        if resolved_model:
            cmd.extend(["--model", resolved_model])

        if response_format == "json":
            prompt += (
                "\n\nIMPORTANT: Respond with ONLY a valid JSON object. "
                "No markdown fences, no extra text."
            )

        logger.info("Claude Code text-only (model=%s)", resolved_model or "default")
        return await self._run(cmd, prompt, resolved_model or "")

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
        """Tool-enabled mode: can use Read, Write, Edit, Bash, etc."""
        prompt = self._combine_messages(messages)
        cmd = [
            "claude", "-p",
            "--output-format", "json",
            "--no-session-persistence",
            "--dangerously-skip-permissions",
        ]
        if system:
            cmd.extend(["--system-prompt", system])

        resolved_model = model or (self._config.CLAUDE_MODEL if self._config else None)
        if resolved_model:
            cmd.extend(["--model", resolved_model])
        if allowed_tools:
            cmd.extend(["--allowedTools", ",".join(allowed_tools)])

        cwd = Path(working_dir) if working_dir else self._workspace_dir
        if cwd:
            cwd.mkdir(parents=True, exist_ok=True)

        if response_format == "json":
            prompt += (
                "\n\nAfter completing your work, provide a final summary as a JSON object: "
                '{"status": "success"|"error", "summary": "...", "files_changed": [...]}'
            )

        logger.info("Claude Code with tools (model=%s, cwd=%s)", resolved_model or "default", cwd or ".")
        return await self._run(cmd, prompt, resolved_model or "", cwd=cwd)

    # ------------------------------------------------------------------
    # Private
    # ------------------------------------------------------------------

    @staticmethod
    def _combine_messages(messages: list[dict[str, str]]) -> str:
        parts = []
        for msg in messages:
            role = msg.get("role", "user")
            content = msg.get("content", "")
            if role == "user":
                parts.append(content)
            elif role == "assistant":
                parts.append(f"[Previous assistant response]:\n{content}")
        return "\n\n".join(parts)

    @staticmethod
    def _build_env() -> dict[str, str]:
        env = os.environ.copy()
        env.pop("CLAUDECODE", None)
        return env

    @staticmethod
    def _parse_output(raw: str, resolved_model: str) -> tuple[str, int, int, str]:
        """Returns (content, input_tokens, output_tokens, model)."""
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return raw, 0, 0, resolved_model

        if isinstance(data, dict):
            return (
                data.get("result", raw),
                data.get("input_tokens", 0),
                data.get("output_tokens", 0),
                data.get("model", resolved_model),
            )

        if isinstance(data, list):
            for block in data:
                if isinstance(block, dict) and block.get("type") == "result":
                    return (
                        block.get("result", ""),
                        block.get("input_tokens", 0),
                        block.get("output_tokens", 0),
                        block.get("model", resolved_model),
                    )
            text_parts = []
            for block in data:
                if isinstance(block, dict):
                    text_parts.append(str(block.get("content", block.get("result", ""))))
            return "\n".join(text_parts) or raw, 0, 0, resolved_model

        return raw, 0, 0, resolved_model

    async def _run(
        self,
        cmd: list[str],
        prompt: str,
        resolved_model: str,
        cwd: Path | None = None,
    ) -> LLMResponse:
        start = time.monotonic()
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=self._build_env(),
                cwd=str(cwd) if cwd else None,
            )
            stdout, stderr = await proc.communicate(input=prompt.encode())
            duration = time.monotonic() - start

            if proc.returncode != 0:
                err = stderr.decode(errors="replace").strip()
                raise RuntimeError(f"Claude Code CLI exited {proc.returncode}: {err}")

            raw = stdout.decode(errors="replace").strip()
            content, in_tok, out_tok, model = self._parse_output(raw, resolved_model)
            logger.info("Claude Code done: %.2fs, in=%d out=%d", duration, in_tok, out_tok)

            return LLMResponse(
                content=content,
                input_tokens=in_tok,
                output_tokens=out_tok,
                model=model,
                stop_reason="end_turn",
            )
        except FileNotFoundError:
            raise RuntimeError(
                "'claude' CLI not found. Install: npm install -g @anthropic-ai/claude-code"
            )
