"""Centralised configuration for AutoCEO."""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


def _slugify(text: str, max_len: int = 40) -> str:
    slug = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff]+", "_", text).strip("_")[:max_len]
    return slug or "default"


def _company_id_from_goal(goal: str) -> str:
    short_hash = hashlib.sha256(goal.encode()).hexdigest()[:8]
    slug = _slugify(goal, max_len=30)
    return f"{slug}_{short_hash}"


# Project root = parent of core/
_PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Config:
    """
    Reads configuration from environment variables.

    Backends: claude_code (default) | anthropic | openai_compat
    Layout:   workspace/companies/{company_id}/rounds/
    """

    def __init__(
        self,
        model_override: str | None = None,
        backend: str | None = None,
        api_base_url: str | None = None,
        api_key: str | None = None,
        company_id: str | None = None,
        goal: str | None = None,
    ) -> None:
        # --- Backend ---
        self.API_BASE_URL: str = api_base_url or os.environ.get("API_BASE_URL", "")
        self.API_KEY: str = api_key or os.environ.get("API_KEY", "")
        self.ANTHROPIC_API_KEY: str = os.environ.get("ANTHROPIC_API_KEY", "")

        if backend:
            self.BACKEND: str = backend
        elif self.API_BASE_URL and self.API_KEY:
            self.BACKEND = "openai_compat"
        elif self.ANTHROPIC_API_KEY:
            self.BACKEND = "anthropic"
        else:
            self.BACKEND = "claude_code"

        self.USE_CLAUDE_CODE: bool = self.BACKEND == "claude_code"

        # --- Models ---
        default_model = model_override or os.environ.get("CLAUDE_MODEL", "claude-opus-4-6")
        self.CLAUDE_MODEL: str = default_model
        self.FOUNDER_MODEL: str = os.environ.get("FOUNDER_MODEL", default_model)

        # --- Token limits ---
        self.MAX_TOKENS_PER_ROLE: int = int(os.environ.get("MAX_TOKENS_PER_ROLE", "4096"))
        self.MAX_TOKENS_FOUNDER: int = int(os.environ.get("MAX_TOKENS_FOUNDER", "8192"))

        # --- Retry limits ---
        self.ROLE_RETRY_LIMIT: int = int(os.environ.get("ROLE_RETRY_LIMIT", "2"))
        self.FOUNDER_RETRY_LIMIT: int = int(os.environ.get("FOUNDER_RETRY_LIMIT", "2"))

        # --- Company ---
        if company_id:
            self.COMPANY_ID: str = company_id
        elif os.environ.get("COMPANY_ID"):
            self.COMPANY_ID = os.environ["COMPANY_ID"]
        elif goal:
            self.COMPANY_ID = _company_id_from_goal(goal)
        else:
            self.COMPANY_ID = "default"

        # --- Paths ---
        workspace = _PROJECT_ROOT / "workspace"
        company_dir = workspace / "companies" / self.COMPANY_ID

        self.PROJECT_ROOT: Path = _PROJECT_ROOT
        self.WORKSPACE_DIR: Path = workspace
        self.COMPANY_DIR: Path = company_dir
        self.ROUNDS_DIR: Path = company_dir / "rounds"
        self.PROMPTS_DIR: Path = _PROJECT_ROOT / "prompts"

        self.WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)
        self.COMPANY_DIR.mkdir(parents=True, exist_ok=True)
        self.ROUNDS_DIR.mkdir(parents=True, exist_ok=True)

        # --- Logging ---
        self.LOG_LEVEL: str = os.environ.get("LOG_LEVEL", "INFO")

    def __repr__(self) -> str:
        return (
            f"Config(company={self.COMPANY_ID}, model={self.CLAUDE_MODEL}, "
            f"backend={self.BACKEND})"
        )
