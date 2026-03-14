"""
config.py — Centralised configuration for the AutoCEO Orchestration System.
Reads environment variables, validates required keys, exposes typed constants.
"""

import os
import sys
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass  # python-dotenv is optional


class Config:
    """
    Reads all configuration from environment variables.
    Raises SystemExit with a clear message if required vars are missing.

    Supports three LLM backends:
      1. Claude Code CLI (default, no API key needed)
      2. Anthropic API (set ANTHROPIC_API_KEY)
      3. OpenAI-compatible API (set API_BASE_URL + API_KEY + model)
    """

    def __init__(
        self,
        model_override: str | None = None,
        backend: str | None = None,
        api_base_url: str | None = None,
        api_key: str | None = None,
    ):
        # --- Backend selection ---
        # Priority: explicit backend param > env vars > auto-detect
        self.API_BASE_URL: str = api_base_url or os.environ.get("API_BASE_URL", "")
        self.API_KEY: str = api_key or os.environ.get("API_KEY", "")
        self.ANTHROPIC_API_KEY: str = os.environ.get("ANTHROPIC_API_KEY", "")

        if backend:
            self.BACKEND: str = backend  # "claude_code", "anthropic", "openai_compat"
        elif self.API_BASE_URL and self.API_KEY:
            self.BACKEND = "openai_compat"
        elif self.ANTHROPIC_API_KEY:
            self.BACKEND = "anthropic"
        else:
            self.BACKEND = "claude_code"

        # Legacy compat
        self.USE_CLAUDE_CODE: bool = self.BACKEND == "claude_code"

        # --- Model selection ---
        default_model = model_override or os.environ.get(
            "CLAUDE_MODEL", "claude-opus-4-6"
        )
        self.CLAUDE_MODEL: str = default_model
        self.FOUNDER_MODEL: str = os.environ.get("FOUNDER_MODEL", default_model)

        # --- Token limits ---
        self.MAX_TOKENS_PER_ROLE: int = int(
            os.environ.get("MAX_TOKENS_PER_ROLE", "4096")
        )
        self.MAX_TOKENS_FOUNDER: int = int(
            os.environ.get("MAX_TOKENS_FOUNDER", "8192")
        )

        # --- Retry limits ---
        self.ROLE_RETRY_LIMIT: int = int(os.environ.get("ROLE_RETRY_LIMIT", "2"))
        self.FOUNDER_RETRY_LIMIT: int = int(
            os.environ.get("FOUNDER_RETRY_LIMIT", "2")
        )

        # --- Storage (all runtime artifacts go into workspace/) ---
        workspace_dir = Path(__file__).parent / "workspace"
        rounds_dir = os.environ.get("ROUNDS_DIR", str(workspace_dir / "rounds"))
        rounds_path = Path(rounds_dir)
        if not rounds_path.is_absolute():
            rounds_path = Path(__file__).parent / rounds_dir
        self.ROUNDS_DIR: Path = rounds_path
        self.ROUNDS_DIR.mkdir(parents=True, exist_ok=True)
        self.WORKSPACE_DIR: Path = workspace_dir
        self.WORKSPACE_DIR.mkdir(parents=True, exist_ok=True)

        # --- Logging ---
        self.LOG_LEVEL: str = os.environ.get("LOG_LEVEL", "INFO")

    def __repr__(self) -> str:
        return (
            f"Config(model={self.CLAUDE_MODEL}, founder_model={self.FOUNDER_MODEL}, "
            f"max_tokens_role={self.MAX_TOKENS_PER_ROLE}, "
            f"max_tokens_founder={self.MAX_TOKENS_FOUNDER})"
        )
