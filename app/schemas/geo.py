import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field

from app.models.enums import TrustLabel
from app.schemas.projects import ProjectLocationOut


class GeoProfileCreateRequest(BaseModel):
    attributes: dict[str, Any] = Field(default_factory=dict)
    provider: str = Field(default="MANUAL_INPUT", min_length=1, max_length=120)
    trust_label: TrustLabel = TrustLabel.USER_PROVIDED
    confidence: Decimal | None = Field(default=None, ge=0, le=1)
    fresh_until: datetime | None = None
    is_manual_override: bool = False


class GeographicProfileOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    attributes: dict[str, Any]
    provider: str
    trust_label: TrustLabel
    confidence: Decimal | None
    retrieved_at: datetime | None
    fresh_until: datetime | None
    is_manual_override: bool
    missing_attributes: list[str]
    created_at: datetime


class GeoOverviewOut(BaseModel):
    project_id: uuid.UUID
    location: ProjectLocationOut | None
    profile: GeographicProfileOut | None
    missing_attributes: list[str]
