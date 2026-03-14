"""
WebUI Server — FastAPI + WebSocket backend for AutoCEO visualization.
Wraps the LoopController and streams real-time events to the browser.

Features:
- CORS middleware for cross-origin requests
- WebSocket endpoint with broadcast to all connected clients
- WebUIAdapter that replaces ConsoleUI for web-based output
- RunManager that executes AutoCEO in background tasks
- StatsTracker for tokens, time, success rate
- Mock mode (MOCK=1 env var) for UI testing without real LLM calls
- Static file serving for the frontend

Run:
    python server.py
    # or with mock mode:
    MOCK=1 python server.py
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

# Add parent directory to path so we can import AutoCEO modules
AUTOCEO_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AUTOCEO_DIR))

from models import (
    FounderOutput,
    LoopState,
    Pipeline,
    Role,
    RoleResult,
    RoundResult,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# FastAPI app
# ---------------------------------------------------------------------------

app = FastAPI(title="AutoCEO WebUI", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Static files
STATIC_DIR = Path(__file__).parent / "static"
STATIC_DIR.mkdir(exist_ok=True)

# ---------------------------------------------------------------------------
# Connection manager — broadcasts to all connected clients
# ---------------------------------------------------------------------------

class ConnectionManager:
    """Manages WebSocket connections and broadcasts events."""

    def __init__(self):
        self._connections: set[WebSocket] = set()

    async def connect(self, ws: WebSocket):
        await ws.accept()
        self._connections.add(ws)
        logger.info("Client connected. Total: %d", len(self._connections))

    def disconnect(self, ws: WebSocket):
        self._connections.discard(ws)
        logger.info("Client disconnected. Total: %d", len(self._connections))

    async def broadcast(self, message: dict[str, Any]):
        """Send a message to ALL connected clients."""
        dead: list[WebSocket] = []
        for ws in self._connections:
            try:
                await ws.send_json(message)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._connections.discard(ws)

    async def send_personal(self, ws: WebSocket, message: dict[str, Any]):
        """Send a message to a single client."""
        try:
            await ws.send_json(message)
        except Exception:
            self._connections.discard(ws)


manager = ConnectionManager()

# ---------------------------------------------------------------------------
# StatsTracker
# ---------------------------------------------------------------------------

class StatsTracker:
    """Tracks cumulative statistics for a run."""

    def __init__(self):
        self.start_time = time.monotonic()
        self.total_tokens = 0
        self.total_roles_executed = 0
        self.total_roles_succeeded = 0
        self.total_rounds = 0
        self.current_round = 0
        self.status = "initializing"

    @property
    def elapsed_seconds(self) -> float:
        return round(time.monotonic() - self.start_time, 1)

    @property
    def success_rate(self) -> float:
        if self.total_roles_executed == 0:
            return 0.0
        return round(self.total_roles_succeeded / self.total_roles_executed * 100, 1)

    def to_dict(self, run_id: str = "") -> dict[str, Any]:
        return {
            "type": "system_stats",
            "run_id": run_id,
            "current_round": self.current_round,
            "total_tokens": self.total_tokens,
            "elapsed_seconds": self.elapsed_seconds,
            "success_rate": self.success_rate,
            "status": self.status,
        }


# ---------------------------------------------------------------------------
# WebUIAdapter — replaces ConsoleUI for web output
# ---------------------------------------------------------------------------

class WebUIAdapter:
    """
    Drop-in replacement for ConsoleUI.
    Instead of printing to terminal, it emits WebSocket events
    via the ConnectionManager broadcast.
    Thread-safe: uses asyncio.run_coroutine_threadsafe() when called
    from sync code running in a thread executor.
    """

    def __init__(self, run_id: str, loop: asyncio.AbstractEventLoop | None = None):
        self.run_id = run_id
        self._loop = loop or asyncio.get_event_loop()
        self.stats = StatsTracker()
        self._worker_states: dict[str, dict[str, Any]] = {}

    async def _emit(self, event: dict[str, Any]):
        """Broadcast an event to all connected clients."""
        event.setdefault("run_id", self.run_id)
        await manager.broadcast(event)

    def _emit_sync(self, event: dict[str, Any]):
        """Thread-safe emit for sync code running in executor."""
        event.setdefault("run_id", self.run_id)
        try:
            future = asyncio.run_coroutine_threadsafe(
                manager.broadcast(event), self._loop
            )
            future.result(timeout=5)
        except Exception:
            logger.warning("Failed to emit event: %s", event.get("type"))

    async def emit(self, event: dict[str, Any]):
        """Smart emit — works from both sync and async contexts."""
        await self._emit(event)

    # ── ConsoleUI-compatible interface ────────────────────────────────

    def show_banner(self, goal: str, config: Any = None) -> None:
        self.stats.start_time = time.monotonic()
        model = getattr(config, "CLAUDE_MODEL", "") if config else ""
        asyncio.ensure_future(self._emit({
            "type": "run_started",
            "run_id": self.run_id,
            "goal": goal,
            "model": model,
        }))

    def show_round_start(self, round_number: int, pipeline: Pipeline) -> None:
        self.stats.current_round = round_number
        self._worker_states = {}

        workers = []
        for idx, role_id in enumerate(pipeline.execution_order):
            role = pipeline.role_by_id(role_id)
            w = {
                "id": role_id,
                "name": role.name if role else role_id,
                "description": role.description if role else "",
                "index": idx,
                "depends_on": list(role.depends_on) if role else [],
                "status": "idle",
            }
            workers.append(w)
            self._worker_states[role_id] = {"name": w["name"], "status": "idle"}

        asyncio.ensure_future(self._emit({
            "type": "round_start",
            "run_id": self.run_id,
            "round_num": round_number,
            "total_rounds": 0,  # filled by caller if known
            "pipeline_version": pipeline.version,
            "workers": workers,
        }))

        # Also emit pipeline_defined
        roles_info = [
            {"id": r.id, "name": r.name, "description": r.description[:120], "index": i}
            for i, r in enumerate(pipeline.roles)
        ]
        asyncio.ensure_future(self._emit({
            "type": "pipeline_defined",
            "run_id": self.run_id,
            "roles": roles_info,
            "execution_order": list(pipeline.execution_order),
        }))

    def show_role_executing(self, role: Any) -> None:
        if role.id in self._worker_states:
            self._worker_states[role.id]["status"] = "working"
        asyncio.ensure_future(self._emit({
            "type": "worker_status",
            "run_id": self.run_id,
            "worker_name": role.name,
            "worker_id": role.id,
            "status": "working",
            "detail": f"Executing {role.name}...",
        }))

    def show_role_result(self, result: RoleResult) -> None:
        status = "done" if result.success else "failed"
        if result.role_id in self._worker_states:
            self._worker_states[result.role_id]["status"] = status

        self.stats.total_roles_executed += 1
        if result.success:
            self.stats.total_roles_succeeded += 1
        self.stats.total_tokens += result.tokens_used

        # Truncate output for sending
        output_str = ""
        if result.output_data:
            try:
                s = json.dumps(result.output_data, default=str)
                output_str = s[:3000] + ("..." if len(s) > 3000 else "")
            except Exception:
                output_str = str(result.output_data)[:2000]

        asyncio.ensure_future(self._emit({
            "type": "worker_result",
            "run_id": self.run_id,
            "worker_name": result.role_name,
            "worker_id": result.role_id,
            "success": result.success,
            "output": output_str,
            "tokens_used": result.tokens_used,
            "duration_seconds": result.duration_seconds,
            "error": result.error,
        }))

        # Also update worker_status to done/failed
        asyncio.ensure_future(self._emit({
            "type": "worker_status",
            "run_id": self.run_id,
            "worker_name": result.role_name,
            "worker_id": result.role_id,
            "status": status,
            "detail": f"{'Completed' if result.success else 'Failed'}: {result.role_name}",
        }))

        # Emit updated stats
        asyncio.ensure_future(self._emit(self.stats.to_dict(self.run_id)))

    def show_round_complete(self, result: RoundResult) -> None:
        self.stats.total_rounds += 1

        worker_outputs = []
        for rr in result.role_results:
            worker_outputs.append({
                "worker_name": rr.role_name,
                "worker_id": rr.role_id,
                "success": rr.success,
                "tokens_used": rr.tokens_used,
                "duration_seconds": rr.duration_seconds,
                "error": rr.error,
            })

        summary = (
            f"Round {result.round_number}: "
            f"{sum(1 for r in result.role_results if r.success)}/{len(result.role_results)} "
            f"workers succeeded, {result.total_tokens} tokens used"
        )

        asyncio.ensure_future(self._emit({
            "type": "round_end",
            "run_id": self.run_id,
            "round_num": result.round_number,
            "summary": summary,
            "worker_outputs": worker_outputs,
            "total_tokens": result.total_tokens,
        }))

        asyncio.ensure_future(self._emit(self.stats.to_dict(self.run_id)))

    def show_founder_decision(self, output: FounderOutput, round_number: int = 0) -> None:
        pipeline_info = None
        if output.pipeline:
            pipeline_info = {
                "version": output.pipeline.version,
                "roles_count": len(output.pipeline.roles),
                "execution_order": list(output.pipeline.execution_order),
                "roles": [
                    {"id": r.id, "name": r.name, "description": r.description[:100]}
                    for r in output.pipeline.roles
                ],
            }

        asyncio.ensure_future(self._emit({
            "type": "ceo_decision",
            "run_id": self.run_id,
            "round_num": round_number,
            "reasoning": output.reasoning,
            "action": output.action,
            "modifications": output.modifications_summary,
            "pipeline": pipeline_info,
        }))

    def show_pipeline_diff(self, old: Pipeline, new: Pipeline) -> None:
        old_ids = {r.id for r in old.roles}
        new_ids = {r.id for r in new.roles}
        asyncio.ensure_future(self._emit({
            "type": "pipeline_diff",
            "run_id": self.run_id,
            "old_version": old.version,
            "new_version": new.version,
            "added": list(new_ids - old_ids),
            "removed": list(old_ids - new_ids),
            "kept": list(old_ids & new_ids),
        }))

    def show_final_output(self, output: str) -> None:
        asyncio.ensure_future(self._emit({
            "type": "final_output",
            "run_id": self.run_id,
            "output": output,
            "total_rounds_used": self.stats.total_rounds,
            "total_tokens": self.stats.total_tokens,
            "total_elapsed": self.stats.elapsed_seconds,
        }))

    def show_error(self, error: Exception | str) -> None:
        msg = f"{type(error).__name__}: {error}" if isinstance(error, Exception) else str(error)
        asyncio.ensure_future(self._emit({
            "type": "error",
            "run_id": self.run_id,
            "error": msg,
            "context": "runtime",
        }))

    def show_max_rounds_warning(self, max_rounds: int) -> None:
        asyncio.ensure_future(self._emit({
            "type": "error",
            "run_id": self.run_id,
            "error": f"Maximum rounds ({max_rounds}) reached without completion",
            "context": "max_rounds",
        }))

    def show_system_status(
        self, round_number: int, max_rounds: int,
        pipeline: Pipeline | None, status: str,
    ) -> None:
        self.stats.status = status
        self.stats.current_round = round_number
        asyncio.ensure_future(self._emit(self.stats.to_dict(self.run_id)))

    def print(self, *args: Any, **kwargs: Any) -> None:
        """Swallow console prints in web mode."""
        pass


# ---------------------------------------------------------------------------
# RunManager — manages AutoCEO runs
# ---------------------------------------------------------------------------

class RunManager:
    """Manages active AutoCEO runs."""

    def __init__(self):
        self.active_runs: dict[str, asyncio.Task] = {}
        self.run_adapters: dict[str, WebUIAdapter] = {}

    async def start_run(
        self, run_id: str, goal: str, model: str, max_rounds: int,
        backend: str = "claude_code", api_base_url: str = "", api_key: str = "",
    ) -> None:
        """Start an AutoCEO run as a background task."""
        loop = asyncio.get_event_loop()
        adapter = WebUIAdapter(run_id, loop)
        self.run_adapters[run_id] = adapter

        if os.environ.get("MOCK", "0") == "1":
            task = asyncio.create_task(
                self._run_mock(run_id, goal, model, max_rounds, adapter)
            )
        else:
            task = asyncio.create_task(
                self._run_real(
                    run_id, goal, model, max_rounds, adapter,
                    backend=backend, api_base_url=api_base_url, api_key=api_key,
                )
            )

        self.active_runs[run_id] = task

        def _cleanup(t):
            self.active_runs.pop(run_id, None)
            self.run_adapters.pop(run_id, None)

        task.add_done_callback(_cleanup)

    def stop_run(self, run_id: str) -> bool:
        task = self.active_runs.get(run_id)
        if task:
            task.cancel()
            return True
        return False

    async def _run_real(
        self, run_id: str, goal: str, model: str,
        max_rounds: int, adapter: WebUIAdapter,
        backend: str = "claude_code", api_base_url: str = "", api_key: str = "",
    ) -> None:
        """Run the actual AutoCEO loop."""
        from config import Config
        from founder_agent import FounderAgent
        from pipeline_runner import PipelineRunner
        from role_executor import RoleExecutor
        from storage import Storage

        os.environ["CLAUDE_MODEL"] = model
        os.environ["FOUNDER_MODEL"] = model

        config = Config(
            model_override=model,
            backend=backend,
            api_base_url=api_base_url,
            api_key=api_key,
        )

        if config.BACKEND == "openai_compat":
            from openai_compat_client import OpenAICompatClient
            llm = OpenAICompatClient(config)
        elif config.BACKEND == "anthropic":
            from llm_client import LLMClient
            llm = LLMClient(config)
        else:
            from claude_code_client import ClaudeCodeClient
            llm = ClaudeCodeClient(config)

        founder = FounderAgent(llm, config)
        executor = RoleExecutor(llm, config)
        runner = PipelineRunner(executor, adapter, fail_fast=False)
        storage = Storage(config.ROUNDS_DIR)

        state = LoopState(
            goal=goal,
            current_round=1,
            max_rounds=max_rounds,
            pipeline=None,
            round_results=[],
            status="initializing",
            final_output=None,
        )

        adapter.show_banner(goal, config)
        await asyncio.sleep(0.1)

        try:
            while state.current_round <= state.max_rounds:
                round_num = state.current_round
                started_at = datetime.now(timezone.utc)
                state.status = "running"

                await adapter.emit({
                    "type": "founder_thinking",
                    "run_id": run_id,
                    "message": f"CEO is analyzing round {round_num}...",
                })

                founder_output = await founder.decide(
                    goal=goal,
                    round_results=state.round_results,
                    current_pipeline=state.pipeline,
                    current_round=round_num,
                )

                adapter.show_founder_decision(founder_output, round_number=round_num)
                await asyncio.sleep(0.1)

                if founder_output.action == "done":
                    state.status = "done"
                    state.final_output = founder_output.final_output or ""
                    round_result = _build_round_result(
                        round_num,
                        state.pipeline or Pipeline(version=0, roles=[], execution_order=[]),
                        [], founder_output, started_at, goal,
                    )
                    state.round_results.append(round_result)
                    storage.save_round(round_result)
                    adapter.show_final_output(state.final_output)
                    break

                old_pipeline = state.pipeline
                if founder_output.pipeline is None:
                    founder_output = await founder.decide(
                        goal=goal,
                        round_results=state.round_results,
                        current_pipeline=state.pipeline,
                        current_round=round_num,
                    )
                    if founder_output.pipeline is None:
                        state.status = "error"
                        await adapter.emit({
                            "type": "error",
                            "run_id": run_id,
                            "error": "Founder returned no pipeline after retry",
                            "context": "founder",
                        })
                        break

                state.pipeline = founder_output.pipeline
                storage.save_pipeline(state.pipeline)

                if founder_output.action == "modify" and old_pipeline is not None:
                    adapter.show_pipeline_diff(old_pipeline, state.pipeline)

                adapter.show_system_status(round_num, max_rounds, state.pipeline, state.status)
                adapter.show_round_start(round_num, state.pipeline)
                await asyncio.sleep(0.1)

                role_results = await runner.run_round(
                    pipeline=state.pipeline,
                    goal=goal,
                    round_number=round_num,
                )

                round_result = _build_round_result(
                    round_num, state.pipeline, role_results,
                    founder_output, started_at, goal,
                )
                state.round_results.append(round_result)
                storage.save_round(round_result)
                adapter.show_round_complete(round_result)

                state.current_round += 1
                await asyncio.sleep(0.1)

            else:
                state.status = "max_rounds_reached"
                adapter.show_max_rounds_warning(max_rounds)

        except asyncio.CancelledError:
            await adapter.emit({
                "type": "error",
                "run_id": run_id,
                "error": "Run was cancelled by user",
                "context": "cancelled",
            })
        except Exception as exc:
            logger.exception("Error in AutoCEO run %s", run_id)
            adapter.show_error(exc)

        await adapter.emit({
            "type": "run_complete",
            "run_id": run_id,
            "status": state.status,
            "stats": adapter.stats.to_dict(run_id),
        })

    async def _run_mock(
        self, run_id: str, goal: str, model: str,
        max_rounds: int, adapter: WebUIAdapter,
    ) -> None:
        """
        Simulate a full AutoCEO run with fake workers for UI testing.
        Runs 2-3 rounds with 3-4 workers each, with realistic delays.
        """
        logger.info("Starting MOCK run %s: %s", run_id, goal)

        # Emit run_started
        await adapter.emit({
            "type": "run_started",
            "run_id": run_id,
            "goal": goal,
            "model": model,
        })
        await asyncio.sleep(0.3)

        # Define mock worker templates
        mock_teams = [
            [
                {"id": "researcher", "name": "Lead Researcher", "description": "Conducts deep research and analysis on the topic"},
                {"id": "analyst", "name": "Data Analyst", "description": "Analyzes data and identifies patterns and insights"},
                {"id": "strategist", "name": "Strategy Consultant", "description": "Develops strategic recommendations based on research"},
                {"id": "writer", "name": "Report Writer", "description": "Compiles findings into a comprehensive report"},
            ],
            [
                {"id": "researcher", "name": "Lead Researcher", "description": "Conducts deep research and analysis on the topic"},
                {"id": "analyst", "name": "Data Analyst", "description": "Analyzes data and identifies patterns and insights"},
                {"id": "reviewer", "name": "Quality Reviewer", "description": "Reviews and validates all outputs for accuracy"},
                {"id": "writer", "name": "Report Writer", "description": "Compiles findings into a comprehensive final report"},
            ],
        ]

        num_rounds = min(random.randint(2, 3), max_rounds)
        total_mock_tokens = 0

        for round_num in range(1, num_rounds + 1):
            team_idx = min(round_num - 1, len(mock_teams) - 1)
            team = mock_teams[team_idx]

            # Founder thinking
            await adapter.emit({
                "type": "founder_thinking",
                "run_id": run_id,
                "message": f"CEO is analyzing {'initial approach' if round_num == 1 else 'round ' + str(round_num - 1) + ' results'}...",
            })
            await asyncio.sleep(random.uniform(1.0, 2.0))

            # CEO decision
            action = "define" if round_num == 1 else "modify"
            reasoning = (
                f"For round {round_num}, I'm {'designing the initial team' if round_num == 1 else 'refining the team based on previous results'}. "
                f"The goal '{goal[:80]}' requires a multi-disciplinary approach with "
                f"{len(team)} specialized workers collaborating sequentially."
            )
            modifications = None if round_num == 1 else "Replaced Strategy Consultant with Quality Reviewer for better output validation."

            pipeline_info = {
                "version": round_num,
                "roles_count": len(team),
                "execution_order": [w["id"] for w in team],
                "roles": [{"id": w["id"], "name": w["name"], "description": w["description"]} for w in team],
            }

            await adapter.emit({
                "type": "ceo_decision",
                "run_id": run_id,
                "round_num": round_num,
                "reasoning": reasoning,
                "action": action,
                "modifications": modifications,
                "pipeline": pipeline_info,
            })
            await asyncio.sleep(0.5)

            # Pipeline defined
            roles_info = [
                {"id": w["id"], "name": w["name"], "description": w["description"], "index": i}
                for i, w in enumerate(team)
            ]
            await adapter.emit({
                "type": "pipeline_defined",
                "run_id": run_id,
                "roles": roles_info,
                "execution_order": [w["id"] for w in team],
            })
            await asyncio.sleep(0.3)

            # System stats
            adapter.stats.current_round = round_num
            adapter.stats.status = "running"
            await adapter.emit(adapter.stats.to_dict(run_id))

            # Round start
            await adapter.emit({
                "type": "round_start",
                "run_id": run_id,
                "round_num": round_num,
                "total_rounds": num_rounds,
                "pipeline_version": round_num,
                "workers": [
                    {"id": w["id"], "name": w["name"], "description": w["description"],
                     "index": i, "depends_on": ([team[i-1]["id"]] if i > 0 else []), "status": "idle"}
                    for i, w in enumerate(team)
                ],
            })
            await asyncio.sleep(0.3)

            # Execute each worker
            round_tokens = 0
            worker_outputs = []

            for i, worker in enumerate(team):
                # Worker starts working
                await adapter.emit({
                    "type": "worker_status",
                    "run_id": run_id,
                    "worker_name": worker["name"],
                    "worker_id": worker["id"],
                    "status": "working",
                    "detail": f"Processing: {worker['description']}",
                })

                # Simulate work
                work_time = random.uniform(1.5, 4.0)
                await asyncio.sleep(work_time)

                # Determine success (90% chance)
                success = random.random() < 0.9
                tokens = random.randint(800, 3500)
                round_tokens += tokens
                total_mock_tokens += tokens

                adapter.stats.total_roles_executed += 1
                if success:
                    adapter.stats.total_roles_succeeded += 1
                adapter.stats.total_tokens += tokens

                mock_output = json.dumps({
                    "analysis": f"Completed {worker['name'].lower()} task for: {goal[:50]}",
                    "key_findings": [
                        f"Finding {j+1}: {'Important insight about the topic' if success else 'Error processing data'}"
                        for j in range(random.randint(2, 4))
                    ],
                    "confidence": round(random.uniform(0.7, 0.98), 2) if success else 0,
                })

                # Worker result
                await adapter.emit({
                    "type": "worker_result",
                    "run_id": run_id,
                    "worker_name": worker["name"],
                    "worker_id": worker["id"],
                    "success": success,
                    "output": mock_output,
                    "tokens_used": tokens,
                    "duration_seconds": round(work_time, 2),
                    "error": None if success else "Simulated processing error",
                })

                # Worker done/failed status
                await adapter.emit({
                    "type": "worker_status",
                    "run_id": run_id,
                    "worker_name": worker["name"],
                    "worker_id": worker["id"],
                    "status": "done" if success else "failed",
                    "detail": f"{'Completed' if success else 'Failed'}: {worker['name']}",
                })

                worker_outputs.append({
                    "worker_name": worker["name"],
                    "worker_id": worker["id"],
                    "success": success,
                    "tokens_used": tokens,
                    "duration_seconds": round(work_time, 2),
                    "error": None if success else "Simulated error",
                })

                # Stats update
                await adapter.emit(adapter.stats.to_dict(run_id))
                await asyncio.sleep(0.2)

            # Round end
            adapter.stats.total_rounds += 1
            succeeded = sum(1 for w in worker_outputs if w["success"])
            summary = (
                f"Round {round_num}: {succeeded}/{len(team)} workers succeeded, "
                f"{round_tokens} tokens used"
            )

            await adapter.emit({
                "type": "round_end",
                "run_id": run_id,
                "round_num": round_num,
                "summary": summary,
                "worker_outputs": worker_outputs,
                "total_tokens": round_tokens,
            })
            await asyncio.sleep(0.5)

        # Final CEO decision — done
        await adapter.emit({
            "type": "founder_thinking",
            "run_id": run_id,
            "message": "CEO is reviewing all results and preparing final output...",
        })
        await asyncio.sleep(1.5)

        final_output = (
            f"# Analysis Complete: {goal}\n\n"
            f"## Executive Summary\n"
            f"After {num_rounds} rounds of collaborative analysis by our AI team, "
            f"we have produced comprehensive results.\n\n"
            f"## Key Findings\n"
            f"1. **Primary Research**: Extensive research was conducted covering all aspects of the topic.\n"
            f"2. **Data Analysis**: Quantitative and qualitative analysis revealed significant patterns.\n"
            f"3. **Strategic Recommendations**: Based on our findings, we recommend a phased approach.\n\n"
            f"## Metrics\n"
            f"- Rounds completed: {num_rounds}\n"
            f"- Total tokens used: {total_mock_tokens:,}\n"
            f"- Team success rate: {adapter.stats.success_rate}%\n"
            f"- Total elapsed time: {adapter.stats.elapsed_seconds}s\n\n"
            f"## Conclusion\n"
            f"The analysis demonstrates that a structured, multi-agent approach "
            f"effectively addresses complex goals through specialized collaboration.\n"
        )

        await adapter.emit({
            "type": "ceo_decision",
            "run_id": run_id,
            "round_num": num_rounds + 1,
            "reasoning": "All rounds have been completed successfully. The team has produced comprehensive results that address the original goal.",
            "action": "done",
            "modifications": None,
            "pipeline": None,
        })
        await asyncio.sleep(0.3)

        await adapter.emit({
            "type": "final_output",
            "run_id": run_id,
            "output": final_output,
            "total_rounds_used": num_rounds,
            "total_tokens": total_mock_tokens,
            "total_elapsed": adapter.stats.elapsed_seconds,
        })

        await adapter.emit({
            "type": "run_complete",
            "run_id": run_id,
            "status": "done",
            "stats": adapter.stats.to_dict(run_id),
        })

        logger.info("MOCK run %s completed", run_id)


# Singleton
run_manager = RunManager()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _build_round_result(
    round_num: int,
    pipeline: Pipeline,
    role_results: list[RoleResult],
    founder_output: FounderOutput,
    started_at: datetime,
    goal: str = "",
) -> RoundResult:
    total_tokens = sum(r.tokens_used for r in role_results)
    return RoundResult(
        round_number=round_num,
        pipeline_version=pipeline.version,
        goal=goal,
        role_results=role_results,
        founder_reasoning=founder_output.reasoning,
        founder_action=founder_output.action,
        final_output=founder_output.final_output,
        started_at=started_at,
        completed_at=datetime.now(timezone.utc),
        total_tokens=total_tokens,
    )


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.get("/")
async def index():
    """Redirect root to static/index.html."""
    return RedirectResponse(url="/static/index.html")


# Mount static files AFTER the root redirect
try:
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
except Exception:
    logger.warning("Could not mount static files from %s", STATIC_DIR)


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "mock_mode": os.environ.get("MOCK", "0") == "1",
        "active_runs": len(run_manager.active_runs),
    }


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    """
    WebSocket endpoint for real-time communication.

    Client → Server messages:
        {type: 'start', goal: str, model: str, max_rounds: int}
        {type: 'stop', run_id: str}
        {type: 'ping'}

    Server → Client messages: (see module docstring for full list)
    """
    await manager.connect(ws)
    try:
        while True:
            msg = await ws.receive_json()
            msg_type = msg.get("type") or msg.get("action", "")

            if msg_type == "start":
                goal = msg.get("goal", "")
                if not goal:
                    await manager.send_personal(ws, {
                        "type": "error",
                        "run_id": "",
                        "error": "Goal is required",
                        "context": "validation",
                    })
                    continue

                max_rounds = int(msg.get("max_rounds", 10))
                model = msg.get("model", "claude-opus-4-6")
                backend = msg.get("backend", "claude_code")
                api_base_url = msg.get("api_base_url", "")
                api_key = msg.get("api_key", "")
                run_id = str(uuid.uuid4())[:8]

                # Notify client of the new run
                await manager.send_personal(ws, {
                    "type": "run_started",
                    "run_id": run_id,
                    "goal": goal,
                })

                # Start the run
                await run_manager.start_run(
                    run_id, goal, model, max_rounds,
                    backend=backend,
                    api_base_url=api_base_url,
                    api_key=api_key,
                )

            elif msg_type == "stop":
                run_id = msg.get("run_id", "")
                stopped = run_manager.stop_run(run_id)
                await manager.send_personal(ws, {
                    "type": "run_stopped",
                    "run_id": run_id,
                    "stopped": stopped,
                })

            elif msg_type == "ping":
                await manager.send_personal(ws, {"type": "pong"})

    except WebSocketDisconnect:
        pass
    except Exception as e:
        logger.exception("WebSocket error")
        try:
            await manager.send_personal(ws, {
                "type": "error",
                "run_id": "",
                "error": str(e),
                "context": "websocket",
            })
        except Exception:
            pass
    finally:
        manager.disconnect(ws)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import uvicorn

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    mock = os.environ.get("MOCK", "0") == "1"
    logger.info("Starting AutoCEO WebUI server (mock=%s)", mock)

    uvicorn.run(app, host="0.0.0.0", port=8765)
