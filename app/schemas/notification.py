from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field

from app.schemas.common import UserRole
from app.schemas.monitoring import RiskSeverity


class NotificationDeliveryStatus(StrEnum):
    SENT = "sent"
    FAILED = "failed"
    BLOCKED_UNAUTHORIZED = "blocked_unauthorized"


class NotificationRecipient(BaseModel):
    user_id: str = Field(min_length=1, max_length=100)
    role: UserRole
    project_ids: list[str] = Field(default_factory=list)


class NotificationDispatchRequest(BaseModel):
    project_id: str = Field(min_length=1, max_length=100)
    title: str = Field(min_length=1, max_length=200)
    message: str = Field(min_length=1, max_length=1000)
    severity: RiskSeverity = RiskSeverity.HIGH
    recipients: list[NotificationRecipient] = Field(min_length=1)
    simulate_failure_for_user_ids: list[str] = Field(default_factory=list)


class NotificationRecord(BaseModel):
    id: str
    project_id: str
    recipient_user_id: str
    recipient_role: UserRole
    title: str
    message: str
    severity: RiskSeverity
    status: NotificationDeliveryStatus
    attempt: int = 1
    error_message: str | None = None
    read: bool = False
    created_at: datetime
    updated_at: datetime
