"""All Pydantic v2 data models for the AutoCEO system."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


# ---------------------------------------------------------------------------
# Company Profile
# ---------------------------------------------------------------------------


class CompanyProfile(BaseModel):
    """Defines the 'company' that the CEO manages for a given project/goal."""

    name: str = Field(default="AutoCEO Corp", description="Company name")
    mission: str = Field(default="", description="One-line mission statement")
    goal: str = Field(..., description="The human-supplied goal")
    constraints: list[str] = Field(default_factory=list)
    values: list[str] = Field(default_factory=list)
    context: str = Field(default="")
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


# ---------------------------------------------------------------------------
# Agent Memory
# ---------------------------------------------------------------------------


class AgentMemoryEntry(BaseModel):
    """A single memory entry for an agent."""

    round_number: int
    content: str
    category: str = Field(default="observation")
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class AgentMemory(BaseModel):
    """Persistent memory for a single sub-agent across rounds."""

    agent_id: str
    agent_name: str = ""
    entries: list[AgentMemoryEntry] = Field(default_factory=list)
    self_summary: str = ""
    status: Literal["active", "suspended", "terminated"] = "active"
    hired_at_round: int = 1
    last_active_round: int = 0

    def get_recent_entries(self, n: int = 10) -> list[AgentMemoryEntry]:
        return self.entries[-n:]

    def add_entry(
        self, round_number: int, content: str, category: str = "observation"
    ) -> None:
        self.entries.append(
            AgentMemoryEntry(
                round_number=round_number, content=content, category=category
            )
        )


# ---------------------------------------------------------------------------
# Pipeline & Role
# ---------------------------------------------------------------------------


class BoardEntry(BaseModel):
    """A single entry on the shared board."""

    round_number: int
    agent_id: str
    agent_name: str = ""
    content: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


ALL_ACCESS = ["goal", "memory", "board", "files"]


class Role(BaseModel):
    """Defines one AI agent role in the pipeline."""

    id: str
    name: str
    description: str
    system_prompt: str
    input_schema: dict[str, Any] = Field(default_factory=dict)
    output_schema: dict[str, Any] = Field(default_factory=dict)
    depends_on: list[str] = Field(
        default_factory=list,
        description="Upstream role IDs — controls execution order only",
    )
    access: list[str] = Field(
        default_factory=lambda: list(ALL_ACCESS),
        description=(
            "Information layers this agent can see. "
            "Options: goal, memory, board, files. "
            'Default: all. A blind evaluator might use ["goal"] only.'
        ),
    )
    max_iterations: int = Field(
        default=1,
        ge=1,
        le=10,
        description=(
            "Max times this agent can iterate before passing results downstream. "
            "Agent outputs _status='done' to finish early, or 'working' to continue. "
            "Default 1 = single-shot (backward compatible)."
        ),
    )
    temperature: float = Field(default=0.7, ge=0.0, le=1.0)
    status: Literal["active", "suspended", "terminated"] = "active"


class Pipeline(BaseModel):
    """Ordered set of roles that form one iteration of the agent loop."""

    version: int = 1
    roles: list[Role] = Field(default_factory=list)
    execution_order: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    modified_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    def role_by_id(self, role_id: str) -> Role | None:
        for r in self.roles:
            if r.id == role_id:
                return r
        return None

    def active_roles(self) -> list[Role]:
        return [r for r in self.roles if r.status == "active"]


# ---------------------------------------------------------------------------
# Execution results
# ---------------------------------------------------------------------------


class RoleResult(BaseModel):
    """Result of a single role execution."""

    role_id: str
    role_name: str
    input_data: dict[str, Any] = Field(default_factory=dict)
    output_data: dict[str, Any] = Field(default_factory=dict)
    raw_response: str = ""
    tokens_used: int = 0
    duration_seconds: float = 0.0
    success: bool = True
    error: str | None = None
    memory_updates: list[dict[str, str]] = Field(default_factory=list)


class RoundResult(BaseModel):
    """Complete record of one round."""

    round_number: int
    pipeline_version: int
    goal: str
    role_results: list[RoleResult] = Field(default_factory=list)
    founder_reasoning: str = ""
    founder_action: Literal["define", "modify", "done"] = "define"
    final_output: str | None = None
    started_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    completed_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    total_tokens: int = 0


# ---------------------------------------------------------------------------
# Founder / CEO
# ---------------------------------------------------------------------------


class StaffingChange(BaseModel):
    """A single hire / suspend / terminate decision by the CEO."""

    agent_id: str
    action: Literal["hire", "suspend", "reactivate", "terminate"]
    reason: str = ""


class FounderOutput(BaseModel):
    """Structured decision output from the CEO Agent."""

    action: Literal["define", "modify", "done"]
    pipeline: Pipeline | None = None
    reasoning: str
    final_output: str | None = None
    modifications_summary: str | None = None
    staffing_changes: list[StaffingChange] = Field(default_factory=list)
    company_profile_updates: dict[str, Any] = Field(default_factory=dict)
    ceo_memory_update: list[dict[str, str]] = Field(
        default_factory=list,
        description="CEO's own memory entries: [{content, category}]",
    )
    ceo_self_summary: str | None = Field(
        default=None,
        description="CEO's updated self-summary of strategic understanding",
    )

    @model_validator(mode="after")
    def _check_constraints(self) -> "FounderOutput":
        if self.action == "done" and not self.final_output:
            raise ValueError("final_output required when action='done'.")
        if self.action in ("define", "modify") and self.pipeline is None:
            raise ValueError(f"pipeline required when action='{self.action}'.")
        return self


# ---------------------------------------------------------------------------
# System state
# ---------------------------------------------------------------------------


class LoopState(BaseModel):
    """Tracks the full state of the agent loop."""

    goal: str
    current_round: int = 1
    max_rounds: int = 10
    pipeline: Pipeline | None = None
    round_results: list[RoundResult] = Field(default_factory=list)
    status: Literal[
        "initializing", "running", "done", "max_rounds_reached", "error"
    ] = "initializing"
    final_output: str | None = None


# ---------------------------------------------------------------------------
# LLM infrastructure
# ---------------------------------------------------------------------------


class LLMResponse(BaseModel):
    """Normalised response from an LLM backend."""

    content: str
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = ""
    stop_reason: str = "end_turn"

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens
