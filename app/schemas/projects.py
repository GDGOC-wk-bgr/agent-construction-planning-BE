import uuid
from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, Field, model_validator

from app.models.enums import ProjectRole, ProjectStatus
from app.schemas import StrictInputModel


class ProjectLocationInput(StrictInputModel):
    address: str = Field(..., min_length=3)
    city: str | None = Field(default=None, max_length=120)
    province: str | None = Field(default=None, max_length=120)
    country: str = Field(default="Indonesia", max_length=80)
    latitude: Decimal | None = Field(default=None, ge=-90, le=90)
    longitude: Decimal | None = Field(default=None, ge=-180, le=180)
    source: str | None = Field(default="USER_PROVIDED", max_length=120)

    @model_validator(mode="after")
    def validate_coordinate_pair(self) -> "ProjectLocationInput":
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError(
                "Lintang (latitude) dan bujur (longitude) harus diisi berpasangan."
            )
        return self


class ProjectLocationOut(BaseModel):
    id: uuid.UUID
    address: str
    city: str | None
    province: str | None
    country: str
    latitude: Decimal | None
    longitude: Decimal | None
    source: str | None
    captured_at: datetime | None

    model_config = {"from_attributes": True}


class ProjectCreateRequest(StrictInputModel):
    name: str = Field(..., min_length=2, max_length=255)
    project_type: str = Field(..., min_length=2, max_length=100)
    organization_id: uuid.UUID | None = None
    currency: str = Field(default="IDR", min_length=3, max_length=3)
    total_budget: Decimal | None = Field(default=None, ge=0)
    start_date: date | None = None
    target_end_date: date | None = None
    location: ProjectLocationInput | None = None


class ProjectUpdateRequest(StrictInputModel):
    name: str | None = Field(default=None, min_length=2, max_length=255)
    project_type: str | None = Field(default=None, min_length=2, max_length=100)
    status: ProjectStatus | None = None
    total_budget: Decimal | None = Field(default=None, ge=0)
    start_date: date | None = None
    target_end_date: date | None = None


class ProjectOut(BaseModel):
    id: uuid.UUID
    owner_id: uuid.UUID
    organization_id: uuid.UUID | None
    name: str
    project_type: str
    status: ProjectStatus
    currency: str
    total_budget: Decimal | None
    start_date: date | None
    target_end_date: date | None
    location: ProjectLocationOut | None = None
    current_user_role: ProjectRole | None = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class ProjectMemberUpsertRequest(StrictInputModel):
    email: str = Field(..., min_length=3, max_length=255)
    role: ProjectRole = ProjectRole.VIEWER


class ProjectMemberOut(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    email: str
    full_name: str
    role: ProjectRole
    created_at: datetime


class ProjectSummaryOut(BaseModel):
    project_id: uuid.UUID
    name: str
    status: ProjectStatus
    currency: str
    total_budget: Decimal
    baseline_amount: Decimal
    committed_amount: Decimal
    actual_amount: Decimal
    remaining_budget: Decimal
    forecast_amount: Decimal
    variance_amount: Decimal
    material_requirements_count: int
    open_risk_alerts_count: int
    pending_approvals_count: int
