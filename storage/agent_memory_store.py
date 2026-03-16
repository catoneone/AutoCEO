"""Persistent memory store for individual sub-agents (Ralph Loop pattern)."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from core.models import AgentMemory

logger = logging.getLogger(__name__)


class AgentMemoryStore:
    """
    File-based memory: {base_dir}/agents/{agent_id}/memory.json

    Ralph Loop:
      1. Agent loads memory at round start
      2. Agent executes with memory context injected
      3. Agent's memory updates are persisted after execution
    """

    def __init__(self, base_dir: str | Path) -> None:
        self._base = Path(base_dir) / "agents"
        self._base.mkdir(parents=True, exist_ok=True)
        self._cache: dict[str, AgentMemory] = {}

    def _memory_path(self, agent_id: str) -> Path:
        d = self._base / agent_id
        d.mkdir(parents=True, exist_ok=True)
        return d / "memory.json"

    # -- Load / Save ---------------------------------------------------

    def load(self, agent_id: str, agent_name: str = "") -> AgentMemory:
        if agent_id in self._cache:
            return self._cache[agent_id]

        path = self._memory_path(agent_id)
        if path.exists():
            try:
                memory = AgentMemory.model_validate(
                    json.loads(path.read_text(encoding="utf-8"))
                )
                self._cache[agent_id] = memory
                return memory
            except Exception as exc:
                logger.warning("Bad memory for '%s': %s. Starting fresh.", agent_id, exc)

        memory = AgentMemory(agent_id=agent_id, agent_name=agent_name)
        self._cache[agent_id] = memory
        return memory

    def save(self, agent_id: str) -> Path:
        memory = self._cache.get(agent_id)
        if memory is None:
            raise ValueError(f"No memory loaded for '{agent_id}'")
        path = self._memory_path(agent_id)
        path.write_text(memory.model_dump_json(indent=2), encoding="utf-8")
        return path

    def save_all(self) -> None:
        for agent_id in self._cache:
            self.save(agent_id)

    # -- Memory operations ---------------------------------------------

    def add_entries(self, agent_id: str, round_number: int, entries: list[dict[str, str]]) -> None:
        memory = self._cache.get(agent_id) or self.load(agent_id)
        for entry in entries:
            content = entry.get("content", "")
            if content:
                memory.add_entry(round_number, content, entry.get("category", "observation"))
        self.save(agent_id)

    def update_self_summary(self, agent_id: str, summary: str) -> None:
        memory = self._cache.get(agent_id) or self.load(agent_id)
        memory.self_summary = summary
        self.save(agent_id)

    def set_status(self, agent_id: str, status: str, agent_name: str = "") -> None:
        memory = self.load(agent_id, agent_name=agent_name)
        memory.status = status  # type: ignore[assignment]
        self.save(agent_id)

    def set_last_active_round(self, agent_id: str, round_number: int) -> None:
        memory = self._cache.get(agent_id)
        if memory:
            memory.last_active_round = round_number
            self.save(agent_id)

    # -- Context building ----------------------------------------------

    def get_context_for_agent(self, agent_id: str, max_entries: int = 15) -> str:
        """Build text block injected into the agent's prompt (recall phase)."""
        memory = self.load(agent_id)
        if not memory.entries and not memory.self_summary:
            return ""

        lines = ["=== YOUR MEMORY (from previous rounds) ==="]
        if memory.self_summary:
            lines.append(f"\n## Self-Summary\n{memory.self_summary}")

        recent = memory.get_recent_entries(max_entries)
        if recent:
            lines.append(f"\n## Recent Memories ({len(recent)} entries)")
            for e in recent:
                lines.append(f"- [Round {e.round_number}][{e.category}] {e.content}")

        lines.append("\n=== END MEMORY ===")
        lines.append(
            "\nBased on your memory above, continue your work. "
            "Include '_memory_update' in your output to record learnings."
        )
        return "\n".join(lines)

    def get_all_memories_summary(self) -> dict[str, dict]:
        """Summary of all agents' state (for CEO context)."""
        summary = {}
        if self._base.exists():
            for d in sorted(self._base.iterdir()):
                if d.is_dir() and (d / "memory.json").exists():
                    memory = self.load(d.name)
                    summary[d.name] = {
                        "name": memory.agent_name,
                        "status": memory.status,
                        "hired_at_round": memory.hired_at_round,
                        "last_active_round": memory.last_active_round,
                        "total_memories": len(memory.entries),
                        "self_summary": memory.self_summary[:200] if memory.self_summary else "",
                    }
        return summary
