"""The CEO / Founder Agent — designs pipelines and makes staffing decisions."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.config import Config
from core.models import (
    CompanyProfile,
    FounderOutput,
    Pipeline,
    Role,
    RoundResult,
)
from core.utils import extract_json, safe_parse_model
from storage.agent_memory_store import AgentMemoryStore

logger = logging.getLogger(__name__)

_PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"

CEO_AGENT_ID = "__ceo__"
# How many recent rounds to include in full detail; older rounds rely on CEO memory
RECENT_ROUNDS_WINDOW = 3


class FounderAgent:
    """Given goal + history + agent memories + own memory, designs/refines the pipeline."""

    def __init__(
        self,
        llm_client: Any,
        config: Config,
        memory_store: AgentMemoryStore | None = None,
    ) -> None:
        self._llm = llm_client
        self._config = config
        self._memory_store = memory_store
        self._system_prompt = self._load_prompt()

    def _load_prompt(self) -> str:
        path = _PROMPTS_DIR / "founder_system.txt"
        if path.exists():
            return path.read_text(encoding="utf-8")
        return "You are the CEO Agent. Design pipelines. Output ONLY valid JSON."

    async def decide(
        self,
        goal: str,
        round_results: list[RoundResult],
        current_pipeline: Pipeline | None,
        current_round: int = 1,
        company_profile: CompanyProfile | None = None,
        agent_memories_summary: dict[str, dict] | None = None,
        user_feedback: list[str] | None = None,
        board_summary: list[dict] | None = None,
        files_index: list[dict] | None = None,
    ) -> FounderOutput:
        # Load CEO's own memory
        ceo_memory_context = ""
        if self._memory_store:
            ceo_memory_context = self._memory_store.get_context_for_agent(CEO_AGENT_ID)

        user_message = self._build_context(
            goal, round_results, current_pipeline, current_round,
            company_profile, agent_memories_summary, user_feedback,
            ceo_memory_context, board_summary, files_index,
        )
        logger.info("Calling CEO Agent (round %d)", current_round)

        resp = await self._llm.chat(
            system=self._system_prompt,
            messages=[{"role": "user", "content": user_message}],
            model=self._config.FOUNDER_MODEL,
            temperature=0.3,
            max_tokens=self._config.MAX_TOKENS_FOUNDER,
            response_format="json",
        )

        output = await self._parse(
            resp.content, goal, round_results, current_pipeline, current_round,
            company_profile, agent_memories_summary, user_feedback,
            ceo_memory_context,
        )

        # Validate pipeline
        if output.pipeline is not None:
            errors = self._validate_pipeline(output.pipeline)
            if errors:
                logger.warning("Pipeline errors: %s", errors)
                retry_msg = user_message + (
                    "\n\nVALIDATION ERRORS:\n"
                    + "\n".join(f"- {e}" for e in errors)
                    + "\nPlease fix and output corrected JSON."
                )
                resp2 = await self._llm.chat(
                    system=self._system_prompt,
                    messages=[{"role": "user", "content": retry_msg}],
                    model=self._config.FOUNDER_MODEL,
                    temperature=0.3,
                    max_tokens=self._config.MAX_TOKENS_FOUNDER,
                    response_format="json",
                )
                output = await self._parse(
                    resp2.content, goal, round_results, current_pipeline, current_round,
                    company_profile, agent_memories_summary, user_feedback,
                    ceo_memory_context, is_retry=True,
                )

        # Persist CEO's memory
        if self._memory_store:
            self._persist_ceo_memory(output, current_round)

        logger.info("CEO decision: action=%s", output.action)
        return output

    # -- CEO memory persistence ----------------------------------------

    def _persist_ceo_memory(self, output: FounderOutput, round_number: int) -> None:
        """Extract and persist the CEO's own memory updates."""
        entries: list[dict[str, str]] = []

        # Structured memory from output
        for item in output.ceo_memory_update:
            content = item.get("content", "")
            if content:
                entries.append(item)

        # Always record the decision as a memory entry
        decision_summary = (
            f"Round {round_number}: action={output.action}. "
            f"{output.reasoning[:200]}"
        )
        entries.append({"content": decision_summary, "category": "decision"})

        if output.modifications_summary:
            entries.append({
                "content": f"Round {round_number} changes: {output.modifications_summary}",
                "category": "decision",
            })

        # Persist
        self._memory_store.load(CEO_AGENT_ID, agent_name="CEO")
        self._memory_store.add_entries(CEO_AGENT_ID, round_number, entries)

        if output.ceo_self_summary:
            self._memory_store.update_self_summary(CEO_AGENT_ID, output.ceo_self_summary)

        self._memory_store.set_last_active_round(CEO_AGENT_ID, round_number)

    # -- Context building ----------------------------------------------

    def _build_context(
        self,
        goal: str,
        round_results: list[RoundResult],
        current_pipeline: Pipeline | None,
        current_round: int,
        company_profile: CompanyProfile | None = None,
        agent_memories: dict[str, dict] | None = None,
        user_feedback: list[str] | None = None,
        ceo_memory_context: str = "",
        board_summary: list[dict] | None = None,
        files_index: list[dict] | None = None,
    ) -> str:
        ctx: dict[str, Any] = {"goal": goal, "current_round": current_round}

        # CEO's own memory
        if ceo_memory_context:
            ctx["your_memory"] = ceo_memory_context

        if company_profile:
            ctx["company_profile"] = {
                "name": company_profile.name,
                "mission": company_profile.mission,
                "constraints": company_profile.constraints,
                "values": company_profile.values,
                "context": company_profile.context,
            }

        ctx["current_pipeline"] = (
            json.loads(current_pipeline.model_dump_json()) if current_pipeline else None
        )
        if agent_memories:
            # Filter out CEO from the roster
            ctx["agent_roster"] = {
                k: v for k, v in agent_memories.items() if k != CEO_AGENT_ID
            }

        # Only send recent rounds in detail; older rounds are in CEO memory
        if round_results:
            recent = round_results[-RECENT_ROUNDS_WINDOW:]
            ctx["recent_round_results"] = [self._summarise(r) for r in recent]
            if len(round_results) > RECENT_ROUNDS_WINDOW:
                ctx["older_rounds_count"] = len(round_results) - RECENT_ROUNDS_WINDOW
                ctx["note"] = (
                    f"You have {len(round_results)} total rounds. "
                    f"Only the last {RECENT_ROUNDS_WINDOW} are shown in detail. "
                    "Refer to your_memory for earlier context."
                )

        if board_summary:
            ctx["shared_board"] = board_summary
        if files_index:
            ctx["shared_files"] = files_index

        if user_feedback:
            ctx["user_feedback"] = user_feedback

        return "Here is the current system context. Make your decision now:\n\n" + json.dumps(
            ctx, indent=2, default=str
        )

    @staticmethod
    def _summarise(r: RoundResult) -> dict:
        return {
            "round_number": r.round_number,
            "pipeline_version": r.pipeline_version,
            "founder_action": r.founder_action,
            "role_results": [
                {
                    "role_id": rr.role_id,
                    "role_name": rr.role_name,
                    "success": rr.success,
                    "output": rr.output_data if rr.success else {"error": rr.error},
                }
                for rr in r.role_results
            ],
            "total_tokens": r.total_tokens,
        }

    # -- Parsing -------------------------------------------------------

    async def _parse(
        self,
        raw: str,
        goal: str,
        round_results: list[RoundResult],
        pipeline: Pipeline | None,
        current_round: int,
        company_profile: CompanyProfile | None = None,
        agent_memories: dict[str, dict] | None = None,
        user_feedback: list[str] | None = None,
        ceo_memory_context: str = "",
        is_retry: bool = False,
    ) -> FounderOutput:
        try:
            data = extract_json(raw)
            if not isinstance(data, dict):
                raise ValueError(f"Expected dict, got {type(data).__name__}")

            if "pipeline" in data and data["pipeline"] is not None:
                p = data["pipeline"]
                now = datetime.now(timezone.utc).isoformat()
                p.setdefault("created_at", now)
                p.setdefault("modified_at", now)
                p.setdefault("version", (pipeline.version + 1) if pipeline else 1)

            instance, error = safe_parse_model(FounderOutput, data)
            if instance:
                return instance
            raise ValueError(f"Validation: {error}")

        except Exception as exc:
            if is_retry:
                logger.error("CEO parse failed on retry: %s", exc)
                return self._fallback(pipeline, current_round, str(exc))

            logger.warning("CEO parse failed (%s). Retrying.", exc)
            retry_msg = self._build_context(
                goal, round_results, pipeline, current_round,
                company_profile, agent_memories, user_feedback, ceo_memory_context,
            ) + f"\n\nParse error: {exc}\nOutput ONLY valid JSON."

            resp = await self._llm.chat(
                system=self._system_prompt,
                messages=[{"role": "user", "content": retry_msg}],
                model=self._config.FOUNDER_MODEL,
                temperature=0.1,
                max_tokens=self._config.MAX_TOKENS_FOUNDER,
                response_format="json",
            )
            return await self._parse(
                resp.content, goal, round_results, pipeline, current_round,
                company_profile, agent_memories, user_feedback, ceo_memory_context,
                is_retry=True,
            )

    # -- Validation ----------------------------------------------------

    @staticmethod
    def _validate_pipeline(pipeline: Pipeline) -> list[str]:
        errors: list[str] = []
        role_ids = {r.id for r in pipeline.roles}

        if not pipeline.roles:
            errors.append("No roles defined.")
        if not pipeline.execution_order:
            errors.append("No execution_order.")

        for rid in pipeline.execution_order:
            if rid not in role_ids:
                errors.append(f"execution_order references unknown '{rid}'")

        for role in pipeline.roles:
            if role.id not in pipeline.execution_order:
                errors.append(f"Role '{role.id}' not in execution_order.")
            for dep in role.depends_on:
                if dep not in role_ids:
                    errors.append(f"'{role.id}' depends on unknown '{dep}'")
                else:
                    try:
                        if pipeline.execution_order.index(dep) >= pipeline.execution_order.index(role.id):
                            errors.append(f"'{role.id}' depends on '{dep}' which comes after it.")
                    except ValueError:
                        pass
        return errors

    # -- Fallback ------------------------------------------------------

    @staticmethod
    def _fallback(pipeline: Pipeline | None, current_round: int, error: str) -> FounderOutput:
        if pipeline:
            return FounderOutput(
                action="modify",
                pipeline=pipeline,
                reasoning=f"Fallback (round {current_round}): {error}. Retaining pipeline.",
                modifications_summary="No changes — fallback due to parse error.",
            )

        minimal = Role(
            id="general_assistant",
            name="General Assistant",
            description="Provides a comprehensive response.",
            system_prompt="You are an expert assistant. Be thorough.",
            input_schema={"type": "object", "properties": {"__goal__": {"type": "string"}}, "required": ["__goal__"]},
            output_schema={"type": "object", "properties": {"response": {"type": "string"}}, "required": ["response"]},
        )
        return FounderOutput(
            action="define",
            pipeline=Pipeline(version=1, roles=[minimal], execution_order=["general_assistant"]),
            reasoning=f"Fallback pipeline: {error}",
        )
