"""Executes a single Role as an LLM call with Ralph Loop memory integration."""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any

import jsonschema

from core.config import Config
from core.models import Role, RoleResult
from core.utils import extract_json
from storage.agent_memory_store import AgentMemoryStore
from storage.board import SharedBoard
from storage.shared_files import SharedFiles

logger = logging.getLogger(__name__)

_PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"


class RoleExecutor:
    """
    Executes a single Role. Supports text-only and tool-enabled modes.
    Injects agent memory (Ralph Loop) + shared board, extracts updates for both.
    """

    def __init__(
        self,
        llm_client: Any,
        config: Config,
        memory_store: AgentMemoryStore | None = None,
        board: SharedBoard | None = None,
        shared_files: SharedFiles | None = None,
    ) -> None:
        self._llm = llm_client
        self._config = config
        self._memory_store = memory_store
        self._board = board
        self._shared_files = shared_files
        self._role_wrapper = self._load_role_wrapper()

    def _load_role_wrapper(self) -> str:
        path = _PROMPTS_DIR / "role_wrapper.txt"
        if path.exists():
            return path.read_text(encoding="utf-8")
        return (
            "---\nOUTPUT REQUIREMENT:\n"
            "You MUST respond with ONLY a valid JSON object matching this schema:\n"
            "{output_schema}\nNo text outside the JSON object.\n---"
        )

    # -- Main entry point ----------------------------------------------

    async def execute(
        self,
        role: Role,
        accumulated_outputs: dict[str, dict[str, Any]],
        goal: str,
        round_number: int,
    ) -> RoleResult:
        input_data = self._build_input(role, accumulated_outputs, goal, round_number)
        access = set(getattr(role, "access", None) or ["goal", "memory", "board", "files"])

        # Inject layers based on access control
        if "memory" in access and self._memory_store:
            ctx = self._memory_store.get_context_for_agent(role.id)
            if ctx:
                input_data["__my_memory__"] = ctx

        if "board" in access and self._board:
            board_ctx = self._board.read_as_context(round_number)
            if board_ctx:
                input_data["__board__"] = board_ctx

        if "files" in access and self._shared_files:
            files_ctx = self._shared_files.get_index_as_context()
            if files_ctx:
                input_data["__shared_files__"] = files_ctx

        user_message = json.dumps(input_data, indent=2, default=str)
        logger.info("Executing role '%s' (round %d)", role.id, round_number)
        start = time.monotonic()

        # All agents get tools by default (if LLM backend supports it)
        if hasattr(self._llm, "chat_with_tools"):
            result = await self._execute_with_tools(role, input_data, user_message, start)
        else:
            result = await self._execute_text_only(role, input_data, user_message, start)

        if result.success:
            # Persist private memory
            if self._memory_store:
                self._persist_memory(role, result, round_number)
            # Post to shared board
            if self._board:
                self._post_to_board(role, result, round_number)
            # Publish files
            if self._shared_files:
                self._publish_files(role, result, round_number)

        return result

    def _post_to_board(self, role: Role, result: RoleResult, round_number: int) -> None:
        """Extract _board_update from output and post to shared board."""
        output = result.output_data
        board_data = output.pop("_board_update", None)
        if board_data and isinstance(board_data, dict):
            self._board.post(round_number, role.id, role.name, board_data)
            logger.info("Agent '%s' posted to board (%d fields)", role.id, len(board_data))

    def _publish_files(self, role: Role, result: RoleResult, round_number: int) -> None:
        """Extract _file_publish from output and write to shared files."""
        output = result.output_data
        files = output.pop("_file_publish", None)
        if not files or not isinstance(files, list):
            return
        for item in files:
            if not isinstance(item, dict):
                continue
            path = item.get("path", "")
            content = item.get("content", "")
            if not path or not content:
                continue
            self._shared_files.publish(
                path=path,
                content=content,
                description=item.get("description", ""),
                published_by=role.id,
                round_number=round_number,
            )

    # -- Tool-enabled execution ----------------------------------------

    async def _execute_with_tools(
        self, role: Role, input_data: dict, user_message: str, start: float
    ) -> RoleResult:
        system_prompt = self._build_system_prompt(role)
        # Agent works in the company's shared/ directory, not the AutoCEO project root
        work_dir = getattr(self._config, "COMPANY_DIR", None)
        if work_dir:
            work_dir = Path(work_dir) / "shared"
            work_dir.mkdir(parents=True, exist_ok=True)
        system_prompt += (
            f"\n\nYou have full tool access. "
            f"Working directory: {work_dir or '.'}\n"
            f"You can use Read, Write, Edit, Bash, Glob, Grep, WebFetch, WebSearch tools.\n"
            f"Use them to research, read code, write files, run commands, etc.\n"
            f"Clone repos into this directory. Write output files here.\n"
            f"When done, output a JSON summary of what you accomplished."
        )

        try:
            resp = await self._llm.chat_with_tools(
                system=system_prompt,
                messages=[{"role": "user", "content": user_message}],
                model=self._config.CLAUDE_MODEL,
                temperature=role.temperature,
                max_tokens=self._config.MAX_TOKENS_PER_ROLE,
                response_format="json",
                working_dir=str(work_dir) if work_dir else None,
            )
        except Exception as exc:
            return self._error_result(role, input_data, start, f"Tool LLM failed: {exc}")

        output: dict[str, Any] | None = None
        try:
            output = extract_json(resp.content)
            if not isinstance(output, dict):
                output = {"result": output}
        except ValueError:
            output = {"summary": resp.content[:3000]}

        return RoleResult(
            role_id=role.id,
            role_name=role.name,
            input_data=input_data,
            output_data=output or {},
            raw_response=resp.content,
            tokens_used=resp.total_tokens,
            duration_seconds=round(time.monotonic() - start, 3),
            success=True,
        )

    # -- Text-only execution -------------------------------------------

    async def _execute_text_only(
        self, role: Role, input_data: dict, user_message: str, start: float
    ) -> RoleResult:
        system_prompt = self._build_system_prompt(role)

        try:
            resp = await self._llm.chat(
                system=system_prompt,
                messages=[{"role": "user", "content": user_message}],
                model=self._config.CLAUDE_MODEL,
                temperature=role.temperature,
                max_tokens=self._config.MAX_TOKENS_PER_ROLE,
                response_format="json",
            )
        except Exception as exc:
            return self._error_result(role, input_data, start, f"LLM failed: {exc}")

        duration = time.monotonic() - start
        tokens = resp.total_tokens
        raw = resp.content

        output, error = self._parse_and_validate(raw, role)

        # One retry on validation failure
        if error is not None:
            logger.warning("Role '%s' validation failed: %s. Retrying.", role.id, error)
            try:
                retry_resp = await self._llm.chat(
                    system=system_prompt,
                    messages=[
                        {"role": "user", "content": user_message},
                        {"role": "assistant", "content": raw},
                        {"role": "user", "content": f"Error: {error}\nOutput corrected JSON only."},
                    ],
                    model=self._config.CLAUDE_MODEL,
                    temperature=max(0.0, role.temperature - 0.2),
                    max_tokens=self._config.MAX_TOKENS_PER_ROLE,
                    response_format="json",
                )
                tokens += retry_resp.total_tokens
                duration = time.monotonic() - start
                raw = retry_resp.content
                output, error = self._parse_and_validate(raw, role)
            except Exception as exc:
                error = f"Retry failed: {exc}"

        success = error is None
        if not success and output is None:
            try:
                output = extract_json(raw)
                if not isinstance(output, dict):
                    output = {"raw": output}
            except Exception:
                output = {"response": raw[:2000]}

        return RoleResult(
            role_id=role.id,
            role_name=role.name,
            input_data=input_data,
            output_data=output or {},
            raw_response=raw,
            tokens_used=tokens,
            duration_seconds=round(duration, 3),
            success=success,
            error=error,
        )

    # -- Helpers -------------------------------------------------------

    def _build_input(
        self, role: Role, accumulated: dict[str, dict[str, Any]], goal: str, round_number: int
    ) -> dict[str, Any]:
        data: dict[str, Any] = {"__goal__": goal, "__round__": round_number}
        # depends_on data is same-round public output — only pass if agent has board access
        access = set(getattr(role, "access", None) or ["goal", "memory", "board", "files"])
        if "board" in access:
            for dep_id in role.depends_on:
                if dep_id in accumulated:
                    data[dep_id] = accumulated[dep_id]
        return data

    def _build_system_prompt(self, role: Role) -> str:
        schema_str = json.dumps(role.output_schema, indent=2)
        wrapper = self._role_wrapper.replace("{output_schema}", schema_str)
        access = set(getattr(role, "access", None) or ["goal", "memory", "board", "files"])
        extra = ""

        if "memory" in access and self._memory_store:
            extra += (
                "\n\n--- MEMORY (private, only you can read) ---\n"
                "Your previous memories are in __my_memory__ in the input.\n"
                "To save new memories, include in your output:\n"
                '- "_memory_update": [{"content": "...", "category": "observation|learning|todo|decision|blocker"}]\n'
                '- "_self_summary": brief self-description for future rounds\n'
                "--- END MEMORY ---"
            )
        if "board" in access and self._board:
            extra += (
                "\n\n--- SHARED BOARD (team's public workspace) ---\n"
                "The board (__board__ in input) shows what your teammates posted recently.\n"
                "To share your key findings/outputs with the team, include in your output:\n"
                '- "_board_update": {"key": "value", ...} — a dict of what you want to share\n'
                "Only post what's useful for others. Don't dump your entire output.\n"
                "The board is a sliding window — old entries are pruned automatically.\n"
                "--- END BOARD ---"
            )
        if "files" in access and self._shared_files:
            extra += (
                "\n\n--- SHARED FILES (team's public assets) ---\n"
                "The file index (__shared_files__ in input) lists all published files.\n"
                "To publish a file for the team, include in your output:\n"
                '- "_file_publish": [{"path": "report.md", "description": "...", "content": "..."}]\n'
                "Files persist across rounds. Use this for reports, code, data, etc.\n"
                "--- END FILES ---"
            )

        max_iter = getattr(role, "max_iterations", 1) or 1
        if max_iter > 1:
            extra += (
                f"\n\n--- ITERATION CONTROL ---\n"
                f"You can iterate up to {max_iter} times before your results go downstream.\n"
                'Include "_status": "working" in your output to continue iterating.\n'
                'Include "_status": "done" (or omit it) when you are satisfied with your work.\n'
                "Each iteration you will see your updated memory from the previous iteration.\n"
                "Use this to: research deeper, verify findings, refine your output.\n"
                "Only post to _board_update and _file_publish when _status is 'done'.\n"
                "--- END ITERATION ---"
            )

        return f"{role.system_prompt}\n\n{wrapper}{extra}"

    def _parse_and_validate(self, raw: str, role: Role) -> tuple[dict | None, str | None]:
        try:
            data = extract_json(raw)
        except ValueError as exc:
            return None, f"JSON extraction failed: {exc}"
        if not isinstance(data, dict):
            return None, f"Expected dict, got {type(data).__name__}"
        if role.output_schema:
            try:
                jsonschema.validate(instance=data, schema=role.output_schema)
            except jsonschema.ValidationError as exc:
                return data, f"Schema validation: {exc.message}"
            except jsonschema.SchemaError:
                pass
        return data, None

    def _persist_memory(self, role: Role, result: RoleResult, round_number: int) -> None:
        output = result.output_data
        updates: list[dict[str, str]] = []

        raw = output.pop("_memory_update", None)
        if raw:
            if isinstance(raw, list):
                for item in raw:
                    if isinstance(item, dict):
                        updates.append(item)
                    elif isinstance(item, str):
                        updates.append({"content": item, "category": "observation"})
            elif isinstance(raw, str):
                updates.append({"content": raw, "category": "observation"})

        summary = output.pop("_self_summary", None)
        if summary and isinstance(summary, str):
            self._memory_store.update_self_summary(role.id, summary)

        if updates:
            self._memory_store.add_entries(role.id, round_number, updates)
            result.memory_updates = updates

        self._memory_store.set_last_active_round(role.id, round_number)

    @staticmethod
    def _error_result(role: Role, input_data: dict, start: float, error: str) -> RoleResult:
        return RoleResult(
            role_id=role.id,
            role_name=role.name,
            input_data=input_data,
            duration_seconds=round(time.monotonic() - start, 3),
            success=False,
            error=error,
        )
