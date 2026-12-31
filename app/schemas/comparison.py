from datetime import date, datetime

from pydantic import BaseModel, Field

from app.schemas.common import TrustState
from app.schemas.quotation import QuotationStatus


class SupplierComparisonRequest(BaseModel):
    material_name: str = Field(min_length=1, max_length=200)
    category: str | None = Field(default=None, max_length=120)
    required_specification: str | None = Field(default=None, max_length=300)
    required_quantity: float = Field(gt=0)
    required_unit: str = Field(min_length=1, max_length=50)
    delivery_area: str | None = Field(default=None, max_length=120)
    require_valid_status: bool = True
    require_supporting_doc: bool = False
    quotation_ids: list[str] | None = None
    as_of_date: date | None = None


class ComparisonOfferResult(BaseModel):
    quotation_id: str
    item_id: str
    supplier_id: str
    supplier_name: str
    supplier_trust_status: TrustState
    quotation_status: QuotationStatus
    quotation_trust_label: TrustState
    valid_until: date | None = None
    eligible: bool
    disqualification_reasons: list[str] = Field(default_factory=list)
    comparable_unit: bool
    original_unit: str | None = None
    original_quantity: float | None = None
    original_unit_price: float | None = None
    normalized_unit: str | None = None
    normalized_quantity: float | None = None
    normalized_unit_price: float | None = None
    # Cost breakdown (BR-03 total landed cost).
    item_subtotal: float | None = None
    subtotal: float | None = None
    delivery_cost: float | None = None
    additional_cost: float | None = None
    total_landed_cost: float | None = None
    has_unknown_costs: bool = False
    unknown_cost_components: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    # Non-price comparison factors.
    delivery_days: int | None = None
    warranty_terms: str | None = None
    payment_terms: str | None = None
    has_document: bool = False
    source_label: str
    updated_at: datetime
    is_lowest_known_cost: bool = False


class SupplierComparisonResponse(BaseModel):
    material_name: str
    required_quantity: float
    required_unit: str
    normalized_required_quantity: float | None = None
    normalized_required_unit: str | None = None
    delivery_area: str | None = None
    eligible_offers: list[ComparisonOfferResult]
    ineligible_offers: list[ComparisonOfferResult]
    has_non_comparable_units: bool = False
    lowest_price_is_auto_best: bool = False
    notes: list[str] = Field(default_factory=list)
