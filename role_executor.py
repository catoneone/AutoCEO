"""
role_executor.py — Executes a single Role as an LLM call.
Supports two modes:
  - text-only: role produces JSON text (original behavior)
  - tool-enabled: role uses Claude Code tools to read/write files (coding agent)

A role is tool-enabled when its id starts with "tool_" or its system_prompt
contains the marker "[TOOL_ENABLED]".
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

from config import Config
from models import Role, RoleResult
from utils import extract_json

logger = logging.getLogger(__name__)

_PROMPTS_DIR = Path(__file__).parent / "prompts"

# Marker that indicates a role should use Claude Code tools
TOOL_ENABLED_MARKER = "[TOOL_ENABLED]"


class RoleExecutor:
    """
    Executes a single Role as an LLM call.
    Constructs input, calls LLM, validates output against role.output_schema.
    Automatically detects tool-enabled roles and uses chat_with_tools().
    """

    def __init__(self, llm_client: Any, config: Config) -> None:
        self._llm = llm_client
        self._config = config
        self._role_wrapper: str = self._load_role_wrapper()

    def _load_role_wrapper(self) -> str:
        wrapper_path = _PROMPTS_DIR / "role_wrapper.txt"
        if wrapper_path.exists():
            return wrapper_path.read_text(encoding="utf-8")
        return (
            "---\n"
            "OUTPUT REQUIREMENT:\n"
            "You MUST respond with ONLY a valid JSON object matching this schema:\n"
            "{output_schema}\n"
            "No text outside the JSON object.\n"
            "---"
        )

    def _is_tool_enabled(self, role: Role) -> bool:
        """Check if this role should use Claude Code tools."""
        return (
            role.id.startswith("tool_")
            or TOOL_ENABLED_MARKER in role.system_prompt
        )

    async def execute(
        self,
        role: Role,
        accumulated_outputs: dict[str, dict[str, Any]],
        goal: str,
        round_number: int,
    ) -> RoleResult:
        """Execute a role and return the result."""
        input_data = self._build_input(role, accumulated_outputs, goal, round_number)
        user_message = json.dumps(input_data, indent=2, default=str)

        logger.info("Executing role '%s' (round %d)…", role.id, round_number)
        start_time = time.monotonic()

        tool_enabled = self._is_tool_enabled(role)

        if tool_enabled:
            return await self._execute_with_tools(role, input_data, user_message, start_time)
        else:
            return await self._execute_text_only(role, input_data, user_message, start_time)

    async def _execute_with_tools(
        self,
        role: Role,
        input_data: dict[str, Any],
        user_message: str,
        start_time: float,
    ) -> RoleResult:
        """Execute a tool-enabled role using chat_with_tools()."""
        # Strip the marker from system prompt before sending
        system_prompt = role.system_prompt.replace(TOOL_ENABLED_MARKER, "").strip()

        # Add workspace context
        workspace_dir = self._config.WORKSPACE_DIR if hasattr(self._config, "WORKSPACE_DIR") else None
        system_prompt += (
            f"\n\nYou are a coding agent with full tool access. "
            f"Your working directory is: {workspace_dir or '.'}\n"
            f"You can use Read, Write, Edit, Bash, Glob, Grep tools to accomplish your task.\n"
            f"Create files, install dependencies, and write working code.\n"
            f"When done, output a JSON summary of what you accomplished."
        )

        try:
            # Check if llm_client supports chat_with_tools
            if not hasattr(self._llm, "chat_with_tools"):
                logger.warning(
                    "Role '%s' is tool-enabled but LLM client doesn't support tools. "
                    "Falling back to text-only mode.",
                    role.id,
                )
                return await self._execute_text_only(role, input_data, user_message, start_time)

            llm_response = await self._llm.chat_with_tools(
                system=system_prompt,
                messages=[{"role": "user", "content": user_message}],
                model=self._config.CLAUDE_MODEL,
                temperature=role.temperature,
                max_tokens=self._config.MAX_TOKENS_PER_ROLE,
                response_format="json",
                working_dir=workspace_dir,
            )
        except Exception as exc:
            duration = time.monotonic() - start_time
            logger.error("Tool-enabled LLM call failed for role '%s': %s", role.id, exc)
            return RoleResult(
                role_id=role.id,
                role_name=role.name,
                input_data=input_data,
                output_data={},
                raw_response="",
                tokens_used=0,
                duration_seconds=round(duration, 3),
                success=False,
                error=f"Tool-enabled LLM call failed: {exc}",
            )

        duration = time.monotonic() - start_time
        raw_text = llm_response.content
        tokens_used = llm_response.total_tokens

        # Try to extract JSON summary from tool-enabled output
        output_data: dict[str, Any] | None = None
        error: str | None = None
        try:
            output_data = extract_json(raw_text)
            if not isinstance(output_data, dict):
                output_data = {"result": output_data}
        except ValueError:
            # Tool-enabled roles may not always produce clean JSON — that's OK
            output_data = {"summary": raw_text[:3000]}

        return RoleResult(
            role_id=role.id,
            role_name=role.name,
            input_data=input_data,
            output_data=output_data or {},
            raw_response=raw_text,
            tokens_used=tokens_used,
            duration_seconds=round(duration, 3),
            success=True,
            error=None,
        )

    async def _execute_text_only(
        self,
        role: Role,
        input_data: dict[str, Any],
        user_message: str,
        start_time: float,
    ) -> RoleResult:
        """Execute a text-only role (original behavior)."""
        system_prompt = self._build_system_prompt(role)

        try:
            llm_response = await self._llm.chat(
                system=system_prompt,
                messages=[{"role": "user", "content": user_message}],
                model=self._config.CLAUDE_MODEL,
                temperature=role.temperature,
                max_tokens=self._config.MAX_TOKENS_PER_ROLE,
                response_format="json",
            )
        except Exception as exc:
            duration = time.monotonic() - start_time
            logger.error("LLM call failed for role '%s': %s", role.id, exc)
            return RoleResult(
                role_id=role.id,
                role_name=role.name,
                input_data=input_data,
                output_data={},
                raw_response="",
                tokens_used=0,
                duration_seconds=round(duration, 3),
                success=False,
                error=f"LLM call failed: {exc}",
            )

        duration = time.monotonic() - start_time
        raw_text = llm_response.content
        tokens_used = llm_response.total_tokens

        # Attempt to parse + validate JSON output
        output_data, error = self._parse_and_validate(raw_text, role)

        if error is not None:
            logger.warning(
                "Role '%s' output validation failed: %s. Retrying…", role.id, error
            )
            try:
                retry_start = time.monotonic()
                retry_response = await self._llm.chat(
                    system=system_prompt,
                    messages=[
                        {"role": "user", "content": user_message},
                        {"role": "assistant", "content": raw_text},
                        {"role": "user", "content": f"Your response had this error: {error}\nPlease output corrected JSON only."},
                    ],
                    model=self._config.CLAUDE_MODEL,
                    temperature=max(0.0, role.temperature - 0.2),
                    max_tokens=self._config.MAX_TOKENS_PER_ROLE,
                    response_format="json",
                )
                tokens_used += retry_response.total_tokens
                duration += time.monotonic() - retry_start
                raw_text = retry_response.content
                output_data, error = self._parse_and_validate(raw_text, role)
            except Exception as retry_exc:
                error = f"Retry also failed: {retry_exc}"

        success = error is None
        if not success and output_data is None:
            try:
                output_data = extract_json(raw_text)
                if not isinstance(output_data, dict):
                    output_data = {"raw": output_data}
            except Exception:
                output_data = {"response": raw_text[:2000]}

        return RoleResult(
            role_id=role.id,
            role_name=role.name,
            input_data=input_data,
            output_data=output_data or {},
            raw_response=raw_text,
            tokens_used=tokens_used,
            duration_seconds=round(duration, 3),
            success=success,
            error=error,
        )

    def _build_input(
        self,
        role: Role,
        accumulated_outputs: dict[str, dict[str, Any]],
        goal: str,
        round_number: int,
    ) -> dict[str, Any]:
        """Merge __goal__, __round__, and upstream role outputs into one input dict."""
        input_data: dict[str, Any] = {
            "__goal__": goal,
            "__round__": round_number,
        }
        for dep_id in role.depends_on:
            if dep_id in accumulated_outputs:
                input_data[dep_id] = accumulated_outputs[dep_id]
            else:
                logger.warning(
                    "Role '%s' depends_on '%s' but no output found.",
                    role.id,
                    dep_id,
                )
        return input_data

    def _build_system_prompt(self, role: Role) -> str:
        """Append output schema requirement to the role's system prompt."""
        schema_str = json.dumps(role.output_schema, indent=2)
        wrapper = self._role_wrapper.replace("{output_schema}", schema_str)
        return f"{role.system_prompt}\n\n{wrapper}"

    def _parse_and_validate(
        self, raw_text: str, role: Role
    ) -> tuple[dict[str, Any] | None, str | None]:
        """Parse JSON from raw_text and validate against role.output_schema."""
        try:
            data = extract_json(raw_text)
        except ValueError as exc:
            return None, f"JSON extraction failed: {exc}"

        if not isinstance(data, dict):
            return None, f"Expected JSON object, got {type(data).__name__}"

        if role.output_schema:
            try:
                import jsonschema
                jsonschema.validate(instance=data, schema=role.output_schema)
            except ImportError:
                pass
            except jsonschema.ValidationError as exc:
                return data, f"Schema validation error: {exc.message}"
            except jsonschema.SchemaError as exc:
                logger.warning("Invalid output_schema for role '%s': %s", role.id, exc)
                return data, None

        return data, None
