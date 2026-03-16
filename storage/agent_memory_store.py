"""Persistent memory store for individual sub-agents (Ralph Loop pattern).

Storage format: markdown with YAML frontmatter.

    agents/{agent_id}/memory.md
    ---
    agent_id: researcher
    agent_name: Tech Researcher
    status: active
    hired_at_round: 1
    last_active_round: 3
    ---

    # Self-Summary

    I am a tech researcher focused on LLM market analysis...

    # Memory Log

    ## Round 1
    - [observation] Found that GPT-4 leads market share
    - [learning] TIOBE index is the most cited source

    ## Round 2
    - [decision] Switching focus to open-source models
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

from core.models import AgentMemory, AgentMemoryEntry

logger = logging.getLogger(__name__)


class AgentMemoryStore:
    """
    File-based memory: {base_dir}/agents/{agent_id}/memory.md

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
        return d / "memory.md"

    def _legacy_path(self, agent_id: str) -> Path:
        """Old JSON path for migration."""
        return self._base / agent_id / "memory.json"

    # -- Load / Save ---------------------------------------------------

    def load(self, agent_id: str, agent_name: str = "") -> AgentMemory:
        if agent_id in self._cache:
            return self._cache[agent_id]

        path = self._memory_path(agent_id)

        # Try markdown first, then legacy JSON
        if path.exists():
            try:
                memory = _parse_memory_md(path.read_text(encoding="utf-8"))
                self._cache[agent_id] = memory
                return memory
            except Exception as exc:
                logger.warning("Bad memory.md for '%s': %s", agent_id, exc)

        legacy = self._legacy_path(agent_id)
        if legacy.exists():
            try:
                import json
                memory = AgentMemory.model_validate(
                    json.loads(legacy.read_text(encoding="utf-8"))
                )
                self._cache[agent_id] = memory
                # Migrate to markdown
                self.save(agent_id)
                return memory
            except Exception as exc:
                logger.warning("Bad legacy memory for '%s': %s", agent_id, exc)

        memory = AgentMemory(agent_id=agent_id, agent_name=agent_name)
        self._cache[agent_id] = memory
        return memory

    def save(self, agent_id: str) -> Path:
        memory = self._cache.get(agent_id)
        if memory is None:
            raise ValueError(f"No memory loaded for '{agent_id}'")
        path = self._memory_path(agent_id)
        path.write_text(_render_memory_md(memory), encoding="utf-8")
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

    # -- Context building (returns the markdown body directly) ---------

    def get_context_for_agent(self, agent_id: str, max_entries: int = 15) -> str:
        """Return markdown for injection into agent prompt."""
        memory = self.load(agent_id)
        if not memory.entries and not memory.self_summary:
            return ""

        lines = ["# Your Memory\n"]
        if memory.self_summary:
            lines.append(f"## Self-Summary\n\n{memory.self_summary}\n")

        recent = memory.get_recent_entries(max_entries)
        if recent:
            lines.append(f"## Recent ({len(recent)} entries)\n")
            current_rnd = -1
            for e in recent:
                if e.round_number != current_rnd:
                    current_rnd = e.round_number
                    lines.append(f"\n### Round {current_rnd}\n")
                lines.append(f"- [{e.category}] {e.content}")

        return "\n".join(lines)

    def get_all_memories_summary(self) -> dict[str, dict]:
        """Summary of all agents' state (for CEO context)."""
        summary: dict[str, dict] = {}
        if not self._base.exists():
            return summary
        for d in sorted(self._base.iterdir()):
            if d.is_dir() and ((d / "memory.md").exists() or (d / "memory.json").exists()):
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


# -- Markdown serialization --------------------------------------------


def _render_memory_md(memory: AgentMemory) -> str:
    """Render AgentMemory as markdown with YAML frontmatter."""
    lines = [
        "---",
        f"agent_id: {memory.agent_id}",
        f"agent_name: {memory.agent_name}",
        f"status: {memory.status}",
        f"hired_at_round: {memory.hired_at_round}",
        f"last_active_round: {memory.last_active_round}",
        "---",
        "",
    ]

    if memory.self_summary:
        lines.append(f"# Self-Summary\n\n{memory.self_summary}\n")

    if memory.entries:
        lines.append("# Memory Log\n")
        current_rnd = -1
        for e in memory.entries:
            if e.round_number != current_rnd:
                current_rnd = e.round_number
                lines.append(f"\n## Round {current_rnd}\n")
            lines.append(f"- [{e.category}] {e.content}")

    lines.append("")
    return "\n".join(lines)


def _parse_memory_md(text: str) -> AgentMemory:
    """Parse markdown with YAML frontmatter back into AgentMemory."""
    # Split frontmatter and body
    fm_match = re.match(r"^---\n(.*?)\n---\n(.*)", text, re.DOTALL)
    if not fm_match:
        raise ValueError("No frontmatter found")

    fm_text = fm_match.group(1)
    body = fm_match.group(2)

    # Parse frontmatter (simple key: value)
    meta: dict[str, Any] = {}
    for line in fm_text.strip().split("\n"):
        if ": " in line:
            key, val = line.split(": ", 1)
            key = key.strip()
            val = val.strip()
            if val.isdigit():
                meta[key] = int(val)
            else:
                meta[key] = val

    # Parse self-summary
    self_summary = ""
    summary_match = re.search(r"# Self-Summary\s*\n\n(.*?)(?=\n# |\Z)", body, re.DOTALL)
    if summary_match:
        self_summary = summary_match.group(1).strip()

    # Parse memory entries
    entries: list[AgentMemoryEntry] = []
    current_round = 0
    for line in body.split("\n"):
        round_match = re.match(r"## Round (\d+)", line)
        if round_match:
            current_round = int(round_match.group(1))
            continue

        entry_match = re.match(r"- \[(\w+)\] (.+)", line)
        if entry_match and current_round > 0:
            entries.append(AgentMemoryEntry(
                round_number=current_round,
                content=entry_match.group(2),
                category=entry_match.group(1),
            ))

    return AgentMemory(
        agent_id=meta.get("agent_id", ""),
        agent_name=meta.get("agent_name", ""),
        status=meta.get("status", "active"),
        hired_at_round=meta.get("hired_at_round", 1),
        last_active_round=meta.get("last_active_round", 0),
        self_summary=self_summary,
        entries=entries,
    )
