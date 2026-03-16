"""Central orchestrator — coordinates CEO, pipeline, storage, and UI."""

from __future__ import annotations

import inspect
import logging
from datetime import datetime, timezone
from typing import Any

from core.config import Config
from core.models import (
    CompanyProfile,
    FounderOutput,
    LoopState,
    Pipeline,
    RoundResult,
    StaffingChange,
)
from engine.founder_agent import FounderAgent
from engine.pipeline_runner import PipelineRunner
from engine.role_executor import RoleExecutor
from storage.agent_memory_store import AgentMemoryStore
from storage.board import SharedBoard
from storage.round_store import RoundStore
from storage.shared_files import SharedFiles

logger = logging.getLogger(__name__)


async def _ui(method: Any, *args: Any, **kwargs: Any) -> None:
    """Call a UI method, awaiting if async."""
    result = method(*args, **kwargs)
    if inspect.isawaitable(result):
        await result


class LoopController:
    """Manages the outer agent loop with company profile and agent memory."""

    def __init__(
        self,
        config: Config,
        fail_fast: bool = False,
        no_color: bool = False,
        ui: Any = None,
    ) -> None:
        self._config = config

        if ui is not None:
            self._ui = ui
        else:
            from ui.console import ConsoleUI
            self._ui = ConsoleUI(no_color=no_color)

        # LLM backend
        if config.BACKEND == "openai_compat":
            from llm.openai_compat_client import OpenAICompatClient
            self._llm = OpenAICompatClient(config)
        elif config.BACKEND == "anthropic":
            from llm.anthropic_client import AnthropicClient
            self._llm = AnthropicClient(config)
        else:
            from llm.claude_code_client import ClaudeCodeClient
            self._llm = ClaudeCodeClient(config)

        self._memory_store = AgentMemoryStore(config.ROUNDS_DIR)
        self._board = SharedBoard(config.ROUNDS_DIR)
        self._shared_files = SharedFiles(config.COMPANY_DIR)
        self._founder = FounderAgent(self._llm, config, memory_store=self._memory_store)
        self._executor = RoleExecutor(
            self._llm, config,
            memory_store=self._memory_store,
            board=self._board,
            shared_files=self._shared_files,
        )
        self._runner = PipelineRunner(self._executor, self._ui, fail_fast=fail_fast)
        self._storage = RoundStore(config.ROUNDS_DIR)
        self._company_profile: CompanyProfile | None = None
        self._feedback_queue: list[str] = []

    # -- User feedback -------------------------------------------------

    def inject_user_feedback(self, message: str) -> None:
        self._feedback_queue.append(message)

    def _consume_feedback(self) -> list[str]:
        msgs = list(self._feedback_queue)
        self._feedback_queue.clear()
        return msgs

    # -- Main loop -----------------------------------------------------

    async def run(self, goal: str, max_rounds: int) -> LoopState:
        state = LoopState(goal=goal, max_rounds=max_rounds)

        self._company_profile = self._storage.load_company_profile()
        if self._company_profile is None:
            self._company_profile = CompanyProfile(goal=goal)
            self._storage.save_company_profile(self._company_profile)

        await _ui(self._ui.show_banner, goal, self._config)

        try:
            while state.current_round <= state.max_rounds:
                rnd = state.current_round
                logger.info("=== Round %d / %d ===", rnd, max_rounds)
                started_at = datetime.now(timezone.utc)
                state.status = "running"

                # CEO phase
                agent_roster = self._memory_store.get_all_memories_summary()
                feedback = self._consume_feedback()
                board_summary = self._board.read_as_dict(rnd)
                files_index = self._shared_files.get_index_as_dict()

                founder_out = await self._founder.decide(
                    goal=goal,
                    round_results=state.round_results,
                    current_pipeline=state.pipeline,
                    current_round=rnd,
                    company_profile=self._company_profile,
                    agent_memories_summary=agent_roster,
                    user_feedback=feedback,
                    board_summary=board_summary,
                    files_index=files_index,
                )
                await _ui(self._ui.show_founder_decision, founder_out, round_number=rnd)

                if founder_out.staffing_changes:
                    self._apply_staffing(founder_out.staffing_changes, founder_out.pipeline, rnd)
                if founder_out.company_profile_updates:
                    self._apply_profile_updates(founder_out.company_profile_updates)

                # Done?
                if founder_out.action == "done":
                    state.status = "done"
                    state.final_output = founder_out.final_output or ""
                    rr = self._build_round(rnd, state.pipeline or Pipeline(version=0), [], founder_out, started_at)
                    state.round_results.append(rr)
                    self._storage.save_round(rr)
                    await _ui(self._ui.show_final_output, state.final_output)
                    break

                # Pipeline update
                old_pipeline = state.pipeline
                if founder_out.pipeline is None:
                    logger.error("CEO gave no pipeline. Retrying.")
                    founder_out = await self._founder.decide(
                        goal=goal, round_results=state.round_results,
                        current_pipeline=state.pipeline, current_round=rnd,
                        company_profile=self._company_profile,
                        agent_memories_summary=agent_roster,
                    )
                    if founder_out.pipeline is None:
                        state.status = "error"
                        break

                state.pipeline = founder_out.pipeline

                # Init memory for new hires
                for role in state.pipeline.roles:
                    mem = self._memory_store.load(role.id, agent_name=role.name)
                    if mem.hired_at_round == 1 and rnd > 1:
                        mem.hired_at_round = rnd
                        self._memory_store.save(role.id)

                self._storage.save_pipeline(state.pipeline)

                if founder_out.action == "modify" and old_pipeline:
                    await _ui(self._ui.show_pipeline_diff, old_pipeline, state.pipeline)

                await _ui(self._ui.show_system_status,
                          round_number=rnd, max_rounds=max_rounds,
                          pipeline=state.pipeline, status=state.status)

                # Execute pipeline (Ralph Loop)
                await _ui(self._ui.show_round_start, rnd, state.pipeline)
                role_results = await self._runner.run_round(state.pipeline, goal, rnd)

                rr = self._build_round(rnd, state.pipeline, role_results, founder_out, started_at, goal)
                state.round_results.append(rr)
                self._storage.save_round(rr)
                self._memory_store.save_all()
                self._board.prune(rnd)

                await _ui(self._ui.show_round_complete, rr)
                state.current_round += 1
            else:
                state.status = "max_rounds_reached"
                await _ui(self._ui.show_max_rounds_warning, max_rounds)

        except KeyboardInterrupt:
            await _ui(self._ui.print, "Interrupted. Saving state.")
            self._memory_store.save_all()
            state.status = "error"
        except Exception as exc:
            await _ui(self._ui.show_error, exc)
            self._memory_store.save_all()
            logger.exception("Unhandled exception in LoopController.run()")
            state.status = "error"

        return state

    # -- Helpers -------------------------------------------------------

    def _build_round(
        self, rnd: int, pipeline: Pipeline, results: list,
        founder: FounderOutput, started_at: datetime, goal: str = "",
    ) -> RoundResult:
        return RoundResult(
            round_number=rnd,
            pipeline_version=pipeline.version,
            goal=goal,
            role_results=results,
            founder_reasoning=founder.reasoning,
            founder_action=founder.action,
            final_output=founder.final_output,
            started_at=started_at,
            completed_at=datetime.now(timezone.utc),
            total_tokens=sum(r.tokens_used for r in results),
        )

    def _apply_staffing(self, changes: list[StaffingChange], pipeline: Pipeline | None, rnd: int) -> None:
        for c in changes:
            reason = c.reason or "(no reason given)"
            logger.info("Staffing: %s '%s' — %s", c.action, c.agent_id, reason)
            mem = self._memory_store.load(c.agent_id)
            mem.add_entry(rnd, f"{c.action.upper()} by CEO: {reason}", "decision")

            if c.action == "hire":
                mem.status = "active"
                mem.hired_at_round = rnd
            elif c.action in ("suspend", "reactivate", "terminate"):
                mem.status = c.action if c.action != "reactivate" else "active"  # type: ignore
                if pipeline:
                    role = pipeline.role_by_id(c.agent_id)
                    if role:
                        role.status = mem.status

            self._memory_store.save(c.agent_id)

    def _apply_profile_updates(self, updates: dict) -> None:
        if not self._company_profile:
            return
        for key, val in updates.items():
            if hasattr(self._company_profile, key) and key not in ("goal", "created_at"):
                setattr(self._company_profile, key, val)
        self._company_profile.updated_at = datetime.now(timezone.utc)
        self._storage.save_company_profile(self._company_profile)
