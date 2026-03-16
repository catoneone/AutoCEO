"""
console_ui.py — Rich-based beautiful terminal output for the orchestration system.
Enhanced with pipeline flow diagrams, worker dashboard, and system statistics.
No print() calls should appear elsewhere in the codebase.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from typing import Any

from rich.columns import Columns
from rich.console import Console, Group
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TimeElapsedColumn
from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text
from rich.tree import Tree
from rich import box

from core.models import FounderOutput, Pipeline, Role, RoleResult, RoundResult


# ---------------------------------------------------------------------------
# Color scheme
# ---------------------------------------------------------------------------
SUCCESS_STYLE = "bold green"
FAILURE_STYLE = "bold red"
RUNNING_STYLE = "bold yellow"
INFO_STYLE = "bold cyan"
FOUNDER_STYLE = "bold magenta"
HEADER_STYLE = "bold blue"
DIM_STYLE = "dim"
IDLE_STYLE = "dim white"

# Status icons
ICON_SUCCESS = "✅"
ICON_FAIL = "❌"
ICON_RUNNING = "⏳"
ICON_IDLE = "💤"
ICON_FOUNDER = "🧠"
ICON_PIPELINE = "🔗"
ICON_WORKER = "👷"
ICON_STATS = "📊"


class ConsoleUI:
    """
    All terminal output for the system.
    Uses the Rich library for beautiful, structured console output.
    Enhanced with pipeline flow visualization and worker status dashboard.
    """

    def __init__(self, no_color: bool = False) -> None:
        self._console = Console(
            highlight=True,
            markup=True,
            no_color=no_color,
        )
        # Track cumulative statistics
        self._start_time = time.monotonic()
        self._total_tokens_all_rounds = 0
        self._total_roles_executed = 0
        self._total_roles_succeeded = 0
        self._total_rounds_completed = 0
        # Track worker states for the current round
        self._worker_states: dict[str, dict[str, Any]] = {}

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def show_banner(self, goal: str, config: Any = None) -> None:
        """Display system title, goal, config summary, and backend info."""
        content = Text()
        content.append("🤖 AutoCEO Orchestration System\n", style=HEADER_STYLE)
        content.append("  Autonomous AI Organization Builder\n\n", style=DIM_STYLE)
        content.append("Goal:\n", style=INFO_STYLE)
        content.append(f"  {goal}\n", style="white")
        if config is not None:
            content.append(f"\nModel: {config.CLAUDE_MODEL}", style=DIM_STYLE)
            content.append(f"  |  Founder Model: {config.FOUNDER_MODEL}", style=DIM_STYLE)
            if hasattr(config, 'USE_CLAUDE_CODE') and config.USE_CLAUDE_CODE:
                content.append(f"\n⚡ Backend: Claude Code CLI", style="bold cyan")
            else:
                content.append(f"\n🔌 Backend: Anthropic API (direct)", style=DIM_STYLE)

        self._console.print(
            Panel(
                content,
                title="[bold blue]🏢 ORCHESTRATION SYSTEM[/bold blue]",
                border_style="blue",
                padding=(1, 2),
            )
        )
        self._start_time = time.monotonic()

    def show_round_start(self, round_number: int, pipeline: Pipeline) -> None:
        """Show round number with pipeline flow diagram and worker roster."""
        # Reset worker states for new round
        self._worker_states = {}
        for role_id in pipeline.execution_order:
            role = pipeline.role_by_id(role_id)
            self._worker_states[role_id] = {
                "name": role.name if role else role_id,
                "status": "idle",
                "duration": 0.0,
                "tokens": 0,
            }

        # Build the combined display
        self._console.print()
        self._console.rule(
            f"[{HEADER_STYLE}]━━━ Round {round_number} ━━━  Pipeline v{pipeline.version} ━━━[/]",
            style="blue",
        )
        self._console.print()

        # Show pipeline flow diagram
        self._show_pipeline_flow(pipeline)

        # Show worker roster table
        self._show_worker_roster(pipeline)

    def show_role_executing(self, role: Any) -> None:
        """Show a prominent status line indicating a role is now running."""
        if role.id in self._worker_states:
            self._worker_states[role.id]["status"] = "running"
            self._worker_states[role.id]["start_time"] = time.monotonic()

        self._console.print(
            f"\n  [{RUNNING_STYLE}]{ICON_RUNNING} Executing:[/]  "
            f"[{INFO_STYLE}]{role.name}[/]  "
            f"[{DIM_STYLE}]({role.id})[/]  "
            f"[{DIM_STYLE}]deps: {', '.join(role.depends_on) if role.depends_on else 'none'}[/]"
        )

    def show_role_result(self, result: RoleResult) -> None:
        """Show role output in a panel, color-coded by success/failure."""
        # Update worker state
        if result.role_id in self._worker_states:
            self._worker_states[result.role_id]["status"] = "success" if result.success else "failed"
            self._worker_states[result.role_id]["duration"] = result.duration_seconds
            self._worker_states[result.role_id]["tokens"] = result.tokens_used

        # Update cumulative stats
        self._total_roles_executed += 1
        if result.success:
            self._total_roles_succeeded += 1
        self._total_tokens_all_rounds += result.tokens_used

        if result.success:
            border = "green"
            status_icon = ICON_SUCCESS
            status_text = f"[{SUCCESS_STYLE}]SUCCESS[/]"
        else:
            border = "red"
            status_icon = ICON_FAIL
            status_text = f"[{FAILURE_STYLE}]FAILED[/]"

        meta = (
            f"{status_icon} {status_text}  "
            f"[{DIM_STYLE}]{result.duration_seconds:.2f}s  |  "
            f"{result.tokens_used:,} tokens[/]"
        )

        if result.success and result.output_data:
            try:
                body = Syntax(
                    json.dumps(result.output_data, indent=2, default=str)[:2000],
                    "json",
                    theme="monokai",
                    word_wrap=True,
                )
            except Exception:
                body = Text(str(result.output_data)[:2000])
        elif result.error:
            body = Text(f"Error: {result.error}", style=FAILURE_STYLE)
        else:
            body = Text("No output.", style=DIM_STYLE)

        self._console.print(
            Panel(
                body,
                title=f"[bold]{ICON_WORKER} {result.role_name}[/bold]  {meta}",
                border_style=border,
                padding=(0, 1),
            )
        )

    def show_round_complete(self, result: RoundResult) -> None:
        """Show summary table + worker status dashboard + cumulative stats."""
        self._total_rounds_completed += 1

        # ── Round Summary Table ──
        table = Table(
            title=f"{ICON_STATS} Round {result.round_number} Summary",
            box=box.HEAVY_HEAD,
            border_style="blue",
            show_header=True,
            header_style=HEADER_STYLE,
            title_style=HEADER_STYLE,
        )
        table.add_column("#", style=DIM_STYLE, width=3)
        table.add_column("Worker", style="white")
        table.add_column("Status", justify="center")
        table.add_column("Tokens", justify="right", style=DIM_STYLE)
        table.add_column("Duration", justify="right", style=DIM_STYLE)

        for i, rr in enumerate(result.role_results, 1):
            status = (
                f"[{SUCCESS_STYLE}]{ICON_SUCCESS} OK[/]"
                if rr.success
                else f"[{FAILURE_STYLE}]{ICON_FAIL} FAIL[/]"
            )
            table.add_row(
                str(i),
                f"{ICON_WORKER} {rr.role_name}",
                status,
                f"{rr.tokens_used:,}",
                f"{rr.duration_seconds:.2f}s",
            )

        total_duration = sum(rr.duration_seconds for rr in result.role_results)
        table.add_section()
        table.add_row(
            "",
            "[bold]TOTAL[/bold]",
            f"[bold]{sum(1 for r in result.role_results if r.success)}/{len(result.role_results)}[/bold]",
            f"[bold]{result.total_tokens:,}[/bold]",
            f"[bold]{total_duration:.2f}s[/bold]",
        )

        self._console.print(table)

        # ── Worker Status Dashboard ──
        self._show_worker_dashboard()

        # ── Cumulative Statistics ──
        self._show_cumulative_stats()

        self._console.print()

    def show_founder_decision(self, output: FounderOutput, round_number: int = 0) -> None:
        """Show founder's reasoning and action in a highlighted panel."""
        action_styles = {
            "define": (INFO_STYLE, "📐 DEFINE — Designing the organization"),
            "modify": (RUNNING_STYLE, "🔧 MODIFY — Restructuring the team"),
            "done": (SUCCESS_STYLE, "🏁 DONE — Goal achieved"),
        }
        style, label = action_styles.get(output.action, (DIM_STYLE, output.action.upper()))

        content = Text()
        content.append("Decision: ", style=DIM_STYLE)
        content.append(label + "\n\n", style=style)

        content.append("Reasoning:\n", style=INFO_STYLE)
        content.append(output.reasoning + "\n", style="white")

        if output.modifications_summary:
            content.append("\nChanges:\n", style=RUNNING_STYLE)
            content.append(output.modifications_summary + "\n", style="white")

        # Show pipeline summary if defining/modifying
        if output.pipeline and output.action in ("define", "modify"):
            content.append(f"\nTeam Size: ", style=DIM_STYLE)
            content.append(f"{len(output.pipeline.roles)} workers\n", style=INFO_STYLE)
            content.append("Execution Order: ", style=DIM_STYLE)
            order_str = " → ".join(output.pipeline.execution_order)
            content.append(order_str + "\n", style="white")

        round_label = f" (Round {round_number})" if round_number else ""
        self._console.print(
            Panel(
                content,
                title=f"[{FOUNDER_STYLE}]{ICON_FOUNDER} CEO / FOUNDER AGENT{round_label}[/]",
                border_style="magenta",
                padding=(1, 2),
            )
        )

    def show_pipeline_diff(self, old: Pipeline, new: Pipeline) -> None:
        """Show what roles were added/removed/modified between pipeline versions."""
        old_ids = {r.id for r in old.roles}
        new_ids = {r.id for r in new.roles}

        added = new_ids - old_ids
        removed = old_ids - new_ids
        kept = old_ids & new_ids

        content = Text()
        content.append(
            f"🔄 Pipeline v{old.version} → v{new.version}\n\n",
            style=HEADER_STYLE,
        )

        content.append(
            f"Workers: {len(old.roles)} → {len(new.roles)}  "
            f"(+{len(added)} -{len(removed)} ~{len(kept)})\n\n",
            style=DIM_STYLE,
        )

        if added:
            content.append("🆕 New Hires:\n", style=SUCCESS_STYLE)
            for rid in sorted(added):
                role = new.role_by_id(rid)
                name = role.name if role else rid
                desc = role.description[:60] if role else ""
                content.append(f"  + {ICON_WORKER} {name}", style="green")
                content.append(f"  {desc}\n", style=DIM_STYLE)

        if removed:
            content.append("🚪 Departed:\n", style=FAILURE_STYLE)
            for rid in sorted(removed):
                role = old.role_by_id(rid)
                name = role.name if role else rid
                content.append(f"  - {ICON_WORKER} {name} ({rid})\n", style="red")

        if kept:
            content.append("🔄 Retained:\n", style=DIM_STYLE)
            for rid in sorted(kept):
                role = new.role_by_id(rid)
                name = role.name if role else rid
                content.append(f"  ~ {ICON_WORKER} {name} ({rid})\n", style="dim")

        # Show new flow
        content.append("\n")
        content.append("New Pipeline Flow:\n", style=INFO_STYLE)
        flow_str = self._build_flow_string(new)
        content.append(flow_str, style="white")

        self._console.print(
            Panel(
                content,
                title=f"[{FOUNDER_STYLE}]{ICON_PIPELINE} Organization Restructuring[/]",
                border_style="magenta",
            )
        )

    def show_final_output(self, output: str) -> None:
        """Display the final goal output in a prominent success panel with stats."""
        elapsed = time.monotonic() - self._start_time

        self._console.print()

        # Final statistics bar
        stats = Text()
        stats.append(f"Rounds: {self._total_rounds_completed}", style=INFO_STYLE)
        stats.append("  |  ", style=DIM_STYLE)
        stats.append(f"Workers Used: {self._total_roles_executed}", style=INFO_STYLE)
        stats.append("  |  ", style=DIM_STYLE)
        success_rate = (
            self._total_roles_succeeded / self._total_roles_executed * 100
            if self._total_roles_executed > 0 else 0
        )
        stats.append(f"Success Rate: {success_rate:.0f}%", style=SUCCESS_STYLE)
        stats.append("  |  ", style=DIM_STYLE)
        stats.append(f"Total Tokens: {self._total_tokens_all_rounds:,}", style=INFO_STYLE)
        stats.append("  |  ", style=DIM_STYLE)
        stats.append(f"Elapsed: {elapsed:.1f}s", style=INFO_STYLE)

        self._console.print(
            Panel(stats, border_style="blue", box=box.SIMPLE)
        )

        self._console.print(
            Panel(
                Text(output, style="white"),
                title=f"[{SUCCESS_STYLE}]🎉 GOAL ACHIEVED — FINAL OUTPUT[/]",
                border_style="green",
                padding=(1, 2),
            )
        )
        self._console.print()

    def show_error(self, error: Exception | str) -> None:
        """Show error with message in a red panel."""
        import traceback

        if isinstance(error, Exception):
            tb = traceback.format_exc()
            body = Text()
            body.append(f"{type(error).__name__}: {error}\n\n", style=FAILURE_STYLE)
            body.append(tb, style=DIM_STYLE)
        else:
            body = Text(str(error), style=FAILURE_STYLE)

        self._console.print(
            Panel(
                body,
                title=f"[{FAILURE_STYLE}]❌ ERROR[/]",
                border_style="red",
                padding=(1, 2),
            )
        )

    def show_max_rounds_warning(self, max_rounds: int) -> None:
        """Show a warning when the max rounds limit is reached."""
        elapsed = time.monotonic() - self._start_time
        self._console.print(
            Panel(
                Text(
                    f"Maximum rounds ({max_rounds}) reached without the Founder "
                    "declaring the goal complete.\n"
                    f"Total elapsed time: {elapsed:.1f}s\n"
                    f"Total tokens consumed: {self._total_tokens_all_rounds:,}\n"
                    "The system has stopped. Review the round results for partial outputs.",
                    style=RUNNING_STYLE,
                ),
                title=f"[{RUNNING_STYLE}]⚠️  MAX ROUNDS REACHED[/]",
                border_style="yellow",
                padding=(1, 2),
            )
        )

    def show_system_status(
        self,
        round_number: int,
        max_rounds: int,
        pipeline: Pipeline | None,
        status: str,
    ) -> None:
        """Show a real-time system status overview panel."""
        elapsed = time.monotonic() - self._start_time

        content = Text()
        content.append("═══ System Status ═══\n\n", style=HEADER_STYLE)

        # Status indicator
        status_styles = {
            "initializing": (RUNNING_STYLE, "🔄 Initializing"),
            "running": (RUNNING_STYLE, "▶️  Running"),
            "done": (SUCCESS_STYLE, "✅ Complete"),
            "error": (FAILURE_STYLE, "❌ Error"),
            "max_rounds_reached": (RUNNING_STYLE, "⚠️  Max Rounds"),
        }
        s_style, s_label = status_styles.get(status, (DIM_STYLE, status))
        content.append(f"Status: ", style=DIM_STYLE)
        content.append(f"{s_label}\n", style=s_style)

        # Progress
        content.append(f"Round:  ", style=DIM_STYLE)
        content.append(f"{round_number}/{max_rounds}\n", style=INFO_STYLE)
        content.append(f"Time:   ", style=DIM_STYLE)
        content.append(f"{elapsed:.1f}s\n", style="white")
        content.append(f"Tokens: ", style=DIM_STYLE)
        content.append(f"{self._total_tokens_all_rounds:,}\n", style="white")

        # Worker count
        if pipeline:
            content.append(f"\nTeam:   ", style=DIM_STYLE)
            content.append(f"{len(pipeline.roles)} workers\n", style=INFO_STYLE)

        # Worker status counts
        if self._worker_states:
            counts = {"idle": 0, "running": 0, "success": 0, "failed": 0}
            for ws in self._worker_states.values():
                s = ws.get("status", "idle")
                counts[s] = counts.get(s, 0) + 1

            content.append(f"\n{ICON_IDLE} Idle: {counts['idle']}  ", style=IDLE_STYLE)
            content.append(f"{ICON_RUNNING} Running: {counts['running']}  ", style=RUNNING_STYLE)
            content.append(f"{ICON_SUCCESS} Done: {counts['success']}  ", style=SUCCESS_STYLE)
            if counts['failed'] > 0:
                content.append(f"{ICON_FAIL} Failed: {counts['failed']}", style=FAILURE_STYLE)

        self._console.print(
            Panel(
                content,
                border_style="cyan",
                box=box.DOUBLE,
            )
        )

    def print(self, *args: Any, **kwargs: Any) -> None:
        """Direct access to Rich console print for simple messages."""
        self._console.print(*args, **kwargs)

    # ------------------------------------------------------------------
    # Private: Enhanced Visualization Helpers
    # ------------------------------------------------------------------

    def _show_pipeline_flow(self, pipeline: Pipeline) -> None:
        """Show an ASCII pipeline flow diagram with dependencies."""
        content = Text()
        content.append(f"{ICON_PIPELINE} Pipeline Flow Diagram\n\n", style=HEADER_STYLE)

        role_map = {r.id: r for r in pipeline.roles}

        # Build layers (group roles by dependency depth)
        layers = self._compute_layers(pipeline)

        for layer_idx, layer_role_ids in enumerate(layers):
            # Draw roles in this layer
            role_boxes = []
            for rid in layer_role_ids:
                role = role_map.get(rid)
                if role:
                    role_boxes.append(f"┌{'─' * (len(role.name) + 4)}┐")
                    role_boxes.append(f"│ {ICON_WORKER} {role.name} │")
                    role_boxes.append(f"└{'─' * (len(role.name) + 4)}┘")
                else:
                    role_boxes.append(f"[ ? {rid} ]")

            # If multiple roles at same depth, show side-by-side
            if len(layer_role_ids) == 1:
                role = role_map.get(layer_role_ids[0])
                name = role.name if role else layer_role_ids[0]
                w = len(name) + 6
                content.append(f"  ┌{'─' * w}┐\n", style=INFO_STYLE)
                content.append(f"  │ {ICON_WORKER} ", style=INFO_STYLE)
                content.append(f"{name}", style="bold white")
                content.append(f" │\n", style=INFO_STYLE)
                content.append(f"  └{'─' * w}┘\n", style=INFO_STYLE)
            else:
                # Side-by-side boxes
                names = []
                for rid in layer_role_ids:
                    role = role_map.get(rid)
                    names.append(role.name if role else rid)

                # Top border
                line = "  "
                for name in names:
                    w = len(name) + 6
                    line += f"┌{'─' * w}┐  "
                content.append(line.rstrip() + "\n", style=INFO_STYLE)

                # Name row
                line = "  "
                for name in names:
                    w = len(name) + 6
                    cell = f" {ICON_WORKER} {name} "
                    line += f"│{cell}│  "
                content.append(line.rstrip() + "\n", style=INFO_STYLE)

                # Bottom border
                line = "  "
                for name in names:
                    w = len(name) + 6
                    line += f"└{'─' * w}┘  "
                content.append(line.rstrip() + "\n", style=INFO_STYLE)

            # Draw connector arrow to next layer
            if layer_idx < len(layers) - 1:
                content.append("       │\n", style=DIM_STYLE)
                content.append("       ▼\n", style=DIM_STYLE)

        self._console.print(
            Panel(
                content,
                border_style="cyan",
                box=box.ROUNDED,
            )
        )

    def _compute_layers(self, pipeline: Pipeline) -> list[list[str]]:
        """Group role IDs into layers by dependency depth (topological)."""
        role_map = {r.id: r for r in pipeline.roles}
        depth: dict[str, int] = {}

        def get_depth(rid: str) -> int:
            if rid in depth:
                return depth[rid]
            role = role_map.get(rid)
            if not role or not role.depends_on:
                depth[rid] = 0
                return 0
            d = max(get_depth(dep) for dep in role.depends_on if dep in role_map) + 1
            depth[rid] = d
            return d

        for rid in pipeline.execution_order:
            get_depth(rid)

        # Group by depth
        max_depth = max(depth.values(), default=0)
        layers: list[list[str]] = []
        for d in range(max_depth + 1):
            layer = [rid for rid in pipeline.execution_order if depth.get(rid, 0) == d]
            if layer:
                layers.append(layer)

        return layers if layers else [pipeline.execution_order]

    def _show_worker_roster(self, pipeline: Pipeline) -> None:
        """Show a table of all workers in the pipeline with their details."""
        table = Table(
            title=f"{ICON_WORKER} Worker Roster — {len(pipeline.roles)} employees",
            box=box.ROUNDED,
            border_style="cyan",
            show_header=True,
            header_style=HEADER_STYLE,
            title_style=INFO_STYLE,
        )
        table.add_column("#", style=DIM_STYLE, width=3)
        table.add_column("Worker", style="bold white", min_width=15)
        table.add_column("Role ID", style=DIM_STYLE)
        table.add_column("Status", justify="center")
        table.add_column("Depends On", style=DIM_STYLE)
        table.add_column("Description", style=DIM_STYLE, max_width=40)

        for i, role_id in enumerate(pipeline.execution_order, 1):
            role = pipeline.role_by_id(role_id)
            if role:
                deps = ", ".join(role.depends_on) if role.depends_on else "—"
                desc = role.description[:40] + ("…" if len(role.description) > 40 else "")
                table.add_row(
                    str(i),
                    f"{ICON_WORKER} {role.name}",
                    role.id,
                    f"[{IDLE_STYLE}]{ICON_IDLE} Ready[/]",
                    deps,
                    desc,
                )
            else:
                table.add_row(str(i), f"? {role_id}", role_id, "?", "—", "—")

        self._console.print(table)
        self._console.print()

    def _show_worker_dashboard(self) -> None:
        """Show a live-updated dashboard of all worker states."""
        if not self._worker_states:
            return

        table = Table(
            title=f"{ICON_WORKER} Worker Status Dashboard",
            box=box.HEAVY_EDGE,
            border_style="cyan",
            show_header=True,
            header_style=HEADER_STYLE,
            title_style=INFO_STYLE,
        )
        table.add_column("Worker", style="white", min_width=15)
        table.add_column("Status", justify="center", min_width=12)
        table.add_column("Duration", justify="right")
        table.add_column("Tokens", justify="right")
        table.add_column("Progress", min_width=20)

        for role_id, ws in self._worker_states.items():
            name = ws["name"]
            status = ws["status"]
            duration = ws.get("duration", 0.0)
            tokens = ws.get("tokens", 0)

            if status == "success":
                status_cell = f"[{SUCCESS_STYLE}]{ICON_SUCCESS} Done[/]"
                progress = f"[green]{'█' * 10}[/green] 100%"
            elif status == "failed":
                status_cell = f"[{FAILURE_STYLE}]{ICON_FAIL} Failed[/]"
                progress = f"[red]{'█' * 5}{'░' * 5}[/red] ERR"
            elif status == "running":
                status_cell = f"[{RUNNING_STYLE}]{ICON_RUNNING} Working[/]"
                progress = f"[yellow]{'█' * 4}{'░' * 6}[/yellow] ..."
            else:
                status_cell = f"[{IDLE_STYLE}]{ICON_IDLE} Idle[/]"
                progress = f"[dim]{'░' * 10}[/dim]   0%"

            table.add_row(
                f"{ICON_WORKER} {name}",
                status_cell,
                f"{duration:.2f}s" if duration > 0 else "—",
                f"{tokens:,}" if tokens > 0 else "—",
                progress,
            )

        self._console.print(table)

    def _show_cumulative_stats(self) -> None:
        """Show cumulative statistics across all rounds."""
        elapsed = time.monotonic() - self._start_time
        success_rate = (
            self._total_roles_succeeded / self._total_roles_executed * 100
            if self._total_roles_executed > 0 else 0
        )

        stats = Text()
        stats.append(f" {ICON_STATS} Cumulative Statistics  ", style=HEADER_STYLE)
        stats.append("│  ", style=DIM_STYLE)
        stats.append(f"Rounds: {self._total_rounds_completed}  ", style="white")
        stats.append("│  ", style=DIM_STYLE)
        stats.append(f"Tasks Completed: {self._total_roles_executed}  ", style="white")
        stats.append("│  ", style=DIM_STYLE)

        rate_style = SUCCESS_STYLE if success_rate >= 80 else (RUNNING_STYLE if success_rate >= 50 else FAILURE_STYLE)
        stats.append(f"Success: {success_rate:.0f}%  ", style=rate_style)
        stats.append("│  ", style=DIM_STYLE)
        stats.append(f"Tokens: {self._total_tokens_all_rounds:,}  ", style="white")
        stats.append("│  ", style=DIM_STYLE)
        stats.append(f"Elapsed: {elapsed:.1f}s ", style="white")

        self._console.print(
            Panel(stats, border_style="blue", box=box.SIMPLE_HEAVY)
        )

    def _build_flow_string(self, pipeline: Pipeline) -> str:
        """Build a simple text representation of the pipeline flow."""
        parts = []
        for i, role_id in enumerate(pipeline.execution_order):
            role = pipeline.role_by_id(role_id)
            name = role.name if role else role_id
            parts.append(f"[{name}]")
        return " → ".join(parts)
