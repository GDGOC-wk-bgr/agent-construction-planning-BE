from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field

from app.schemas.common import TrustState


class ExternalSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=200)
    area: str | None = Field(default=None, max_length=120)
    category: str | None = Field(default=None, max_length=120)
    provider_id: str | None = Field(default=None, max_length=100)
    simulate_provider_down: bool = False


class ExternalSearchHit(BaseModel):
    name: str
    area: str | None = None
    category: str | None = None
    source_type: str  # "internal" | "external"
    source_name: str
    reference_url: str | None = None
    trust_label: TrustState
    retrieved_at: datetime


class ExternalSearchResponse(BaseModel):
    query: str
    provider_used: str | None = None
    external_available: bool
    fallback_used: bool
    warning: str | None = None
    results: list[ExternalSearchHit]
    retrieved_at: datetime


class RfqDeliveryStatus(StrEnum):
    SENT_CONFIRMED = "sent_confirmed"
    SENT_UNCONFIRMED = "sent_unconfirmed"
    DRAFT_ONLY = "draft_only"
    BLOCKED_NO_APPROVAL = "blocked_no_approval"
    FAILED = "failed"


class RfqSendRequest(BaseModel):
    project_id: str = Field(min_length=1, max_length=100)
    supplier_id: str = Field(min_length=1, max_length=100)
    recipient_email: str = Field(min_length=3, max_length=200)
    channel: str = Field(default="email", min_length=1, max_length=50)
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=2000)
    approved: bool = False
    approved_by: str | None = Field(default=None, max_length=120)
    channel_enabled: bool = True
    simulate_missing_provider_receipt: bool = False
    simulate_failure: bool = False


class RfqSendRecord(BaseModel):
    id: str
    project_id: str
    supplier_id: str
    recipient_email: str
    channel: str
    subject: str
    status: RfqDeliveryStatus
    provider_message_id: str | None = None
    downloadable_draft: str | None = None
    approved: bool
    approved_by: str | None = None
    error_message: str | None = None
    created_at: datetime
