"""
founder_agent.py — The Founder Agent implementation.
Reads goal + accumulated history, calls LLM, returns FounderOutput.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from config import Config
from llm_client import LLMClient
from models import FounderOutput, Pipeline, RoundResult
from utils import extract_json, safe_parse_model

logger = logging.getLogger(__name__)

_PROMPTS_DIR = Path(__file__).parent / "prompts"


class FounderAgent:
    """
    The meta-orchestrator. Given the goal and accumulated history,
    it designs or refines the pipeline and decides when work is done.
    """

    def __init__(self, llm_client: LLMClient, config: Config) -> None:
        self._llm = llm_client
        self._config = config
        self._system_prompt: str = self._load_system_prompt()

    def _load_system_prompt(self) -> str:
        prompt_path = _PROMPTS_DIR / "founder_system.txt"
        if prompt_path.exists():
            return prompt_path.read_text(encoding="utf-8")
        # Inline fallback (should not normally be needed)
        return (
            "You are the Founder Agent. Design pipelines to achieve the goal. "
            "Output ONLY valid JSON matching FounderOutput schema."
        )

    async def decide(
        self,
        goal: str,
        round_results: list[RoundResult],
        current_pipeline: Pipeline | None,
        current_round: int = 1,
    ) -> FounderOutput:
        """
        Main entry point. Builds context, calls LLM, parses FounderOutput.

        Args:
            goal: The human's original goal string.
            round_results: All RoundResult objects from prior rounds.
            current_pipeline: The currently active Pipeline, or None.
            current_round: Which round number is about to run.

        Returns:
            A validated FounderOutput object.
        """
        user_message = self._build_context_message(
            goal, round_results, current_pipeline, current_round
        )
        logger.info("Calling Founder Agent (round %d)…", current_round)

        llm_response = await self._llm.chat(
            system=self._system_prompt,
            messages=[{"role": "user", "content": user_message}],
            model=self._config.FOUNDER_MODEL,
            temperature=0.3,  # Lower temp for structured decision-making
            max_tokens=self._config.MAX_TOKENS_FOUNDER,
            response_format="json",
        )

        founder_output = await self._parse_response(
            llm_response.content, goal, round_results, current_pipeline, current_round
        )

        # Validate the pipeline if one was provided
        if founder_output.pipeline is not None:
            errors = self._validate_pipeline(founder_output.pipeline)
            if errors:
                logger.warning("Pipeline validation errors: %s", errors)
                # Attempt one more retry with the errors injected
                retry_msg = user_message + (
                    f"\n\nPREVIOUS RESPONSE HAD VALIDATION ERRORS:\n"
                    + "\n".join(f"- {e}" for e in errors)
                    + "\n\nPlease fix these errors and output corrected JSON."
                )
                llm_response2 = await self._llm.chat(
                    system=self._system_prompt,
                    messages=[{"role": "user", "content": retry_msg}],
                    model=self._config.FOUNDER_MODEL,
                    temperature=0.3,
                    max_tokens=self._config.MAX_TOKENS_FOUNDER,
                    response_format="json",
                )
                founder_output = await self._parse_response(
                    llm_response2.content,
                    goal,
                    round_results,
                    current_pipeline,
                    current_round,
                    is_retry=True,
                )

        logger.info("Founder decision: action=%s", founder_output.action)
        return founder_output

    async def _parse_response(
        self,
        raw_text: str,
        goal: str,
        round_results: list[RoundResult],
        current_pipeline: Pipeline | None,
        current_round: int,
        is_retry: bool = False,
    ) -> FounderOutput:
        """Extract JSON and parse into FounderOutput, with one retry on failure."""
        try:
            data = extract_json(raw_text)
            if not isinstance(data, dict):
                raise ValueError(f"Expected JSON object, got {type(data).__name__}")

            # Inject pipeline timestamps if missing (Founder often omits them)
            if "pipeline" in data and data["pipeline"] is not None:
                pipe_data = data["pipeline"]
                from datetime import datetime, timezone, timezone
                if "created_at" not in pipe_data:
                    pipe_data["created_at"] = datetime.now(timezone.utc).isoformat()
                if "modified_at" not in pipe_data:
                    pipe_data["modified_at"] = datetime.now(timezone.utc).isoformat()
                if "version" not in pipe_data:
                    pipe_data["version"] = (
                        (current_pipeline.version + 1) if current_pipeline else 1
                    )

            instance, error = safe_parse_model(FounderOutput, data)
            if instance is not None:
                return instance
            raise ValueError(f"Pydantic validation failed: {error}")

        except Exception as exc:
            if is_retry:
                logger.error("Founder parse failed on retry: %s", exc)
                # Return a safe default to keep the loop alive
                return self._fallback_output(current_pipeline, current_round, str(exc))

            logger.warning("Founder parse failed (%s). Retrying with schema reminder…", exc)
            retry_msg = self._build_context_message(
                goal, round_results, current_pipeline, current_round
            ) + (
                f"\n\nYour previous response could not be parsed as valid JSON: {exc}\n"
                "Output ONLY the raw JSON object with no additional text."
            )
            llm_response = await self._llm.chat(
                system=self._system_prompt,
                messages=[{"role": "user", "content": retry_msg}],
                model=self._config.FOUNDER_MODEL,
                temperature=0.1,
                max_tokens=self._config.MAX_TOKENS_FOUNDER,
                response_format="json",
            )
            return await self._parse_response(
                llm_response.content,
                goal,
                round_results,
                current_pipeline,
                current_round,
                is_retry=True,
            )

    def _build_context_message(
        self,
        goal: str,
        round_results: list[RoundResult],
        current_pipeline: Pipeline | None,
        current_round: int,
    ) -> str:
        """Build the user message containing goal + full context for the Founder."""
        context: dict = {
            "goal": goal,
            "current_round": current_round,
            "current_pipeline": (
                json.loads(current_pipeline.model_dump_json())
                if current_pipeline is not None
                else None
            ),
            "round_results": [
                self._summarise_round(r) for r in round_results
            ],
        }
        return (
            "Here is the current system context. Make your decision now:\n\n"
            + json.dumps(context, indent=2, default=str)
        )

    def _summarise_round(self, r: RoundResult) -> dict:
        """Produce a condensed summary of a RoundResult for the Founder's context."""
        role_summaries = []
        for rr in r.role_results:
            role_summaries.append(
                {
                    "role_id": rr.role_id,
                    "role_name": rr.role_name,
                    "success": rr.success,
                    "output": rr.output_data if rr.success else {"error": rr.error},
                }
            )
        return {
            "round_number": r.round_number,
            "pipeline_version": r.pipeline_version,
            "founder_action": r.founder_action,
            "role_results": role_summaries,
            "total_tokens": r.total_tokens,
        }

    def _validate_pipeline(self, pipeline: Pipeline) -> list[str]:
        """
        Validate pipeline internal consistency.
        Returns a list of error strings (empty = valid).
        """
        errors: list[str] = []
        role_ids = {r.id for r in pipeline.roles}

        if not pipeline.roles:
            errors.append("Pipeline has no roles defined.")

        if not pipeline.execution_order:
            errors.append("Pipeline has no execution_order defined.")

        for role_id in pipeline.execution_order:
            if role_id not in role_ids:
                errors.append(
                    f"execution_order references unknown role ID: '{role_id}'"
                )

        for role in pipeline.roles:
            if role.id not in pipeline.execution_order:
                errors.append(
                    f"Role '{role.id}' is defined but not in execution_order."
                )
            for dep in role.depends_on:
                if dep not in role_ids:
                    errors.append(
                        f"Role '{role.id}' depends_on unknown role ID: '{dep}'"
                    )
                else:
                    # Check dep comes before this role in execution_order
                    try:
                        dep_idx = pipeline.execution_order.index(dep)
                        role_idx = pipeline.execution_order.index(role.id)
                        if dep_idx >= role_idx:
                            errors.append(
                                f"Role '{role.id}' depends_on '{dep}' "
                                f"but '{dep}' appears after it in execution_order."
                            )
                    except ValueError:
                        pass  # Already reported above

        return errors

    def _fallback_output(
        self, current_pipeline: Pipeline | None, current_round: int, error: str
    ) -> FounderOutput:
        """
        Returns a safe FounderOutput when parsing completely fails.
        Preserves the current pipeline if available, or creates a minimal one.
        """
        from datetime import datetime, timezone, timezone
        from models import Role

        if current_pipeline is not None:
            return FounderOutput(
                action="modify",
                pipeline=current_pipeline,
                reasoning=f"Parse failure fallback (round {current_round}): {error}. Retaining existing pipeline.",
                final_output=None,
                modifications_summary="No changes — fallback due to parse error.",
            )

        # Create a minimal single-role pipeline as absolute fallback
        minimal_role = Role(
            id="general_assistant",
            name="General Assistant",
            description="Provides a comprehensive response to the goal.",
            system_prompt=(
                "You are an expert general assistant. "
                "Provide a thorough, well-structured response to the task given to you. "
                "Think carefully and be comprehensive."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "__goal__": {"type": "string"},
                    "__round__": {"type": "integer"},
                },
                "required": ["__goal__"],
            },
            output_schema={
                "type": "object",
                "properties": {
                    "response": {
                        "type": "string",
                        "description": "Complete response to the goal",
                    }
                },
                "required": ["response"],
            },
            depends_on=[],
            temperature=0.7,
        )
        fallback_pipeline = Pipeline(
            version=1,
            roles=[minimal_role],
            execution_order=["general_assistant"],
            created_at=datetime.now(timezone.utc),
            modified_at=datetime.now(timezone.utc),
        )
        return FounderOutput(
            action="define",
            pipeline=fallback_pipeline,
            reasoning=f"Fallback pipeline created due to parse error: {error}",
            final_output=None,
            modifications_summary=None,
        )
