"""
Shared board — the team's public workspace.

Storage format: board.md (markdown, human/AI readable)
Sliding window: only keeps last N rounds.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.models import BoardEntry

logger = logging.getLogger(__name__)

DEFAULT_WINDOW = 3


class SharedBoard:
    """
    File-based shared board: {base_dir}/board.md

    Stores board entries as markdown. On read, only returns
    entries within the sliding window (last N rounds).
    """

    def __init__(self, base_dir: str | Path, window: int = DEFAULT_WINDOW) -> None:
        self._path = Path(base_dir) / "board.md"
        self._window = window
        self._entries: list[BoardEntry] = []
        self._load()

    def _load(self) -> None:
        if self._path.exists():
            try:
                self._entries = _parse_board_md(self._path.read_text(encoding="utf-8"))
            except Exception as exc:
                logger.warning("Could not load board: %s", exc)
                self._entries = []
        # Also try legacy JSON
        legacy = self._path.with_suffix(".json")
        if not self._entries and legacy.exists():
            try:
                import json
                raw = json.loads(legacy.read_text(encoding="utf-8"))
                self._entries = [BoardEntry.model_validate(e) for e in raw]
                self._save()  # Migrate
            except Exception:
                pass

    def _save(self) -> None:
        self._path.write_text(_render_board_md(self._entries), encoding="utf-8")

    # -- Write ---------------------------------------------------------

    def post(
        self,
        round_number: int,
        agent_id: str,
        agent_name: str,
        content: dict[str, Any],
    ) -> None:
        if not content:
            return
        self._entries.append(
            BoardEntry(
                round_number=round_number,
                agent_id=agent_id,
                agent_name=agent_name,
                content=content,
            )
        )
        self._save()

    # -- Read ----------------------------------------------------------

    def read(self, current_round: int) -> list[BoardEntry]:
        cutoff = max(1, current_round - self._window + 1)
        return [e for e in self._entries if e.round_number >= cutoff]

    def read_as_context(self, current_round: int) -> str:
        """Return markdown for injection into agent prompts."""
        entries = self.read(current_round)
        if not entries:
            return ""
        return _render_board_md(entries)

    def read_as_dict(self, current_round: int) -> list[dict[str, Any]]:
        return [
            {"round": e.round_number, "agent": e.agent_id, "content": e.content}
            for e in self.read(current_round)
        ]

    # -- Maintenance ---------------------------------------------------

    def prune(self, current_round: int) -> int:
        cutoff = max(1, current_round - self._window + 1)
        before = len(self._entries)
        self._entries = [e for e in self._entries if e.round_number >= cutoff]
        removed = before - len(self._entries)
        if removed > 0:
            self._save()
        return removed


# -- Markdown serialization --------------------------------------------


def _render_board_md(entries: list[BoardEntry]) -> str:
    """Render board entries as markdown."""
    if not entries:
        return "# Shared Board\n\n_No entries yet._\n"

    lines = ["# Shared Board\n"]
    current_rnd = -1

    for e in entries:
        if e.round_number != current_rnd:
            current_rnd = e.round_number
            lines.append(f"\n## Round {current_rnd}\n")

        name = e.agent_name or e.agent_id
        lines.append(f"### {name}\n")
        for key, val in e.content.items():
            if isinstance(val, str) and len(val) > 50:
                lines.append(f"**{key}**:\n\n{val}\n")
            elif isinstance(val, dict):
                import json
                lines.append(f"**{key}**:\n\n```json\n{json.dumps(val, indent=2, ensure_ascii=False)}\n```\n")
            else:
                lines.append(f"**{key}**: {val}\n")

    return "\n".join(lines) + "\n"


def _parse_board_md(text: str) -> list[BoardEntry]:
    """Parse board markdown back into BoardEntry list."""
    entries: list[BoardEntry] = []
    current_round = 0
    current_agent = ""
    current_content: dict[str, Any] = {}
    current_key = ""
    current_val_lines: list[str] = []
    in_code_block = False

    def _flush_entry():
        nonlocal current_content, current_key, current_val_lines
        if current_key and current_val_lines:
            current_content[current_key] = "\n".join(current_val_lines).strip()
            current_key = ""
            current_val_lines = []
        if current_agent and current_content:
            entries.append(BoardEntry(
                round_number=current_round,
                agent_id=current_agent.lower().replace(" ", "_"),
                agent_name=current_agent,
                content=dict(current_content),
            ))
            current_content = {}

    for line in text.split("\n"):
        # Round header
        m = re.match(r"## Round (\d+)", line)
        if m:
            _flush_entry()
            current_round = int(m.group(1))
            continue

        # Agent header
        m = re.match(r"### (.+)", line)
        if m:
            # Save previous key/val
            if current_key and current_val_lines:
                current_content[current_key] = "\n".join(current_val_lines).strip()
                current_key = ""
                current_val_lines = []
            _flush_entry()
            current_agent = m.group(1).strip()
            continue

        # Code block toggle
        if line.strip().startswith("```"):
            in_code_block = not in_code_block
            if in_code_block:
                continue
            else:
                # End of code block — try to parse as JSON
                if current_key and current_val_lines:
                    raw = "\n".join(current_val_lines).strip()
                    try:
                        import json
                        current_content[current_key] = json.loads(raw)
                    except Exception:
                        current_content[current_key] = raw
                    current_key = ""
                    current_val_lines = []
                continue

        if in_code_block:
            current_val_lines.append(line)
            continue

        # Key-value on one line: **key**: value
        m = re.match(r"\*\*(\w+)\*\*:\s*(.+)", line)
        if m:
            if current_key and current_val_lines:
                current_content[current_key] = "\n".join(current_val_lines).strip()
            current_key = m.group(1)
            val = m.group(2).strip()
            if val:
                current_content[current_key] = val
                current_key = ""
                current_val_lines = []
            else:
                current_val_lines = []
            continue

        # Key with multiline value: **key**:
        m = re.match(r"\*\*(\w+)\*\*:", line)
        if m:
            if current_key and current_val_lines:
                current_content[current_key] = "\n".join(current_val_lines).strip()
            current_key = m.group(1)
            current_val_lines = []
            continue

        # Continuation of multiline value
        if current_key and line.strip():
            current_val_lines.append(line)

    # Flush last entry
    if current_key and current_val_lines:
        current_content[current_key] = "\n".join(current_val_lines).strip()
    _flush_entry()

    return entries
