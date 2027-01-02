import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field

from app.models.enums import TrustLabel
from app.schemas import StrictInputModel


class MaterialRequirementCreate(StrictInputModel):
    material_id: uuid.UUID | None = None
    name: str = Field(..., min_length=1, max_length=255)
    category: str = Field(..., min_length=1, max_length=120)
    function_purpose: str | None = None
    quantity: Decimal = Field(..., gt=0)
    unit: str = Field(..., min_length=1, max_length=40)
    estimated_unit_price: Decimal | None = Field(default=None, ge=0)
    required_specs: dict[str, Any] = Field(default_factory=dict)
    constraints: dict[str, Any] = Field(default_factory=dict)
    required_date: date | None = None
    evidence_notes: str | None = None
    link_to_budget: bool = True


class MaterialRequirementUpdate(StrictInputModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    category: str | None = Field(default=None, min_length=1, max_length=120)
    function_purpose: str | None = None
    quantity: Decimal | None = Field(default=None, gt=0)
    unit: str | None = Field(default=None, min_length=1, max_length=40)
    estimated_unit_price: Decimal | None = Field(default=None, ge=0)
    required_specs: dict[str, Any] | None = None
    constraints: dict[str, Any] | None = None
    required_date: date | None = None
    evidence_notes: str | None = None


class MaterialRequirementOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    material_id: uuid.UUID | None
    name: str
    category: str
    function_purpose: str | None
    quantity: Decimal
    unit: str
    original_quantity: Decimal | None
    original_unit: str | None
    estimated_unit_price: Decimal | None
    total_estimate: Decimal | None
    required_specs: dict[str, Any]
    constraints: dict[str, Any]
    required_date: date | None
    evidence_notes: str | None
    trust_label: TrustLabel
    data_version: int
    created_at: datetime
    updated_at: datetime


class RabRowError(BaseModel):
    row_number: int
    field: str
    message: str


class RabNormalizedRow(BaseModel):
    row_number: int
    name: str
    category: str
    function_purpose: str | None = None
    quantity: Decimal
    unit: str
    estimated_unit_price: Decimal | None = None
    required_specs: dict[str, Any] = Field(default_factory=dict)
    required_date: date | None = None
    evidence_notes: str | None = None


class RabPreviewJsonRequest(BaseModel):
    rows: list[dict[str, Any]] = Field(..., min_length=1)
    column_mapping: dict[str, str] = Field(default_factory=dict)


class RabPreviewResponse(BaseModel):
    total_rows: int
    valid_count: int
    error_count: int
    valid_rows: list[RabNormalizedRow]
    errors: list[RabRowError]


class RabConfirmRequest(BaseModel):
    import_batch_key: str = Field(..., min_length=4, max_length=120)
    rows: list[RabNormalizedRow] = Field(..., min_length=1)
    link_to_budget: bool = True


class RabConfirmResponse(BaseModel):
    import_batch_key: str
    created_count: int
    skipped_duplicate: bool
    items: list[MaterialRequirementOut]
