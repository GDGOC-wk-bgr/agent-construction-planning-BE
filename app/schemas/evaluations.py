import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field

from app.models.enums import RecommendationStatus


class ScoringWeights(BaseModel):
    quality: Decimal = Field(default=Decimal("0.35"), ge=0, le=1)
    geo: Decimal = Field(default=Decimal("0.25"), ge=0, le=1)
    cost: Decimal = Field(default=Decimal("0.20"), ge=0, le=1)
    availability: Decimal = Field(default=Decimal("0.10"), ge=0, le=1)
    warranty: Decimal = Field(default=Decimal("0.10"), ge=0, le=1)


class CandidateInput(BaseModel):
    material_id: uuid.UUID | None = None
    quotation_item_id: uuid.UUID | None = None
    label: str | None = None
    unit_price: Decimal | None = Field(default=None, ge=0)
    offered_quantity: Decimal | None = Field(default=None, gt=0)
    delivery_days: int | None = Field(default=None, ge=0)
    warranty_months: int | None = Field(default=None, ge=0)
    geo_fit_score: Decimal | None = Field(default=None, ge=0, le=100)


class EvaluateMaterialRequest(BaseModel):
    material_requirement_id: uuid.UUID
    candidates: list[CandidateInput] = Field(..., min_length=1)
    weights: ScoringWeights = Field(default_factory=ScoringWeights)


class EvaluationOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    material_requirement_id: uuid.UUID
    material_id: uuid.UUID | None
    quotation_item_id: uuid.UUID | None
    is_eligible: bool
    eligibility_failures: list[str]
    unknown_fields: list[str]
    score_quality: Decimal | None
    score_geo: Decimal | None
    score_cost: Decimal | None
    score_availability: Decimal | None
    score_warranty: Decimal | None
    total_score: Decimal | None
    weights_used: dict[str, Any]
    data_version: int
    created_at: datetime

    model_config = {"from_attributes": True}


class RecommendationOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    material_requirement_id: uuid.UUID
    evaluation_id: uuid.UUID
    status: RecommendationStatus
    rationale: str
    risks: list[str]
    evidence_refs: list[str]
    data_version: int
    decided_by: uuid.UUID | None
    decided_at: datetime | None
    created_at: datetime
    evaluation: EvaluationOut | None = None

    model_config = {"from_attributes": True}


class EvaluateMaterialResponse(BaseModel):
    material_requirement_id: uuid.UUID
    data_version: int
    evaluations: list[EvaluationOut]
    recommendations: list[RecommendationOut]


class RecommendationDecisionRequest(BaseModel):
    status: RecommendationStatus
    note: str | None = None
