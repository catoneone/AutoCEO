"""
Shared board — the team's public workspace.

Every agent can read the board and write to it via `_board_update` in their output.
The board keeps a sliding window of the most recent N rounds.

- Memory = private, only the agent reads it, persists forever
- Board  = public, all agents read it, sliding window
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from core.models import BoardEntry

logger = logging.getLogger(__name__)

DEFAULT_WINDOW = 3


class SharedBoard:
    """
    File-based shared board: {base_dir}/board.json

    Stores a list of BoardEntry objects. On read, only returns
    entries within the sliding window (last N rounds).
    """

    def __init__(self, base_dir: str | Path, window: int = DEFAULT_WINDOW) -> None:
        self._path = Path(base_dir) / "board.json"
        self._window = window
        self._entries: list[BoardEntry] = []
        self._load()

    def _load(self) -> None:
        if self._path.exists():
            try:
                raw = json.loads(self._path.read_text(encoding="utf-8"))
                self._entries = [BoardEntry.model_validate(e) for e in raw]
            except Exception as exc:
                logger.warning("Could not load board: %s", exc)
                self._entries = []

    def _save(self) -> None:
        data = [e.model_dump(mode="json") for e in self._entries]
        self._path.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")

    # -- Write ---------------------------------------------------------

    def post(
        self,
        round_number: int,
        agent_id: str,
        agent_name: str,
        content: dict[str, Any],
    ) -> None:
        """Agent posts content to the board."""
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
        logger.debug("Board: %s posted %d fields (round %d)", agent_id, len(content), round_number)

    # -- Read ----------------------------------------------------------

    def read(self, current_round: int) -> list[BoardEntry]:
        """Return entries within the sliding window."""
        cutoff = max(1, current_round - self._window + 1)
        return [e for e in self._entries if e.round_number >= cutoff]

    def read_as_context(self, current_round: int) -> str:
        """Build a text block for injection into agent prompts."""
        entries = self.read(current_round)
        if not entries:
            return ""

        lines = ["=== SHARED BOARD (team's public workspace) ==="]

        current_rnd = -1
        for e in entries:
            if e.round_number != current_rnd:
                current_rnd = e.round_number
                lines.append(f"\n--- Round {current_rnd} ---")

            preview = json.dumps(e.content, ensure_ascii=False, default=str)
            if len(preview) > 500:
                preview = preview[:500] + "…"
            lines.append(f"  [{e.agent_name or e.agent_id}]: {preview}")

        lines.append("\n=== END BOARD ===")
        return "\n".join(lines)

    def read_as_dict(self, current_round: int) -> list[dict[str, Any]]:
        """Structured format for CEO context."""
        return [
            {
                "round": e.round_number,
                "agent": e.agent_id,
                "content": e.content,
            }
            for e in self.read(current_round)
        ]

    # -- Maintenance ---------------------------------------------------

    def prune(self, current_round: int) -> int:
        """Remove entries older than the window. Returns count removed."""
        cutoff = max(1, current_round - self._window + 1)
        before = len(self._entries)
        self._entries = [e for e in self._entries if e.round_number >= cutoff]
        removed = before - len(self._entries)
        if removed > 0:
            self._save()
        return removed
