"""
orchestration_system.py — High-level orchestration facade.
Wraps LoopController for the OrchestrationSystem interface requested in the task spec.
This module is an alias/facade that delegates to LoopController.
"""

from __future__ import annotations

import asyncio
import logging

from config import Config
from loop_controller import LoopController
from models import LoopState

logger = logging.getLogger(__name__)


class OrchestrationSystem:
    """
    High-level orchestration facade.
    Provides the interface described in the task spec while delegating
    all implementation to LoopController.

    Usage:
        system = OrchestrationSystem(goal="...", max_rounds=10, model="claude-opus-4-5")
        final_output = system.run()
    """

    def __init__(
        self,
        goal: str,
        max_rounds: int = 10,
        model: str = "claude-opus-4-6",
        fail_fast: bool = False,
        no_color: bool = False,
        backend: str | None = None,
        api_base_url: str | None = None,
        api_key: str | None = None,
    ) -> None:
        self.goal = goal
        self.max_rounds = max_rounds
        self.model = model
        self.fail_fast = fail_fast
        self.no_color = no_color

        # Build config with model override
        import os
        os.environ.setdefault("CLAUDE_MODEL", model)
        os.environ.setdefault("FOUNDER_MODEL", model)

        self._config = Config(
            model_override=model,
            backend=backend,
            api_base_url=api_base_url,
            api_key=api_key,
        )
        self._controller = LoopController(
            config=self._config,
            fail_fast=fail_fast,
            no_color=no_color,
        )

    def run(self) -> str:
        """
        Synchronous entry point. Runs the agent loop and returns final output.

        Returns:
            The final output string when goal is achieved,
            or a status message if max rounds was reached.
        """
        state = asyncio.run(self._run_async())
        return self._extract_output(state)

    async def run_async(self) -> str:
        """
        Async entry point. For use within existing async contexts.
        """
        state = await self._run_async()
        return self._extract_output(state)

    async def _run_async(self) -> LoopState:
        return await self._controller.run(
            goal=self.goal,
            max_rounds=self.max_rounds,
        )

    def _extract_output(self, state: LoopState) -> str:
        if state.status == "done" and state.final_output:
            return state.final_output
        if state.status == "max_rounds_reached":
            # Collect the last round's role outputs as partial result
            if state.round_results:
                last = state.round_results[-1]
                partial_outputs = []
                for rr in last.role_results:
                    if rr.success and rr.output_data:
                        import json
                        partial_outputs.append(
                            f"[{rr.role_name}]\n"
                            + json.dumps(rr.output_data, indent=2, default=str)
                        )
                if partial_outputs:
                    return (
                        f"Max rounds ({self.max_rounds}) reached. "
                        f"Partial outputs from last round:\n\n"
                        + "\n\n".join(partial_outputs)
                    )
            return f"Max rounds ({self.max_rounds}) reached without completing the goal."
        if state.status == "error":
            return "The orchestration system encountered an error. Check logs for details."
        return state.final_output or "No output produced."
