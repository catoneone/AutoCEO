"""Interactive TUI for AutoCEO using Textual."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import (
    Footer,
    Header,
    Input,
    Label,
    RichLog,
    Static,
)

from core.models import FounderOutput, Pipeline, Role, RoleResult, RoundResult


# -- Widgets -----------------------------------------------------------


class CompanyBanner(Static):
    """Top banner showing company + goal."""

    def __init__(self, **kwargs) -> None:
        super().__init__("🏢 AutoCEO — Starting...", **kwargs)

    def update_info(self, goal: str, config: Any = None) -> None:
        company = getattr(config, "COMPANY_ID", "—") if config else "—"
        model = getattr(config, "CLAUDE_MODEL", "—") if config else "—"
        backend = getattr(config, "BACKEND", "—") if config else "—"
        self.update(
            f"🏢 [bold]{company}[/]  │  🤖 {model}  │  ⚙️ {backend}\n"
            f"🎯 {goal}"
        )


class RoundProgress(Static):
    """Shows current round / max rounds + elapsed."""

    def __init__(self, **kwargs) -> None:
        super().__init__("⚪ Waiting...", **kwargs)
        self._start = time.monotonic()
        self._round = 0
        self._max = 0
        self._tokens = 0
        self._status = "idle"

    def set_progress(self, round_num: int, max_rounds: int, status: str, tokens: int = 0) -> None:
        self._round = round_num
        self._max = max_rounds
        self._tokens = tokens
        self._status = status
        self._refresh_display()

    def add_tokens(self, n: int) -> None:
        self._tokens += n
        self._refresh_display()

    def _refresh_display(self) -> None:
        elapsed = time.monotonic() - self._start
        icons = {"running": "🟢", "done": "✅", "error": "❌", "idle": "⚪"}
        self.update(
            f"{icons.get(self._status, '⚪')} Round {self._round}/{self._max}  │  "
            f"🪙 {self._tokens:,} tokens  │  ⏱ {elapsed:.0f}s"
        )


class AgentPanel(Static):
    """Left sidebar showing agent roster."""

    def __init__(self, **kwargs) -> None:
        super().__init__("[bold]👥 Agent Roster[/]\n\n  Waiting...", **kwargs)
        self._agents: dict[str, dict] = {}

    def set_pipeline(self, pipeline: Pipeline) -> None:
        self._agents = {}
        for rid in pipeline.execution_order:
            role = pipeline.role_by_id(rid)
            self._agents[rid] = {
                "name": role.name if role else rid,
                "status": getattr(role, "status", "active") if role else "active",
                "run_status": "idle",
            }
        self._refresh_display()

    def set_agent_status(self, role_id: str, status: str) -> None:
        if role_id in self._agents:
            self._agents[role_id]["run_status"] = status
            self._refresh_display()

    def _refresh_display(self) -> None:
        icons = {"idle": "💤", "running": "⏳", "success": "✅", "failed": "❌"}
        status_icons = {"active": "", "suspended": " ⏸️", "terminated": " 🔴"}
        lines = ["[bold]👥 Agent Roster[/]\n"]
        for rid, info in self._agents.items():
            icon = icons.get(info["run_status"], "💤")
            extra = status_icons.get(info["status"], "")
            lines.append(f"  {icon} {info['name']}{extra}")
        self.update("\n".join(lines))


# -- TUI App -----------------------------------------------------------


class AutoCEOApp(App):
    """Interactive TUI for AutoCEO."""

    CSS = """
    #banner { height: 3; padding: 0 1; background: $primary-background; }
    #progress { height: 1; padding: 0 1; background: $primary-background-darken-1; }
    #main { height: 1fr; }
    #sidebar { width: 30; border-right: solid $primary; padding: 1; }
    #log-area { width: 1fr; }
    #event-log { height: 1fr; }
    #input-area { height: 3; padding: 0 1; }
    #feedback-input { width: 1fr; }
    """

    BINDINGS = [
        Binding("ctrl+c", "quit", "Quit"),
        Binding("ctrl+l", "clear_log", "Clear log"),
    ]

    def __init__(self, goal: str = "", config: Any = None, **kwargs) -> None:
        super().__init__(**kwargs)
        self._goal = goal
        self._config = config
        self._controller = None
        self._start_time = time.monotonic()
        self._total_tokens = 0
        self._total_rounds = 0
        self._total_roles = 0
        self._total_success = 0

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield CompanyBanner(id="banner")
        yield RoundProgress(id="progress")
        with Horizontal(id="main"):
            yield AgentPanel(id="sidebar")
            with Vertical(id="log-area"):
                yield RichLog(id="event-log", highlight=True, markup=True, wrap=True)
                with Horizontal(id="input-area"):
                    yield Input(placeholder="Send feedback to CEO...", id="feedback-input")
        yield Footer()

    def on_mount(self) -> None:
        banner = self.query_one("#banner", CompanyBanner)
        banner.update_info(self._goal, self._config)

        # Auto-start the loop if run params were injected by tui_app.py
        if hasattr(self, "_run_params"):
            p = self._run_params
            from engine.loop_controller import LoopController
            ctrl = LoopController(config=p["config"], ui=self, fail_fast=p["fail_fast"])
            self._controller = ctrl
            self._start_loop(p["goal"], p["max_rounds"])

    def set_controller(self, controller) -> None:
        self._controller = controller

    @work(exclusive=True, thread=False)
    async def _start_loop(self, goal: str, max_rounds: int) -> None:
        """Run the CEO loop as a Textual background worker."""
        if self._controller:
            await self._controller.run(goal=goal, max_rounds=max_rounds)

    @on(Input.Submitted, "#feedback-input")
    def on_feedback(self, event: Input.Submitted) -> None:
        text = event.value.strip()
        if not text:
            return
        event.input.clear()
        log = self.query_one("#event-log", RichLog)
        log.write(f"[bold cyan]💬 You:[/] {text}")
        if self._controller:
            self._controller.inject_user_feedback(text)

    def action_clear_log(self) -> None:
        self.query_one("#event-log", RichLog).clear()

    # -- UI interface (called by LoopController) -----------------------

    def _log(self, msg: str) -> None:
        try:
            self.query_one("#event-log", RichLog).write(msg)
        except Exception:
            pass

    def _progress(self) -> RoundProgress:
        return self.query_one("#progress", RoundProgress)

    def _agents(self) -> AgentPanel:
        return self.query_one("#sidebar", AgentPanel)

    def show_banner(self, goal: str, config: Any = None) -> None:
        self._goal = goal
        self._config = config
        try:
            self.query_one("#banner", CompanyBanner).update_info(goal, config)
        except Exception:
            pass
        self._start_time = time.monotonic()

    def show_round_start(self, round_number: int, pipeline: Pipeline) -> None:
        self._log(
            f"\n[bold blue]━━━ Round {round_number} ━━━ Pipeline v{pipeline.version} ━━━[/]"
        )
        self._agents().set_pipeline(pipeline)
        self._progress().set_progress(round_number, 0, "running", self._total_tokens)

    def show_role_executing(self, role: Role) -> None:
        self._agents().set_agent_status(role.id, "running")
        self._log(f"  [yellow]⏳ Executing:[/] [bold]{role.name}[/] [dim]({role.id})[/]")

    def show_role_result(self, result: RoleResult) -> None:
        self._total_roles += 1
        self._total_tokens += result.tokens_used
        self._progress().add_tokens(result.tokens_used)

        if result.success:
            self._total_success += 1
            self._agents().set_agent_status(result.role_id, "success")
            preview = json.dumps(result.output_data, ensure_ascii=False, default=str)
            if len(preview) > 300:
                preview = preview[:300] + "…"
            self._log(
                f"  [green]✅ {result.role_name}[/] "
                f"[dim]({result.duration_seconds:.1f}s, {result.tokens_used:,} tok)[/]"
            )
            self._log(f"  [dim]{preview}[/]")
        else:
            self._agents().set_agent_status(result.role_id, "failed")
            self._log(f"  [red]❌ {result.role_name}[/] — {result.error or 'failed'}")

    def show_round_complete(self, result: RoundResult) -> None:
        self._total_rounds += 1
        ok = sum(1 for r in result.role_results if r.success)
        total = len(result.role_results)
        self._log(
            f"\n[blue]📊 Round {result.round_number}: "
            f"{ok}/{total} succeeded, {result.total_tokens:,} tokens[/]"
        )

    def show_founder_decision(self, output: FounderOutput, round_number: int = 0) -> None:
        labels = {
            "define": "[cyan]📐 DEFINE[/]",
            "modify": "[yellow]🔧 MODIFY[/]",
            "done": "[green]🏁 DONE[/]",
        }
        label = labels.get(output.action, output.action)
        self._log(f"\n[bold magenta]🧠 CEO Decision (Round {round_number}):[/] {label}")

        reasoning = output.reasoning
        if len(reasoning) > 400:
            reasoning = reasoning[:400] + "…"
        self._log(f"  [italic]{reasoning}[/]")

        if output.modifications_summary:
            self._log(f"  [yellow]Changes:[/] {output.modifications_summary}")

        if output.pipeline and output.action in ("define", "modify"):
            flow = " → ".join(output.pipeline.execution_order)
            self._log(f"  [dim]Team: {len(output.pipeline.roles)} agents | {flow}[/]")

        if output.staffing_changes:
            icons = {"hire": "🟢", "suspend": "⏸️", "reactivate": "▶️", "terminate": "🔴"}
            for sc in output.staffing_changes:
                self._log(f"  {icons.get(sc.action, '•')} {sc.action} {sc.agent_id}: {sc.reason}")

    def show_pipeline_diff(self, old: Pipeline, new: Pipeline) -> None:
        old_ids = {r.id for r in old.roles}
        new_ids = {r.id for r in new.roles}
        self._log(f"\n[magenta]🔄 Pipeline v{old.version} → v{new.version}[/]")
        for rid in sorted(new_ids - old_ids):
            role = new.role_by_id(rid)
            self._log(f"  [green]+ {role.name if role else rid}[/]")
        for rid in sorted(old_ids - new_ids):
            role = old.role_by_id(rid)
            self._log(f"  [red]- {role.name if role else rid}[/]")

    def show_final_output(self, output: str) -> None:
        elapsed = time.monotonic() - self._start_time
        rate = self._total_success / self._total_roles * 100 if self._total_roles else 0
        self._log(
            f"\n[bold blue]📊 {self._total_rounds} rounds | "
            f"{rate:.0f}% success | {self._total_tokens:,} tokens | {elapsed:.0f}s[/]"
        )
        self._log(f"\n[bold green]🎉 GOAL ACHIEVED[/]\n")
        # Show output in chunks to avoid overwhelming the log
        for line in output.split("\n"):
            self._log(line)
        self._progress().set_progress(self._total_rounds, 0, "done", self._total_tokens)

    def show_error(self, error: Exception | str) -> None:
        msg = f"{type(error).__name__}: {error}" if isinstance(error, Exception) else str(error)
        self._log(f"\n[bold red]❌ Error:[/] {msg}")

    def show_max_rounds_warning(self, max_rounds: int) -> None:
        self._log(f"\n[bold yellow]⚠️ Max rounds ({max_rounds}) reached.[/]")
        self._progress().set_progress(self._total_rounds, max_rounds, "error", self._total_tokens)

    def show_system_status(
        self, round_number: int, max_rounds: int,
        pipeline: Pipeline | None, status: str,
    ) -> None:
        self._progress().set_progress(round_number, max_rounds, status, self._total_tokens)

    def print(self, *args: Any, **kwargs: Any) -> None:
        import re
        text = " ".join(str(a) for a in args)
        # Keep Rich markup (Textual's RichLog supports it)
        if text.strip():
            self._log(text.strip())
