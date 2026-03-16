"""Telegram UI adapter — sends formatted messages to a Telegram chat."""

from __future__ import annotations

import json
import re
import time
from typing import Any

from core.models import FounderOutput, Pipeline, Role, RoleResult, RoundResult


class TelegramUI:
    """Drop-in replacement for ConsoleUI that sends messages to Telegram."""

    def __init__(self, send_func: Any, no_color: bool = False) -> None:
        self._send = send_func
        self._start_time = time.monotonic()
        self._total_tokens = 0
        self._total_roles_executed = 0
        self._total_roles_succeeded = 0
        self._total_rounds_completed = 0

    async def _emit(self, text: str) -> None:
        await self._send(text, parse_mode="Markdown")

    # -- Public API (mirrors ConsoleUI) --------------------------------

    async def show_banner(self, goal: str, config: Any = None) -> None:
        lines = ["🏢 *AutoCEO Orchestration System*", "", f"🎯 *Goal:* {_esc(goal)}"]
        if config:
            lines.append(f"🤖 Model: `{config.CLAUDE_MODEL}`")
            lines.append(f"🏷 Company: `{config.COMPANY_ID}`")
            lines.append(f"⚙️ Backend: `{config.BACKEND}`")
        await self._emit("\n".join(lines))
        self._start_time = time.monotonic()

    async def show_round_start(self, round_number: int, pipeline: Pipeline) -> None:
        flow = " → ".join(
            f"`{pipeline.role_by_id(rid).name if pipeline.role_by_id(rid) else rid}`"
            for rid in pipeline.execution_order
        )
        active = sum(
            1 for rid in pipeline.execution_order
            if (r := pipeline.role_by_id(rid)) and getattr(r, "status", "active") == "active"
        )
        await self._emit(
            f"🔄 *Round {round_number}* — Pipeline v{pipeline.version}\n"
            f"👥 Team ({active} active): {flow}"
        )

    async def show_role_executing(self, role: Role) -> None:
        pass  # Don't spam — report results instead

    async def show_role_result(self, result: RoleResult) -> None:
        self._total_roles_executed += 1
        if result.success:
            self._total_roles_succeeded += 1
        self._total_tokens += result.tokens_used

        icon = "✅" if result.success else "❌"
        line = (
            f"{icon} *{_esc(result.role_name)}* — {'OK' if result.success else 'FAILED'} "
            f"({result.duration_seconds:.1f}s, {result.tokens_used:,} tokens)"
        )
        if result.success and result.output_data:
            preview = json.dumps(result.output_data, ensure_ascii=False, default=str)
            if len(preview) > 500:
                preview = preview[:500] + "…"
            line += f"\n```\n{preview}\n```"
        elif result.error:
            line += f"\n⚠️ {_esc(result.error[:200])}"
        await self._emit(line)

    async def show_round_complete(self, result: RoundResult) -> None:
        self._total_rounds_completed += 1
        succeeded = sum(1 for r in result.role_results if r.success)
        elapsed = time.monotonic() - self._start_time
        await self._emit(
            f"📊 *Round {result.round_number} Complete*\n"
            f"Workers: {succeeded}/{len(result.role_results)} succeeded\n"
            f"Tokens: {result.total_tokens:,} | Elapsed: {elapsed:.0f}s"
        )

    async def show_founder_decision(self, output: FounderOutput, round_number: int = 0) -> None:
        labels = {
            "define": "📐 DEFINE — Designing the organization",
            "modify": "🔧 MODIFY — Restructuring the team",
            "done": "🏁 DONE — Goal achieved!",
        }
        label = labels.get(output.action, output.action.upper())
        rnd = f" (Round {round_number})" if round_number else ""

        lines = [f"🧠 *CEO Decision{rnd}*", label, ""]

        reasoning = output.reasoning[:600]
        if len(output.reasoning) > 600:
            reasoning += "…"
        lines.append(f"💭 _{_esc(reasoning)}_")

        if output.modifications_summary:
            lines.append(f"\n🔄 Changes: {_esc(output.modifications_summary)}")
        if output.pipeline and output.action in ("define", "modify"):
            lines.append(f"\n👥 Team: {len(output.pipeline.roles)} agents")
            lines.append(f"📋 Flow: `{' → '.join(output.pipeline.execution_order)}`")
        if output.staffing_changes:
            lines.append("\n*Staffing Changes:*")
            icons = {"hire": "🟢", "suspend": "⏸️", "reactivate": "▶️", "terminate": "🔴"}
            for sc in output.staffing_changes:
                lines.append(f"  {icons.get(sc.action, '•')} {sc.action.upper()} `{sc.agent_id}` — {_esc(sc.reason)}")
        await self._emit("\n".join(lines))

    async def show_pipeline_diff(self, old: Pipeline, new: Pipeline) -> None:
        old_ids = {r.id for r in old.roles}
        new_ids = {r.id for r in new.roles}
        lines = [f"🔄 *Pipeline v{old.version} → v{new.version}*"]
        for rid in sorted(new_ids - old_ids):
            role = new.role_by_id(rid)
            lines.append(f"  🆕 +{role.name if role else rid}")
        for rid in sorted(old_ids - new_ids):
            role = old.role_by_id(rid)
            lines.append(f"  🚪 -{role.name if role else rid}")
        kept = old_ids & new_ids
        if kept:
            lines.append(f"  🔄 {len(kept)} retained")
        await self._emit("\n".join(lines))

    async def show_final_output(self, output: str) -> None:
        elapsed = time.monotonic() - self._start_time
        rate = (
            self._total_roles_succeeded / self._total_roles_executed * 100
            if self._total_roles_executed > 0 else 0
        )
        await self._emit(
            f"📊 Rounds: {self._total_rounds_completed} | "
            f"Success: {rate:.0f}% | Tokens: {self._total_tokens:,} | Time: {elapsed:.0f}s"
        )
        header = "🎉 *GOAL ACHIEVED*\n\n"
        if len(output) <= 3500:
            await self._emit(header + _esc(output))
        else:
            chunks = _chunk(output, 3500)
            for i, chunk in enumerate(chunks):
                prefix = header if i == 0 else f"_(continued {i+1}/{len(chunks)})_\n"
                await self._emit(prefix + _esc(chunk))

    async def show_error(self, error: Exception | str) -> None:
        msg = f"{type(error).__name__}: {error}" if isinstance(error, Exception) else str(error)
        await self._emit(f"❌ *Error*\n{_esc(msg[:1000])}")

    async def show_max_rounds_warning(self, max_rounds: int) -> None:
        elapsed = time.monotonic() - self._start_time
        await self._emit(
            f"⚠️ *Max rounds ({max_rounds}) reached*\n"
            f"Tokens: {self._total_tokens:,} | Time: {elapsed:.0f}s"
        )

    async def show_system_status(self, round_number: int, max_rounds: int, pipeline: Pipeline | None, status: str) -> None:
        pass  # Lightweight — avoid spam

    async def print(self, *args: Any, **kwargs: Any) -> None:
        text = " ".join(str(a) for a in args)
        text = re.sub(r"\[/?[^\]]*\]", "", text)  # Strip Rich markup
        if text.strip():
            await self._emit(text.strip())


# -- Helpers -----------------------------------------------------------

def _esc(text: str) -> str:
    """Escape Markdown special chars for Telegram."""
    for ch in ("_", "*", "`", "["):
        text = text.replace(ch, "\\" + ch)
    return text


def _chunk(text: str, max_len: int) -> list[str]:
    chunks = []
    while text:
        if len(text) <= max_len:
            chunks.append(text)
            break
        split_at = text.rfind("\n", 0, max_len)
        if split_at < max_len // 2:
            split_at = max_len
        chunks.append(text[:split_at])
        text = text[split_at:].lstrip("\n")
    return chunks
