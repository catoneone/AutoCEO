"""
storage.py — File-system persistence layer for rounds and pipelines.
Saves/loads round results and pipeline state as pretty-printed JSON.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from models import Pipeline, RoundResult

logger = logging.getLogger(__name__)


class Storage:
    """
    Persists round results and pipeline state to disk.
    All files stored in the configured rounds directory.
    """

    def __init__(self, rounds_dir: str | Path) -> None:
        self._dir = Path(rounds_dir)
        self._dir.mkdir(parents=True, exist_ok=True)
        logger.debug("Storage initialised at: %s", self._dir)

    # ------------------------------------------------------------------
    # Round persistence
    # ------------------------------------------------------------------

    def save_round(self, result: RoundResult) -> Path:
        """Save a RoundResult to round_NNN.json. Returns the path."""
        filename = f"round_{result.round_number:03d}.json"
        path = self._dir / filename
        path.write_text(result.model_dump_json(indent=2), encoding="utf-8")
        logger.debug("Saved round %d → %s", result.round_number, path)
        return path

    def load_round(self, round_number: int) -> RoundResult:
        """Load a RoundResult from disk by round number."""
        filename = f"round_{round_number:03d}.json"
        path = self._dir / filename
        if not path.exists():
            raise FileNotFoundError(f"Round file not found: {path}")
        data = json.loads(path.read_text(encoding="utf-8"))
        return RoundResult.model_validate(data)

    def load_all_rounds(self) -> list[RoundResult]:
        """Load all saved rounds, sorted by round_number ascending."""
        rounds: list[RoundResult] = []
        for path in sorted(self._dir.glob("round_*.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                rounds.append(RoundResult.model_validate(data))
            except Exception as exc:
                logger.warning("Could not load round file %s: %s", path, exc)
        rounds.sort(key=lambda r: r.round_number)
        return rounds

    def get_latest_round_number(self) -> int:
        """Return the highest round number saved, or 0 if none exist."""
        existing = sorted(self._dir.glob("round_*.json"))
        if not existing:
            return 0
        # Extract numbers from filenames
        numbers: list[int] = []
        for path in existing:
            try:
                num = int(path.stem.split("_")[1])
                numbers.append(num)
            except (IndexError, ValueError):
                pass
        return max(numbers) if numbers else 0

    # ------------------------------------------------------------------
    # Pipeline persistence
    # ------------------------------------------------------------------

    def save_pipeline(self, pipeline: Pipeline) -> Path:
        """Save current pipeline to pipeline_current.json. Returns the path."""
        path = self._dir / "pipeline_current.json"
        path.write_text(pipeline.model_dump_json(indent=2), encoding="utf-8")
        logger.debug("Saved pipeline v%d → %s", pipeline.version, path)
        return path

    def load_latest_pipeline(self) -> Pipeline | None:
        """Load the most recently saved pipeline, or None if not found."""
        path = self._dir / "pipeline_current.json"
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            pipeline = Pipeline.model_validate(data)
            logger.debug("Loaded pipeline v%d from disk.", pipeline.version)
            return pipeline
        except Exception as exc:
            logger.warning("Could not load pipeline from %s: %s", path, exc)
            return None
