"""Persistence layer for rounds, pipelines, and company profile."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from core.models import CompanyProfile, Pipeline, RoundResult

logger = logging.getLogger(__name__)


class RoundStore:
    """Saves/loads round results, pipeline state, and company profile as JSON."""

    def __init__(self, rounds_dir: str | Path) -> None:
        self._dir = Path(rounds_dir)
        self._dir.mkdir(parents=True, exist_ok=True)

    # -- Rounds --------------------------------------------------------

    def save_round(self, result: RoundResult) -> Path:
        path = self._dir / f"round_{result.round_number:03d}.json"
        path.write_text(result.model_dump_json(indent=2), encoding="utf-8")
        return path

    def load_round(self, round_number: int) -> RoundResult:
        path = self._dir / f"round_{round_number:03d}.json"
        if not path.exists():
            raise FileNotFoundError(f"Round file not found: {path}")
        return RoundResult.model_validate(json.loads(path.read_text(encoding="utf-8")))

    def load_all_rounds(self) -> list[RoundResult]:
        rounds: list[RoundResult] = []
        for path in sorted(self._dir.glob("round_*.json")):
            try:
                rounds.append(
                    RoundResult.model_validate(json.loads(path.read_text(encoding="utf-8")))
                )
            except Exception as exc:
                logger.warning("Could not load %s: %s", path, exc)
        rounds.sort(key=lambda r: r.round_number)
        return rounds

    def get_latest_round_number(self) -> int:
        numbers = []
        for path in self._dir.glob("round_*.json"):
            try:
                numbers.append(int(path.stem.split("_")[1]))
            except (IndexError, ValueError):
                pass
        return max(numbers) if numbers else 0

    # -- Pipeline ------------------------------------------------------

    def save_pipeline(self, pipeline: Pipeline) -> Path:
        path = self._dir / "pipeline_current.json"
        path.write_text(pipeline.model_dump_json(indent=2), encoding="utf-8")
        return path

    def load_latest_pipeline(self) -> Pipeline | None:
        path = self._dir / "pipeline_current.json"
        if not path.exists():
            return None
        try:
            return Pipeline.model_validate(json.loads(path.read_text(encoding="utf-8")))
        except Exception as exc:
            logger.warning("Could not load pipeline: %s", exc)
            return None

    # -- Company Profile -----------------------------------------------

    def save_company_profile(self, profile: CompanyProfile) -> Path:
        path = self._dir / "company_profile.json"
        path.write_text(profile.model_dump_json(indent=2), encoding="utf-8")
        return path

    def load_company_profile(self) -> CompanyProfile | None:
        path = self._dir / "company_profile.json"
        if not path.exists():
            return None
        try:
            return CompanyProfile.model_validate(json.loads(path.read_text(encoding="utf-8")))
        except Exception as exc:
            logger.warning("Could not load company profile: %s", exc)
            return None
