from core.models import (
    AgentMemory,
    AgentMemoryEntry,
    CompanyProfile,
    FounderOutput,
    LLMResponse,
    LoopState,
    Pipeline,
    Role,
    RoleResult,
    RoundResult,
    StaffingChange,
)
from core.config import Config
from core.utils import extract_json, safe_parse_model, setup_logging


def __getattr__(name: str):
    """Lazy import for OrchestrationSystem to avoid circular imports."""
    if name == "OrchestrationSystem":
        from core.orchestration import OrchestrationSystem
        return OrchestrationSystem
    raise AttributeError(f"module 'core' has no attribute {name!r}")

__all__ = [
    "AgentMemory",
    "AgentMemoryEntry",
    "CompanyProfile",
    "Config",
    "FounderOutput",
    "LLMResponse",
    "LoopState",
    "Pipeline",
    "Role",
    "RoleResult",
    "RoundResult",
    "StaffingChange",
    "OrchestrationSystem",
    "extract_json",
    "safe_parse_model",
    "setup_logging",
]
