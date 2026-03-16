"""Runs one complete pipeline round — outer loop over agents, inner loop per agent."""

from __future__ import annotations

import inspect
import logging
from typing import Any

from core.models import Pipeline, Role, RoleResult
from engine.role_executor import RoleExecutor

logger = logging.getLogger(__name__)


async def _ui(method: Any, *args: Any, **kwargs: Any) -> None:
    result = method(*args, **kwargs)
    if inspect.isawaitable(result):
        await result


class PipelineRunner:
    """
    Executes all roles in a pipeline for one round.

    Each agent can iterate multiple times (inner loop) before passing
    results downstream. The agent signals _status='done' to finish
    early, or 'working' to continue iterating up to max_iterations.
    """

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
                logger.error("Unknown role_id '%s'. Skipping.", role_id)
                continue
            if getattr(role, "status", "active") != "active":
                logger.info("Skipping '%s' (status=%s).", role_id, role.status)
                continue

            result = await self._run_agent_loop(role, accumulated, goal, round_number)
            results.append(result)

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

    async def _run_agent_loop(
        self,
        role: Role,
        accumulated: dict[str, dict],
        goal: str,
        round_number: int,
    ) -> RoleResult:
        """
        Inner loop: agent iterates up to max_iterations times.
        Exits early if agent outputs _status='done'.
        """
        max_iter = getattr(role, "max_iterations", 1) or 1
        result: RoleResult | None = None

        for iteration in range(1, max_iter + 1):
            if max_iter > 1:
                await _ui(self._ui.show_role_executing, role)
                logger.info(
                    "Agent '%s' iteration %d/%d", role.id, iteration, max_iter
                )
            else:
                await _ui(self._ui.show_role_executing, role)

            result = await self._executor.execute(
                role=role,
                accumulated_outputs=accumulated,
                goal=goal,
                round_number=round_number,
            )

            await _ui(self._ui.show_role_result, result)

            if not result.success:
                break

            # Check if agent says it's done
            status = result.output_data.pop("_status", "done")
            if status == "done" or iteration == max_iter:
                if iteration > 1:
                    logger.info(
                        "Agent '%s' finished after %d iterations.", role.id, iteration
                    )
                break

            # Agent wants to continue — its memory was already updated
            # by RoleExecutor, so next iteration it will see its progress
            logger.info(
                "Agent '%s' status='working', continuing (iter %d/%d).",
                role.id, iteration, max_iter,
            )

        return result
