"""
pipeline_runner.py — Runs one complete pipeline round sequentially across all roles.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from models import Pipeline, RoleResult
from role_executor import RoleExecutor

if TYPE_CHECKING:
    from console_ui import ConsoleUI

logger = logging.getLogger(__name__)


class PipelineRunner:
    """
    Executes all roles in a pipeline for one round, sequentially.
    Collects RoleResult objects and returns them.
    """

    def __init__(
        self,
        role_executor: RoleExecutor,
        console_ui: "ConsoleUI",
        fail_fast: bool = False,
    ) -> None:
        self._executor = role_executor
        self._ui = console_ui
        self._fail_fast = fail_fast

    async def run_round(
        self,
        pipeline: Pipeline,
        goal: str,
        round_number: int,
    ) -> list[RoleResult]:
        """
        Execute all roles in execution_order for one round.

        Args:
            pipeline: The pipeline to execute.
            goal: The original human goal string.
            round_number: Current round number (1-indexed).

        Returns:
            List of RoleResult objects in execution order.
        """
        accumulated_outputs: dict[str, dict] = {}
        role_map = {role.id: role for role in pipeline.roles}
        results: list[RoleResult] = []

        logger.info(
            "Starting pipeline round %d (pipeline v%d, %d roles).",
            round_number,
            pipeline.version,
            len(pipeline.execution_order),
        )

        for role_id in pipeline.execution_order:
            role = role_map.get(role_id)
            if role is None:
                logger.error(
                    "execution_order references unknown role_id '%s'. Skipping.", role_id
                )
                continue

            # Show executing status in UI
            self._ui.show_role_executing(role)

            # Execute the role
            result = await self._executor.execute(
                role=role,
                accumulated_outputs=accumulated_outputs,
                goal=goal,
                round_number=round_number,
            )
            results.append(result)

            # Show result in UI
            self._ui.show_role_result(result)

            if result.success:
                accumulated_outputs[role.id] = result.output_data
                logger.info(
                    "Role '%s' completed successfully (%.2fs, %d tokens).",
                    role.id,
                    result.duration_seconds,
                    result.tokens_used,
                )
            else:
                logger.warning(
                    "Role '%s' failed: %s",
                    role.id,
                    result.error,
                )
                if self._fail_fast:
                    logger.warning(
                        "fail_fast=True: stopping pipeline after role '%s' failure.",
                        role.id,
                    )
                    break

        logger.info(
            "Round %d complete: %d/%d roles succeeded.",
            round_number,
            sum(1 for r in results if r.success),
            len(results),
        )
        return results
