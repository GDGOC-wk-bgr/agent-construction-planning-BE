from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class AgentRunStatus(StrEnum):
    """Agent run lifecycle states per TenderMate PRD §2.8."""

    QUEUED = "queued"
    RUNNING = "running"
    WAITING_APPROVAL = "waiting_approval"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ActionStatus(StrEnum):
    """Action lifecycle states per TenderMate PRD §2.8."""

    DRAFT = "draft"
    READY = "ready"
    EXECUTING = "executing"
    EXECUTED = "executed"
    FAILED = "failed"
    VERIFIED = "verified"
    ROLLED_BACK = "rolled_back"


class VerificationStatus(StrEnum):
    PENDING_VERIFICATION = "pending_verification"
    VERIFIED = "verified"
    MISMATCH = "mismatch"


class ProposedAction(BaseModel):
    step: int
    tool_name: str
    description: str
    requires_approval: bool
    binding: bool = False


class InvestigationRequest(BaseModel):
    project_id: str = Field(min_length=1, max_length=100)
    alert_id: str | None = Field(default=None, max_length=100)
    material_name: str = Field(min_length=1, max_length=200)
    quantity: float = Field(gt=0)
    old_unit_price: float = Field(ge=0)
    new_unit_price: float = Field(ge=0)
    budget_baseline: float | None = Field(default=None, gt=0)
    source_reference: str = Field(default="Penawaran pemasok terbaru", max_length=250)
    notes: str | None = Field(default=None, max_length=500)


class AgentRunRecord(BaseModel):
    id: str
    project_id: str
    alert_id: str | None = None
    status: AgentRunStatus
    material_name: str
    quantity: float
    old_unit_price: float
    new_unit_price: float
    # Deterministic server-side arithmetic (LLM never owns calculations).
    price_delta_per_unit: float
    total_cost_impact: float
    budget_impact_pct: float | None = None
    findings: list[str]
    evidence_references: list[str]
    assumptions: list[str]
    uncertainties: list[str]
    proposed_actions: list[ProposedAction]
    auto_executed: bool = False
    created_at: datetime


class ToolExecutionRequest(BaseModel):
    tool_name: str = Field(min_length=1, max_length=100)
    project_id: str = Field(min_length=1, max_length=100)
    alert_id: str | None = Field(default=None, max_length=100)
    idempotency_key: str = Field(min_length=1, max_length=120)
    payload: dict[str, Any] = Field(default_factory=dict)


class ToolExecutionRecord(BaseModel):
    id: str
    tool_name: str
    project_id: str
    alert_id: str | None = None
    idempotency_key: str
    action_status: ActionStatus
    verification_status: VerificationStatus = VerificationStatus.PENDING_VERIFICATION
    binding: bool = False
    expected_outcome: str | None = None
    output: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    risk_resolved: bool = False
    monitoring_resumed: bool = False
    created_at: datetime
    updated_at: datetime


class ActionVerifyRequest(BaseModel):
    expected_outcome: str = Field(min_length=1, max_length=300)
    observed_outcome: str | None = Field(default=None, max_length=300)
    observed_evidence: str | None = Field(default=None, max_length=500)


class ActionVerificationRecord(BaseModel):
    action_id: str
    alert_id: str | None = None
    action_status: ActionStatus
    verification_status: VerificationStatus
    risk_resolved: bool
    monitoring_resumed: bool
    message: str
    verified_at: datetime
