"""
models.py — All Pydantic v2 data models for the Agent-Loop Orchestration System.
Single source of truth for data shapes used across the entire system.
"""

from __future__ import annotations

from datetime import datetime, timezone, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


# ---------------------------------------------------------------------------
# Core domain models
# ---------------------------------------------------------------------------


class Role(BaseModel):
    """Defines one AI agent role in the pipeline."""

    id: str = Field(..., description="Unique slug, e.g. 'researcher'")
    name: str = Field(..., description="Human-readable display name")
    description: str = Field(..., description="What this role does")
    system_prompt: str = Field(..., description="Complete LLM system prompt for this role")
    input_schema: dict[str, Any] = Field(
        default_factory=dict,
        description="JSON Schema describing expected input fields",
    )
    output_schema: dict[str, Any] = Field(
        default_factory=dict,
        description="JSON Schema describing required output fields",
    )
    depends_on: list[str] = Field(
        default_factory=list,
        description="IDs of upstream roles whose output feeds this role",
    )
    temperature: float = Field(default=0.7, ge=0.0, le=1.0)


class Pipeline(BaseModel):
    """Ordered set of roles that form one iteration of the agent loop."""

    version: int = Field(default=1, description="Increments on each Founder modification")
    roles: list[Role] = Field(default_factory=list)
    execution_order: list[str] = Field(
        default_factory=list,
        description="Role IDs in execution sequence",
    )
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    modified_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    def role_by_id(self, role_id: str) -> Role | None:
        for r in self.roles:
            if r.id == role_id:
                return r
        return None


# ---------------------------------------------------------------------------
# Execution result models
# ---------------------------------------------------------------------------


class RoleResult(BaseModel):
    """Result of a single role execution."""

    role_id: str
    role_name: str
    input_data: dict[str, Any] = Field(default_factory=dict)
    output_data: dict[str, Any] = Field(default_factory=dict)
    raw_response: str = Field(default="", description="Full LLM text output for debugging")
    tokens_used: int = Field(default=0)
    duration_seconds: float = Field(default=0.0)
    success: bool = Field(default=True)
    error: str | None = Field(default=None)


class RoundResult(BaseModel):
    """Complete record of one round (Founder decision + all role executions)."""

    round_number: int
    pipeline_version: int
    goal: str
    role_results: list[RoleResult] = Field(default_factory=list)
    founder_reasoning: str = Field(default="")
    founder_action: Literal["define", "modify", "done"] = "define"
    final_output: str | None = Field(
        default=None,
        description="Populated when founder_action == 'done'",
    )
    started_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    completed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    total_tokens: int = Field(default=0)


# ---------------------------------------------------------------------------
# Founder Agent models
# ---------------------------------------------------------------------------


class FounderOutput(BaseModel):
    """Structured decision output from the Founder Agent."""

    action: Literal["define", "modify", "done"] = Field(
        ...,
        description="What the Founder decided to do",
    )
    pipeline: Pipeline | None = Field(
        default=None,
        description="Required when action is 'define' or 'modify'",
    )
    reasoning: str = Field(
        ...,
        description="Founder's chain-of-thought explaining the decision",
    )
    final_output: str | None = Field(
        default=None,
        description="The complete answer to the goal; populated when action == 'done'",
    )
    modifications_summary: str | None = Field(
        default=None,
        description="Human-readable description of changes; populated when action == 'modify'",
    )

    @model_validator(mode="after")
    def _check_cross_field_constraints(self) -> "FounderOutput":
        """Enforce cross-field rules that Pydantic field-level validation cannot express."""
        if self.action == "done":
            if not self.final_output:
                raise ValueError(
                    "final_output must be a non-empty string when action='done'."
                )
        elif self.action in ("define", "modify"):
            if self.pipeline is None:
                raise ValueError(
                    f"pipeline must be provided when action='{self.action}'."
                )
        return self


# ---------------------------------------------------------------------------
# System state model
# ---------------------------------------------------------------------------


class LoopState(BaseModel):
    """Tracks the full state of the agent loop."""

    goal: str
    current_round: int = Field(default=1)
    max_rounds: int = Field(default=10)
    pipeline: Pipeline | None = Field(default=None)
    round_results: list[RoundResult] = Field(default_factory=list)
    status: Literal[
        "initializing", "running", "done", "max_rounds_reached", "error"
    ] = "initializing"
    final_output: str | None = Field(default=None)


# ---------------------------------------------------------------------------
# LLM infrastructure model
# ---------------------------------------------------------------------------


class LLMResponse(BaseModel):
    """Normalised response from the Anthropic API."""

    content: str = Field(description="Raw text response from the model")
    input_tokens: int = Field(default=0)
    output_tokens: int = Field(default=0)
    model: str = Field(default="")
    stop_reason: str = Field(default="end_turn")

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens
