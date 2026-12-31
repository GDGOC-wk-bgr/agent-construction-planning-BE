from datetime import date, datetime
from enum import StrEnum

from pydantic import BaseModel, Field, field_validator

from app.schemas.common import TrustState


class QuotationStatus(StrEnum):
    """Quotation lifecycle states per TenderMate PRD §2.8."""

    DRAFT = "draft"
    RECEIVED = "received"
    NEEDS_REVIEW = "needs_review"
    VALID = "valid"
    EXPIRED = "expired"
    REJECTED = "rejected"


class QuotationDocument(BaseModel):
    """Immutable metadata for the original uploaded quotation file."""

    filename: str
    content_type: str
    size_bytes: int = Field(ge=0)
    sha256: str
    uploaded_at: datetime


class QuotationItemInput(BaseModel):
    material_name: str = Field(min_length=1, max_length=200)
    category: str | None = Field(default=None, max_length=120)
    specification: str | None = Field(default=None, max_length=300)
    quantity: float | None = Field(default=None, gt=0)
    unit: str | None = Field(default=None, max_length=50)
    unit_price: float | None = Field(default=None, ge=0)
    delivery_cost: float | None = Field(default=None, ge=0)
    additional_cost: float | None = Field(default=None, ge=0)
    currency: str = Field(default="IDR", min_length=3, max_length=10)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    source_note: str | None = Field(default=None, max_length=300)

    @field_validator("material_name")
    @classmethod
    def strip_material_name(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Material name cannot be empty.")
        return stripped

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        return value.strip().upper()


class QuotationItemRecord(BaseModel):
    id: str
    material_name: str
    category: str | None = None
    specification: str | None = None
    # Original values preserved untouched for audit (PRD §5.4).
    original_quantity: float | None = None
    original_unit: str | None = None
    original_unit_price: float | None = None
    currency: str = "IDR"
    # Normalized values (None when unit/value is unknown or ambiguous).
    normalized_quantity: float | None = None
    normalized_unit: str | None = None
    normalized_unit_price: float | None = None
    normalization_factor: float | None = None
    # Costs (None = UNKNOWN, never assumed to be 0).
    subtotal: float | None = None
    delivery_cost: float | None = None
    additional_cost: float | None = None
    # Review & trust state.
    confidence: float = 1.0
    trust_label: TrustState = TrustState.USER_PROVIDED
    needs_review: bool = False
    review_reasons: list[str] = Field(default_factory=list)
    confirmed: bool = False
    source_note: str | None = None


class QuotationCreate(BaseModel):
    supplier_id: str = Field(min_length=1, max_length=100)
    reference_number: str | None = Field(default=None, max_length=120)
    source_label: str | None = Field(default=None, max_length=250)
    valid_until: date | None = None
    delivery_days: int | None = Field(default=None, ge=0)
    warranty_terms: str | None = Field(default=None, max_length=300)
    payment_terms: str | None = Field(default=None, max_length=300)
    notes: str | None = Field(default=None, max_length=500)
    trust_label: TrustState = TrustState.USER_PROVIDED
    items: list[QuotationItemInput] = Field(min_length=1)


class QuotationItemCorrection(BaseModel):
    item_id: str
    quantity: float | None = Field(default=None, gt=0)
    unit: str | None = Field(default=None, max_length=50)
    unit_price: float | None = Field(default=None, ge=0)
    delivery_cost: float | None = Field(default=None, ge=0)
    additional_cost: float | None = Field(default=None, ge=0)


class QuotationConfirmRequest(BaseModel):
    confirmed_by: str = Field(min_length=1, max_length=120)
    corrections: list[QuotationItemCorrection] = Field(default_factory=list)
    note: str | None = Field(default=None, max_length=300)


class QuotationRejectRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=300)


class QuotationRecord(BaseModel):
    id: str
    supplier_id: str
    reference_number: str | None = None
    status: QuotationStatus
    trust_label: TrustState
    source_label: str
    valid_until: date | None = None
    delivery_days: int | None = None
    warranty_terms: str | None = None
    payment_terms: str | None = None
    notes: str | None = None
    document: QuotationDocument | None = None
    items: list[QuotationItemRecord]
    needs_review: bool
    review_reasons: list[str] = Field(default_factory=list)
    confirmed_by: str | None = None
    confirmed_at: datetime | None = None
    rejection_reason: str | None = None
    created_at: datetime
    updated_at: datetime


class QuotationListResponse(BaseModel):
    items: list[QuotationRecord]
    total: int
