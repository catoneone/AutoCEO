"""
config.py — Centralised configuration for the Agent-Loop Orchestration System.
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
    """

    def __init__(self, model_override: str | None = None):
        # --- API Key (optional when using Claude Code CLI) ---
        self.ANTHROPIC_API_KEY: str = os.environ.get("ANTHROPIC_API_KEY", "")
        # Determine backend: use Claude Code CLI if no API key is set
        self.USE_CLAUDE_CODE: bool = not self.ANTHROPIC_API_KEY

        # --- Model selection ---
        default_model = model_override or os.environ.get(
            "CLAUDE_MODEL", "claude-opus-4-5"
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
