"""
Shared file system — the team's public asset store.

Agents publish files via `_file_publish` in their output.
All agents and CEO can see the file index and read any file.

Layout:
    {base_dir}/shared/
    ├── _index.json      ← file registry
    ├── report.md
    ├── code/app.py
    └── ...
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


class FileEntry:
    """Metadata for one published file."""

    def __init__(
        self,
        path: str,
        description: str = "",
        published_by: str = "",
        round_number: int = 0,
        size: int = 0,
        created_at: str = "",
    ) -> None:
        self.path = path
        self.description = description
        self.published_by = published_by
        self.round_number = round_number
        self.size = size
        self.created_at = created_at or datetime.now(timezone.utc).isoformat()

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "description": self.description,
            "published_by": self.published_by,
            "round_number": self.round_number,
            "size": self.size,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "FileEntry":
        return cls(**{k: d[k] for k in d if k in cls.__init__.__code__.co_varnames})


class SharedFiles:
    """
    File-based shared asset store.

    Agents publish files, all agents can read the index and file contents.
    """

    def __init__(self, company_dir: str | Path) -> None:
        self._shared_dir = Path(company_dir) / "shared"
        self._shared_dir.mkdir(parents=True, exist_ok=True)
        self._index_path = self._shared_dir / "_index.json"
        self._index: list[FileEntry] = []
        self._load_index()

    def _load_index(self) -> None:
        if self._index_path.exists():
            try:
                raw = json.loads(self._index_path.read_text(encoding="utf-8"))
                self._index = [FileEntry.from_dict(e) for e in raw]
            except Exception as exc:
                logger.warning("Could not load file index: %s", exc)
                self._index = []

    def _save_index(self) -> None:
        data = [e.to_dict() for e in self._index]
        self._index_path.write_text(
            json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    # -- Publish -------------------------------------------------------

    def publish(
        self,
        path: str,
        content: str | bytes,
        description: str = "",
        published_by: str = "",
        round_number: int = 0,
    ) -> Path:
        """Write a file to shared/ and register it in the index."""
        # Sanitize path — no escaping shared dir
        clean_path = Path(path)
        if clean_path.is_absolute():
            clean_path = Path(clean_path.name)
        # Remove any .. components
        parts = [p for p in clean_path.parts if p != ".."]
        clean_path = Path(*parts) if parts else Path("unnamed")

        file_path = self._shared_dir / clean_path
        file_path.parent.mkdir(parents=True, exist_ok=True)

        if isinstance(content, str):
            file_path.write_text(content, encoding="utf-8")
        else:
            file_path.write_bytes(content)

        size = file_path.stat().st_size

        # Update or add index entry
        existing = next((e for e in self._index if e.path == str(clean_path)), None)
        if existing:
            existing.description = description or existing.description
            existing.published_by = published_by or existing.published_by
            existing.round_number = round_number
            existing.size = size
            existing.created_at = datetime.now(timezone.utc).isoformat()
        else:
            self._index.append(
                FileEntry(
                    path=str(clean_path),
                    description=description,
                    published_by=published_by,
                    round_number=round_number,
                    size=size,
                )
            )

        self._save_index()
        logger.info("Published: shared/%s (%d bytes) by %s", clean_path, size, published_by)
        return file_path

    # -- Read ----------------------------------------------------------

    def read(self, path: str) -> str | None:
        """Read a file from shared/. Returns content or None."""
        file_path = self._shared_dir / path
        if not file_path.exists():
            return None
        try:
            return file_path.read_text(encoding="utf-8")
        except Exception:
            return None

    def list_files(self) -> list[FileEntry]:
        """Return all indexed files."""
        return list(self._index)

    def get_index_as_context(self) -> str:
        """Build text block for injection into agent prompts."""
        if not self._index:
            return ""

        lines = ["=== SHARED FILES (team's public assets) ==="]
        for e in self._index:
            size_kb = e.size / 1024
            lines.append(
                f"  📄 shared/{e.path} — {e.description or 'no description'} "
                f"({size_kb:.1f}KB, by {e.published_by or '?'}, round {e.round_number})"
            )
        lines.append(
            "\nTo publish a file, include '_file_publish' in your output: "
            '[{"path": "filename.md", "description": "what it is", "content": "file content"}]'
        )
        lines.append("=== END SHARED FILES ===")
        return "\n".join(lines)

    def get_index_as_dict(self) -> list[dict[str, Any]]:
        """Structured format for CEO context."""
        return [e.to_dict() for e in self._index]

    @property
    def shared_dir(self) -> Path:
        return self._shared_dir
