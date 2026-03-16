"""Runs one complete pipeline round sequentially across all roles."""

from __future__ import annotations

import inspect
import logging
from typing import Any

from core.models import Pipeline, RoleResult
from engine.role_executor import RoleExecutor

logger = logging.getLogger(__name__)


async def _ui(method: Any, *args: Any, **kwargs: Any) -> None:
    """Call a UI method, awaiting if async."""
    result = method(*args, **kwargs)
    if inspect.isawaitable(result):
        await result


class PipelineRunner:
    """Executes all roles in a pipeline for one round, sequentially."""

    def __init__(self, role_executor: RoleExecutor, ui: Any, fail_fast: bool = False) -> None:
        self._executor = role_executor
        self._ui = ui
        self._fail_fast = fail_fast

    async def run_round(
        self, pipeline: Pipeline, goal: str, round_number: int
    ) -> list[RoleResult]:
        role_map = {role.id: role for role in pipeline.roles}
        accumulated: dict[str, dict] = {}
        results: list[RoleResult] = []

        logger.info(
            "Pipeline round %d (v%d, %d roles).",
            round_number, pipeline.version, len(pipeline.execution_order),
        )

        for role_id in pipeline.execution_order:
            role = role_map.get(role_id)
            if role is None:
                logger.error("Unknown role_id '%s' in execution_order. Skipping.", role_id)
                continue
            if getattr(role, "status", "active") != "active":
                logger.info("Skipping role '%s' (status=%s).", role_id, role.status)
                continue

            await _ui(self._ui.show_role_executing, role)

            result = await self._executor.execute(
                role=role,
                accumulated_outputs=accumulated,
                goal=goal,
                round_number=round_number,
            )
            results.append(result)
            await _ui(self._ui.show_role_result, result)

            if result.success:
                accumulated[role.id] = result.output_data
            elif self._fail_fast:
                logger.warning("fail_fast: stopping after '%s' failure.", role.id)
                break

        logger.info(
            "Round %d: %d/%d roles succeeded.",
            round_number, sum(1 for r in results if r.success), len(results),
        )
        return results
