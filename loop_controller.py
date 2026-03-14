"""
loop_controller.py — Central orchestrator of the agent loop.
Coordinates Founder Agent, Pipeline Runner, Storage, and Console UI.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone, timezone

from config import Config
from console_ui import ConsoleUI
from founder_agent import FounderAgent
from models import FounderOutput, LoopState, Pipeline, RoundResult
from pipeline_runner import PipelineRunner
from role_executor import RoleExecutor
from storage import Storage

logger = logging.getLogger(__name__)


class LoopController:
    """
    Manages the outer agent loop: round lifecycle, termination conditions,
    state persistence, and coordination between Founder and Pipeline.
    """

    def __init__(
        self,
        config: Config,
        fail_fast: bool = False,
        no_color: bool = False,
    ) -> None:
        self._config = config
        self._ui = ConsoleUI(no_color=no_color)

        # Select LLM backend
        if config.BACKEND == "openai_compat":
            from openai_compat_client import OpenAICompatClient
            self._llm = OpenAICompatClient(config)
        elif config.BACKEND == "anthropic":
            from llm_client import LLMClient
            self._llm = LLMClient(config)
        else:
            from claude_code_client import ClaudeCodeClient
            self._llm = ClaudeCodeClient(config)

        self._founder = FounderAgent(self._llm, config)
        self._executor = RoleExecutor(self._llm, config)
        self._runner = PipelineRunner(self._executor, self._ui, fail_fast=fail_fast)
        self._storage = Storage(config.ROUNDS_DIR)

    async def run(self, goal: str, max_rounds: int) -> LoopState:
        """
        Main agent loop. Runs until Founder declares 'done' or max_rounds is hit.

        Algorithm:
        1. Initialize LoopState
        2. Show banner
        3. Loop:
           a. Ask Founder to decide (define / modify / done)
           b. Show founder decision
           c. If done → show final output, break
           d. If define/modify → update pipeline, save to disk
           e. Run pipeline round
           f. Build + save RoundResult
           g. Show round complete
           h. Increment round
        4. Return final LoopState
        """
        state = LoopState(
            goal=goal,
            current_round=1,
            max_rounds=max_rounds,
            pipeline=None,
            round_results=[],
            status="initializing",
            final_output=None,
        )

        self._ui.show_banner(goal, self._config)

        try:
            while state.current_round <= state.max_rounds:
                round_num = state.current_round
                logger.info("=== Starting round %d / %d ===", round_num, max_rounds)

                # ── FOUNDER PHASE ──────────────────────────────────────────
                started_at = datetime.now(timezone.utc)
                state.status = "running"

                founder_output = await self._founder.decide(
                    goal=goal,
                    round_results=state.round_results,
                    current_pipeline=state.pipeline,
                    current_round=round_num,
                )

                self._ui.show_founder_decision(founder_output, round_number=round_num)

                # Handle termination
                if founder_output.action == "done":
                    state.status = "done"
                    state.final_output = founder_output.final_output or ""
                    # Build a final round record (no pipeline execution)
                    round_result = self._build_round_result(
                        round_num=round_num,
                        pipeline=state.pipeline
                        or Pipeline(version=0, roles=[], execution_order=[]),
                        role_results=[],
                        founder_output=founder_output,
                        started_at=started_at,
                    )
                    state.round_results.append(round_result)
                    self._storage.save_round(round_result)
                    self._ui.show_final_output(state.final_output)
                    break

                # Handle pipeline update
                old_pipeline = state.pipeline
                if founder_output.pipeline is None:
                    logger.error(
                        "Founder returned action='%s' but no pipeline. "
                        "Retrying with error context.",
                        founder_output.action,
                    )
                    # Try once more
                    founder_output = await self._founder.decide(
                        goal=goal,
                        round_results=state.round_results,
                        current_pipeline=state.pipeline,
                        current_round=round_num,
                    )
                    if founder_output.pipeline is None:
                        logger.error("Founder still returned no pipeline. Aborting round.")
                        state.status = "error"
                        break

                state.pipeline = founder_output.pipeline
                self._storage.save_pipeline(state.pipeline)

                # Show pipeline diff if this is a modification
                if founder_output.action == "modify" and old_pipeline is not None:
                    self._ui.show_pipeline_diff(old_pipeline, state.pipeline)

                # ── SYSTEM STATUS ─────────────────────────────────────────
                self._ui.show_system_status(
                    round_number=round_num,
                    max_rounds=max_rounds,
                    pipeline=state.pipeline,
                    status=state.status,
                )

                # ── PIPELINE EXECUTION PHASE ───────────────────────────────
                self._ui.show_round_start(round_num, state.pipeline)

                role_results = await self._runner.run_round(
                    pipeline=state.pipeline,
                    goal=goal,
                    round_number=round_num,
                )

                # ── BUILD + PERSIST ROUND RESULT ───────────────────────────
                round_result = self._build_round_result(
                    round_num=round_num,
                    pipeline=state.pipeline,
                    role_results=role_results,
                    founder_output=founder_output,
                    started_at=started_at,
                    goal=goal,
                )
                state.round_results.append(round_result)
                self._storage.save_round(round_result)
                self._ui.show_round_complete(round_result)

                state.current_round += 1

            else:
                # Loop exhausted without Founder declaring done
                state.status = "max_rounds_reached"
                self._ui.show_max_rounds_warning(max_rounds)
                logger.warning("Max rounds (%d) reached without completion.", max_rounds)

        except KeyboardInterrupt:
            self._ui.print(
                "\n[bold yellow]⚠️  Interrupted by user.[/bold yellow] "
                "Partial results have been saved to disk."
            )
            state.status = "error"
        except Exception as exc:
            self._ui.show_error(exc)
            logger.exception("Unhandled exception in LoopController.run()")
            state.status = "error"

        return state

    def _build_round_result(
        self,
        round_num: int,
        pipeline: Pipeline,
        role_results: list,
        founder_output: FounderOutput,
        started_at: datetime,
        goal: str = "",
    ) -> RoundResult:
        """Assemble a complete RoundResult from all collected data."""
        total_tokens = sum(r.tokens_used for r in role_results)
        return RoundResult(
            round_number=round_num,
            pipeline_version=pipeline.version,
            goal=goal,  # persisted for --resume and audit trail
            role_results=role_results,
            founder_reasoning=founder_output.reasoning,
            founder_action=founder_output.action,
            final_output=founder_output.final_output,
            started_at=started_at,
            completed_at=datetime.now(timezone.utc),
            total_tokens=total_tokens,
        )
