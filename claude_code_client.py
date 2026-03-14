"""
claude_code_client.py — Drop-in replacement for llm_client.py that uses Claude Code CLI.
Instead of calling the Anthropic API directly, spawns `claude -p` subprocesses.
Supports two modes:
  - text-only: roles produce JSON text output (like the original LLMClient)
  - tool-enabled: roles can use Claude Code tools (Read, Write, Edit, Bash) to
    actually modify files on disk — workers become real coding agents.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Literal

from models import LLMResponse

logger = logging.getLogger(__name__)


class ClaudeCodeClient:
    """
    Uses the `claude` CLI (Claude Code) in print mode as the LLM backend.
    Drop-in replacement for LLMClient — same `chat()` interface, plus a
    `chat_with_tools()` method for tool-enabled roles.
    """

    def __init__(self, config: Any = None) -> None:
        self._config = config
        # Workspace directory where tool-enabled roles operate
        self._workspace_dir: Path | None = None
        if config and hasattr(config, "WORKSPACE_DIR"):
            self._workspace_dir = config.WORKSPACE_DIR

    def _build_env(self) -> dict[str, str]:
        """Build a clean environment for subprocess — remove CLAUDECODE to allow nesting."""
        env = os.environ.copy()
        env.pop("CLAUDECODE", None)
        return env

    def _parse_cli_output(self, raw_output: str, resolved_model: str) -> tuple[str, int, int, str]:
        """Parse claude CLI JSON output. Returns (content, input_tokens, output_tokens, model)."""
        content = ""
        input_tokens = 0
        output_tokens = 0
        model_used = resolved_model or ""

        try:
            cli_result = json.loads(raw_output)
            if isinstance(cli_result, dict):
                content = cli_result.get("result", raw_output)
                input_tokens = cli_result.get("input_tokens", 0)
                output_tokens = cli_result.get("output_tokens", 0)
                model_used = cli_result.get("model", model_used)
            elif isinstance(cli_result, list):
                for block in cli_result:
                    if isinstance(block, dict) and block.get("type") == "result":
                        content = block.get("result", "")
                        input_tokens = block.get("input_tokens", 0)
                        output_tokens = block.get("output_tokens", 0)
                        model_used = block.get("model", model_used)
                        break
                if not content:
                    text_parts = []
                    for block in cli_result:
                        if isinstance(block, dict):
                            if "content" in block:
                                text_parts.append(str(block["content"]))
                            elif "result" in block:
                                text_parts.append(str(block["result"]))
                    content = "\n".join(text_parts) if text_parts else raw_output
            else:
                content = raw_output
        except json.JSONDecodeError:
            content = raw_output

        return content, input_tokens, output_tokens, model_used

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
        Text-only mode: Claude Code generates text/JSON output, no tool use.
        Used for Founder Agent decisions and text-only roles.
        """
        prompt_parts = []
        for msg in messages:
            role = msg.get("role", "user")
            content = msg.get("content", "")
            if role == "user":
                prompt_parts.append(content)
            elif role == "assistant":
                prompt_parts.append(f"[Previous assistant response]:\n{content}")

        combined_prompt = "\n\n".join(prompt_parts)

        # Text-only mode: disable all tools so Claude just produces text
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
            combined_prompt += "\n\nIMPORTANT: Respond with ONLY a valid JSON object. No markdown fences, no extra text."

        logger.info("Calling Claude Code CLI text-only (model=%s)…", resolved_model or "default")
        return await self._run_subprocess(cmd, combined_prompt, resolved_model or "")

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
        Tool-enabled mode: Claude Code can use Read, Write, Edit, Bash, etc.
        Workers become real coding agents that can create/modify files.
        """
        prompt_parts = []
        for msg in messages:
            role = msg.get("role", "user")
            content = msg.get("content", "")
            if role == "user":
                prompt_parts.append(content)
            elif role == "assistant":
                prompt_parts.append(f"[Previous assistant response]:\n{content}")

        combined_prompt = "\n\n".join(prompt_parts)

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

        # Restrict tools if specified
        if allowed_tools:
            cmd.extend(["--allowedTools", ",".join(allowed_tools)])

        # Workers operate in workspace/ — agent-loop source is copied there
        cwd = working_dir or self._workspace_dir
        if cwd:
            cwd = Path(cwd)
            cwd.mkdir(parents=True, exist_ok=True)

        if response_format == "json":
            combined_prompt += (
                "\n\nAfter completing your work, provide a final summary as a JSON object with: "
                '{"status": "success"|"error", "summary": "what you did", "files_changed": ["list of files"]}'
            )

        logger.info(
            "Calling Claude Code CLI with tools (model=%s, cwd=%s)…",
            resolved_model or "default", cwd or ".",
        )
        return await self._run_subprocess(cmd, combined_prompt, resolved_model or "", cwd=cwd)

    async def _run_subprocess(
        self,
        cmd: list[str],
        prompt: str,
        resolved_model: str,
        cwd: Path | None = None,
    ) -> LLMResponse:
        """Execute a claude CLI subprocess and parse the result."""
        start_time = time.monotonic()

        try:
            env = self._build_env()

            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
                cwd=str(cwd) if cwd else None,
            )
            stdout, stderr = await proc.communicate(input=prompt.encode("utf-8"))
            duration = time.monotonic() - start_time

            if proc.returncode != 0:
                error_msg = stderr.decode("utf-8", errors="replace").strip()
                logger.error("Claude Code CLI failed (rc=%d): %s", proc.returncode, error_msg)
                raise RuntimeError(
                    f"Claude Code CLI exited with code {proc.returncode}: {error_msg}"
                )

            raw_output = stdout.decode("utf-8", errors="replace").strip()
            content, input_tokens, output_tokens, model_used = self._parse_cli_output(
                raw_output, resolved_model
            )

            logger.info(
                "Claude Code call complete: %.2fs, in=%d out=%d",
                duration, input_tokens, output_tokens,
            )

            return LLMResponse(
                content=content,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                model=model_used,
                stop_reason="end_turn",
            )

        except FileNotFoundError:
            raise RuntimeError(
                "Claude Code CLI ('claude') not found. "
                "Install it with: npm install -g @anthropic-ai/claude-code"
            )
        except asyncio.TimeoutError:
            raise RuntimeError("Claude Code CLI call timed out")
