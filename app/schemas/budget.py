import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, Field

from app.models.enums import TransactionType
from app.schemas import StrictInputModel


class BudgetItemCreateRequest(StrictInputModel):
    material_requirement_id: uuid.UUID | None = None
    category: str = Field(..., min_length=1, max_length=120)
    item_name: str = Field(..., min_length=1, max_length=255)
    baseline_amount: Decimal = Field(..., ge=0)
    currency: str = Field(default="IDR", min_length=3, max_length=3)


class BudgetItemOut(BaseModel):
    id: uuid.UUID
    budget_id: uuid.UUID
    material_requirement_id: uuid.UUID | None
    category: str
    item_name: str
    baseline_amount: Decimal
    committed_amount: Decimal
    actual_amount: Decimal
    remaining_amount: Decimal
    variance_amount: Decimal
    currency: str


class BudgetOverviewOut(BaseModel):
    budget_id: uuid.UUID
    project_id: uuid.UUID
    name: str
    currency: str
    total_baseline: Decimal
    total_committed: Decimal
    total_actual: Decimal
    remaining_budget: Decimal
    forecast_total: Decimal
    variance_total: Decimal
    warning_threshold_pct: Decimal
    critical_threshold_pct: Decimal
    items: list[BudgetItemOut]


class TransactionCreateRequest(StrictInputModel):
    budget_item_id: uuid.UUID
    purchase_order_id: uuid.UUID | None = None
    transaction_type: TransactionType
    amount: Decimal = Field(..., gt=0)
    currency: str = Field(default="IDR", min_length=3, max_length=3)
    original_amount: Decimal | None = None
    original_currency: str | None = Field(default=None, min_length=3, max_length=3)
    reference_no: str | None = Field(default=None, max_length=120)
    idempotency_key: str = Field(..., min_length=4, max_length=120)
    convert_from_committed: bool = False


class TransactionOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID
    budget_item_id: uuid.UUID
    purchase_order_id: uuid.UUID | None
    transaction_type: TransactionType
    amount: Decimal
    currency: str
    original_amount: Decimal | None
    original_currency: str | None
    reference_no: str | None
    idempotency_key: str
    recorded_by: uuid.UUID
    recorded_at: datetime

    model_config = {"from_attributes": True}
