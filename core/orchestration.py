"""High-level facade for programmatic use."""

from __future__ import annotations

import asyncio
import json
import os

from core.config import Config
from core.models import LoopState
from engine.loop_controller import LoopController


class OrchestrationSystem:
    """
    Usage:
        system = OrchestrationSystem(goal="...", max_rounds=5)
        result = system.run()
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
        company_id: str | None = None,
    ) -> None:
        self.goal = goal
        self.max_rounds = max_rounds

        os.environ.setdefault("CLAUDE_MODEL", model)
        os.environ.setdefault("FOUNDER_MODEL", model)

        self._config = Config(
            model_override=model,
            backend=backend,
            api_base_url=api_base_url,
            api_key=api_key,
            company_id=company_id,
            goal=goal,
        )
        self._controller = LoopController(
            config=self._config, fail_fast=fail_fast, no_color=no_color
        )

    def run(self) -> str:
        state = asyncio.run(self._controller.run(self.goal, self.max_rounds))
        return self._extract(state)

    async def run_async(self) -> str:
        state = await self._controller.run(self.goal, self.max_rounds)
        return self._extract(state)

    def _extract(self, state: LoopState) -> str:
        if state.status == "done" and state.final_output:
            return state.final_output
        if state.status == "max_rounds_reached" and state.round_results:
            last = state.round_results[-1]
            parts = []
            for rr in last.role_results:
                if rr.success and rr.output_data:
                    parts.append(f"[{rr.role_name}]\n{json.dumps(rr.output_data, indent=2, default=str)}")
            if parts:
                return f"Max rounds ({self.max_rounds}). Partial:\n\n" + "\n\n".join(parts)
            return f"Max rounds ({self.max_rounds}) reached."
        if state.status == "error":
            return "Error — check logs."
        return state.final_output or "No output."
