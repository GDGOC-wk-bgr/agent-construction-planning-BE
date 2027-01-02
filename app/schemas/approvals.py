import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field

from app.models.enums import ActionClass, ActionStatus, ApprovalStatus, ProjectRole
from app.schemas import StrictInputModel


class ApprovalCreateRequest(StrictInputModel):
    action_type: str = Field(..., min_length=2, max_length=80)
    action_class: ActionClass = ActionClass.EXTERNAL_COMMITMENT
    required_role: ProjectRole = ProjectRole.OWNER
    payload: dict[str, Any] = Field(default_factory=dict)
    data_version: int = Field(default=1, ge=1)
    cost_impact: Decimal | None = Field(default=None, ge=0)
    reason: str = Field(..., min_length=3)
    expires_in_hours: int = Field(default=24, ge=1, le=720)
    idempotency_key: str = Field(..., min_length=4, max_length=160)


class ApprovalDecisionRequest(BaseModel):
    decision: ApprovalStatus
    current_data_version: int | None = Field(default=None, ge=1)
    note: str | None = None


class ApprovalOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    agent_action_id: uuid.UUID
    action_type: str
    action_class: ActionClass
    action_status: ActionStatus
    required_role: str
    status: ApprovalStatus
    action_payload_hash: str
    data_version: int
    cost_impact: Decimal | None
    reason: str
    payload: dict[str, Any]
    expires_at: datetime
    decided_by: uuid.UUID | None
    decision_note: str | None
    decided_at: datetime | None
    created_at: datetime


class AuditLogOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID | None
    actor_id: uuid.UUID | None
    actor_type: str
    trigger: str
    entity_type: str
    entity_id: str
    action: str
    input_version: int | None
    tool_name: str | None
    approval_id: uuid.UUID | None
    outcome: str
    details: dict[str, Any]
    created_at: datetime

    model_config = {"from_attributes": True}
