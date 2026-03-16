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
        path = self._dir / "company_profile.md"
        lines = [
            "---",
            f"name: {profile.name}",
            f"goal: {profile.goal}",
            "---",
            "",
        ]
        if profile.mission:
            lines.append(f"# Mission\n\n{profile.mission}\n")
        if profile.constraints:
            lines.append("# Constraints\n")
            for c in profile.constraints:
                lines.append(f"- {c}")
            lines.append("")
        if profile.values:
            lines.append("# Values\n")
            for v in profile.values:
                lines.append(f"- {v}")
            lines.append("")
        if profile.context:
            lines.append(f"# Context\n\n{profile.context}\n")
        path.write_text("\n".join(lines), encoding="utf-8")
        return path

    def load_company_profile(self) -> CompanyProfile | None:
        path = self._dir / "company_profile.md"
        # Legacy JSON fallback
        legacy = self._dir / "company_profile.json"
        if not path.exists() and legacy.exists():
            try:
                profile = CompanyProfile.model_validate(
                    json.loads(legacy.read_text(encoding="utf-8"))
                )
                self.save_company_profile(profile)  # Migrate
                return profile
            except Exception:
                pass
        if not path.exists():
            return None
        try:
            return self._parse_profile_md(path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("Could not load company profile: %s", exc)
            return None

    @staticmethod
    def _parse_profile_md(text: str) -> CompanyProfile:
        import re
        # Frontmatter
        fm_match = re.match(r"^---\n(.*?)\n---\n(.*)", text, re.DOTALL)
        meta: dict = {}
        body = text
        if fm_match:
            for line in fm_match.group(1).strip().split("\n"):
                if ": " in line:
                    k, v = line.split(": ", 1)
                    meta[k.strip()] = v.strip()
            body = fm_match.group(2)

        def _extract_section(heading: str) -> str:
            m = re.search(rf"# {heading}\s*\n\n?(.*?)(?=\n# |\Z)", body, re.DOTALL)
            return m.group(1).strip() if m else ""

        def _extract_list(heading: str) -> list[str]:
            raw = _extract_section(heading)
            return [line.lstrip("- ").strip() for line in raw.split("\n") if line.strip().startswith("-")]

        return CompanyProfile(
            name=meta.get("name", "AutoCEO Corp"),
            goal=meta.get("goal", ""),
            mission=_extract_section("Mission"),
            constraints=_extract_list("Constraints"),
            values=_extract_list("Values"),
            context=_extract_section("Context"),
        )
