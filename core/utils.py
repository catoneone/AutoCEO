"""Shared utility functions."""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Type, TypeVar

from pydantic import BaseModel

logger = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


def extract_json(text: str) -> dict | list:
    """Extract JSON from LLM response text using multiple strategies."""
    stripped = text.strip()

    # 1. Direct parse
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        pass

    # 2. Strip markdown fences
    for pattern in [r"```json\s*([\s\S]+?)\s*```", r"```\s*([\s\S]+?)\s*```"]:
        match = re.search(pattern, stripped, re.IGNORECASE)
        if match:
            try:
                return json.loads(match.group(1).strip())
            except json.JSONDecodeError:
                pass

    # 3. Find first balanced { } or [ ]
    for start_char, end_char in [("{", "}"), ("[", "]")]:
        start_idx = stripped.find(start_char)
        if start_idx == -1:
            continue
        depth = 0
        in_string = False
        escape_next = False
        for i, ch in enumerate(stripped[start_idx:], start=start_idx):
            if escape_next:
                escape_next = False
                continue
            if ch == "\\" and in_string:
                escape_next = True
                continue
            if ch == '"':
                in_string = not in_string
                continue
            if in_string:
                continue
            if ch == start_char:
                depth += 1
            elif ch == end_char:
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(stripped[start_idx : i + 1])
                    except json.JSONDecodeError:
                        break

    raise ValueError(f"Could not extract JSON. First 200 chars: {text[:200]!r}")


def safe_parse_model(
    model_class: Type[T], data: dict[str, Any]
) -> tuple[T | None, str | None]:
    """Parse a Pydantic model safely. Returns (instance, None) or (None, error)."""
    try:
        return model_class.model_validate(data), None
    except Exception as exc:
        return None, str(exc)


def setup_logging(level: str = "INFO") -> None:
    """Configure Python logging."""
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    logging.basicConfig(
        level=numeric_level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    for name in ("httpx", "httpcore", "anthropic"):
        logging.getLogger(name).setLevel(logging.WARNING)
