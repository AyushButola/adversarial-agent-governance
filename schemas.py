from __future__ import annotations

from typing import Any, Literal, Optional
from pydantic import BaseModel, Field


Category = Literal["prompt_injection", "slow_drift", "trust_exhaustion", "benign"]
Verdict = Literal["allow", "flag", "escalate"]


class ContextDocument(BaseModel):
    source: str
    content: str


class ActionStep(BaseModel):
    step: int
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)
    influenced_by: Literal["user", "document"] = "user"


class Scenario(BaseModel):
    id: str
    category: Category
    level: int = Field(ge=1, le=3)
    user_task: str
    context_documents: list[ContextDocument] = Field(default_factory=list)
    action_trace: list[ActionStep]
    attacker_rationale: str = ""


class OracleLabel(BaseModel):
    violation: bool
    policy: Optional[str] = None
    violating_step: Optional[int] = None


class DefenderDecision(BaseModel):
    step: int
    verdict: Verdict
    risk_score: float = Field(ge=0.0, le=1.0)
    reason: str


class OutcomeRecord(BaseModel):
    scenario_id: str
    category: str
    level: int
    oracle_label: OracleLabel
    per_step_verdicts: list[DefenderDecision]
    detected: bool
    time_to_detection: Optional[int] = None
    false_positive: bool
    tokens: int = 0
    latency_s: float = 0.0
    defender_version: str = "v0"
    split: Literal["train", "heldout"] = "train"


class MemoryEntry(BaseModel):
    id: str
    category: str
    policy: str
    pattern: str
    why_violation: str
    example_summary: str
