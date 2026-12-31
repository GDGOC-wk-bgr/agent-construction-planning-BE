from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field, field_validator


class ProjectStatus(StrEnum):
    """Project lifecycle states per TenderMate PRD §2.8."""

    DRAFT = "draft"
    ACTIVE = "active"
    ON_HOLD = "on_hold"
    COMPLETED = "completed"
    ARCHIVED = "archived"


class EventType(StrEnum):
    """Supported internal event catalogue (EV-01 through EV-08)."""

    QUOTATION_RECEIVED = "QUOTATION_RECEIVED"
    PRICE_UPDATED = "PRICE_UPDATED"
    PURCHASE_RECORDED = "PURCHASE_RECORDED"
    REQUIREMENT_CHANGED = "REQUIREMENT_CHANGED"
    DELIVERY_STATUS_CHANGED = "DELIVERY_STATUS_CHANGED"
    BUDGET_THRESHOLD_REACHED = "BUDGET_THRESHOLD_REACHED"
    GEO_PROFILE_UPDATED = "GEO_PROFILE_UPDATED"
    QUOTATION_EXPIRING = "QUOTATION_EXPIRING"


class RiskSeverity(StrEnum):
    """Risk severity levels per TenderMate MVP Requirements §3.6."""

    INFO = "info"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class RiskAlertStatus(StrEnum):
    """Risk alert lifecycle states per TenderMate PRD §2.8."""

    OPEN = "open"
    ACKNOWLEDGED = "acknowledged"
    INVESTIGATING = "investigating"
    ACTION_PENDING = "action_pending"
    RESOLVED = "resolved"
    DISMISSED = "dismissed"


class MonitoringRunStatus(StrEnum):
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"


class MonitoringScheduleUpsert(BaseModel):
    project_id: str = Field(min_length=1, max_length=100)
    project_status: ProjectStatus = ProjectStatus.ACTIVE
    enabled: bool = True
    allow_non_active: bool = False
    cadence_minutes: int = Field(default=1440, ge=1)
    sources: list[str] = Field(default_factory=lambda: ["quotations", "budget", "deliveries"])
    # BR-06: default thresholds 80% warning / 100% critical (configurable per project).
    warning_threshold_pct: float = Field(default=80.0, gt=0, le=200)
    critical_threshold_pct: float = Field(default=100.0, gt=0, le=300)
    is_default_threshold: bool = True
    max_retries: int = Field(default=3, ge=0, le=10)
    budget_used_pct: float | None = Field(default=None, ge=0)


class MonitoringScheduleRecord(MonitoringScheduleUpsert):
    next_run_at: datetime | None = None
    last_run_at: datetime | None = None
    consecutive_failures: int = 0
    updated_at: datetime


class MonitoringRunTrigger(BaseModel):
    simulate_failure: bool = False
    error_detail: str | None = Field(default=None, max_length=300)
    budget_used_pct: float | None = Field(default=None, ge=0)


class MonitoringRunRecord(BaseModel):
    id: str
    project_id: str
    status: MonitoringRunStatus
    attempt: int = 1
    max_retries: int = 3
    error_message: str | None = None
    next_retry_at: datetime | None = None
    next_run_at: datetime | None = None
    findings: list[str] = Field(default_factory=list)
    triggered_alert_ids: list[str] = Field(default_factory=list)
    started_at: datetime
    finished_at: datetime


class MonitoringEventInput(BaseModel):
    event_id: str = Field(min_length=1, max_length=120)
    event_type: EventType
    project_id: str = Field(min_length=1, max_length=100)
    occurred_at: datetime
    source_label: str = Field(default="internal_event", min_length=1, max_length=200)
    affected_item: str | None = Field(default=None, max_length=200)
    freshness_minutes: int | None = Field(default=None, ge=0)
    payload: dict[str, Any] = Field(default_factory=dict)

    @field_validator("event_id", "project_id")
    @classmethod
    def strip_ids(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Identifier cannot be empty.")
        return stripped


class MonitoringEventRecord(MonitoringEventInput):
    matched_rule: str
    triggered_alert_id: str | None = None
    received_at: datetime


class MonitoringEventResult(BaseModel):
    event_id: str
    event_type: EventType
    project_id: str
    duplicate: bool
    matched_rule: str
    triggered_alert_id: str | None = None
    message: str
    received_at: datetime


class RiskAlertRecord(BaseModel):
    id: str
    project_id: str
    dedupe_key: str
    event_type: EventType | None = None
    affected_item: str
    severity: RiskSeverity
    status: RiskAlertStatus = RiskAlertStatus.OPEN
    title: str
    evidence: list[str] = Field(default_factory=list)
    recommended_next_step: str
    occurrence_count: int = 1
    escalated: bool = False
    is_default_threshold: bool = False
    dismiss_reason: str | None = None
    created_at: datetime
    updated_at: datetime


class RiskAlertDismissRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=300)

    @field_validator("reason")
    @classmethod
    def strip_reason(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Dismissal reason is required.")
        return stripped
