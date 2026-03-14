"""
utils.py — Shared utility functions used across multiple modules.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Type, TypeVar

from pydantic import BaseModel

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)


def extract_json(text: str) -> dict | list:
    """
    Extracts JSON from LLM response text using multiple strategies:
    1. Direct parse (the entire text is valid JSON)
    2. Strip markdown code fences (```json ... ``` or ``` ... ```)
    3. Regex: find the first {...} or [...] block in the text
    4. Final fallback: raise ValueError
    """
    # Strategy 1: direct parse
    stripped = text.strip()
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        pass

    # Strategy 2: strip markdown fences
    fence_patterns = [
        r"```json\s*([\s\S]+?)\s*```",
        r"```\s*([\s\S]+?)\s*```",
    ]
    for pattern in fence_patterns:
        match = re.search(pattern, stripped, re.IGNORECASE)
        if match:
            candidate = match.group(1).strip()
            try:
                return json.loads(candidate)
            except json.JSONDecodeError:
                pass

    # Strategy 3: find first { } or [ ] block
    # Try objects first, then arrays
    for start_char, end_char in [('{', '}'), ('[', ']')]:
        start_idx = stripped.find(start_char)
        if start_idx == -1:
            continue
        # Walk from start to find the matching closing brace/bracket
        depth = 0
        in_string = False
        escape_next = False
        for i, ch in enumerate(stripped[start_idx:], start=start_idx):
            if escape_next:
                escape_next = False
                continue
            if ch == '\\' and in_string:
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
                    candidate = stripped[start_idx: i + 1]
                    try:
                        return json.loads(candidate)
                    except json.JSONDecodeError:
                        break

    raise ValueError(
        f"Could not extract valid JSON from text. "
        f"First 200 chars: {text[:200]!r}"
    )


def truncate_for_display(text: str, max_chars: int = 500) -> str:
    """Truncates long strings for console display with an ellipsis."""
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + f"… [truncated {len(text) - max_chars} chars]"


def safe_parse_model(
    model_class: Type[T], data: dict[str, Any]
) -> tuple[T | None, str | None]:
    """
    Parse a Pydantic model safely.
    Returns (instance, None) on success or (None, error_string) on failure.
    """
    try:
        instance = model_class.model_validate(data)
        return instance, None
    except Exception as exc:
        return None, str(exc)


def setup_logging(level: str = "INFO") -> None:
    """Configures Python logging with a clean formatter."""
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    logging.basicConfig(
        level=numeric_level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    # Quieten noisy third-party loggers
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("anthropic").setLevel(logging.WARNING)


def dict_to_pretty_json(data: Any, indent: int = 2) -> str:
    """Serialize any JSON-compatible object to indented string."""
    return json.dumps(data, indent=indent, default=str)
