import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.enums import (
    ActionClass,
    ActionStatus,
    AgentRunStatus,
    EventType,
    QuotationStatus,
    RiskAlertStatus,
    RiskSeverity,
    TrustLabel,
)
from app.schemas import StrictInputModel

# ---------------------------------------------------------------------------
# FR-07: Suppliers & Products
# ---------------------------------------------------------------------------


class SupplierCreateRequest(StrictInputModel):
    name: str = Field(min_length=1, max_length=255)
    contact_name: str | None = Field(default=None, max_length=255)
    contact_email: str | None = Field(default=None, max_length=255)
    contact_phone: str | None = Field(default=None, max_length=60)
    coverage_areas: list[str] = Field(default_factory=list)
    categories: list[str] = Field(default_factory=list)
    trust_label: TrustLabel = TrustLabel.USER_PROVIDED


class SupplierUpdateRequest(StrictInputModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    contact_name: str | None = Field(default=None, max_length=255)
    contact_email: str | None = Field(default=None, max_length=255)
    contact_phone: str | None = Field(default=None, max_length=60)
    coverage_areas: list[str] | None = None
    categories: list[str] | None = None


class SupplierVerifyRequest(BaseModel):
    verification_status: str = Field(default="VERIFIED", min_length=1, max_length=60)
    trust_label: TrustLabel = TrustLabel.VERIFIED


class SupplierProductCreateRequest(BaseModel):
    material_id: uuid.UUID
    sku: str | None = Field(default=None, max_length=120)
    unit_price: Decimal = Field(gt=0)
    currency: str = Field(default="IDR", min_length=3, max_length=3)
    unit: str = Field(min_length=1, max_length=40)
    lead_time_days: int | None = Field(default=None, ge=0)
    warranty_terms: str | None = None
    trust_label: TrustLabel = TrustLabel.SUPPLIER_CLAIM
    source_ref: str | None = Field(default=None, max_length=255)


class SupplierProductOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    supplier_id: uuid.UUID
    material_id: uuid.UUID
    sku: str | None
    unit_price: Decimal
    currency: str
    original_price: Decimal | None
    original_currency: str | None
    unit: str
    lead_time_days: int | None
    warranty_terms: str | None
    trust_label: TrustLabel
    source_ref: str | None
    retrieved_at: datetime | None
    created_at: datetime
    updated_at: datetime


class SupplierOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    contact_name: str | None
    contact_email: str | None
    contact_phone: str | None
    coverage_areas: list[str]
    categories: list[str] = Field(default_factory=list)
    verification_status: str
    trust_label: TrustLabel
    products: list[SupplierProductOut] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


# ---------------------------------------------------------------------------
# FR-08: Quotations
# ---------------------------------------------------------------------------


class QuotationItemCreateRequest(StrictInputModel):
    description: str = Field(min_length=1)
    material_requirement_id: uuid.UUID | None = None
    supplier_product_id: uuid.UUID | None = None
    quantity: Decimal = Field(gt=0)
    unit: str = Field(min_length=1, max_length=40)
    unit_price: Decimal = Field(ge=0)
    delivery_cost: Decimal | None = Field(default=None, ge=0)
    additional_cost: Decimal = Field(default=Decimal("0"), ge=0)
    currency: str = Field(default="IDR", min_length=3, max_length=3)
    delivery_days: int | None = Field(default=None, ge=0)
    warranty_months: int | None = Field(default=None, ge=0)
    confidence: Decimal = Field(default=Decimal("1.0"), ge=0, le=1)
    trust_label: TrustLabel = TrustLabel.USER_PROVIDED


class QuotationCreateRequest(StrictInputModel):
    supplier_id: uuid.UUID
    document_id: uuid.UUID | None = None
    currency: str = Field(default="IDR", min_length=3, max_length=3)
    valid_until: date | None = None
    terms: dict[str, Any] = Field(default_factory=dict)
    tax_included: bool = False
    tax_rate_pct: Decimal = Field(default=Decimal("0"), ge=0, le=100)
    tax_note: str | None = Field(default=None, max_length=255)
    trust_label: TrustLabel = TrustLabel.USER_PROVIDED
    source_ref: str | None = Field(default=None, max_length=255)
    items: list[QuotationItemCreateRequest] = Field(min_length=1)


class QuotationItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    quotation_id: uuid.UUID
    material_requirement_id: uuid.UUID | None
    supplier_product_id: uuid.UUID | None
    description: str
    quantity: Decimal
    unit: str
    unit_price: Decimal
    delivery_cost: Decimal
    total_landed_cost: Decimal
    original_quantity: Decimal | None
    original_unit: str | None
    original_unit_price: Decimal | None
    original_currency: str | None
    delivery_days: int | None
    warranty_months: int | None
    confidence: Decimal | None
    trust_label: TrustLabel
    needs_confirmation: bool
    created_at: datetime


class QuotationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    supplier_id: uuid.UUID
    document_id: uuid.UUID | None
    status: QuotationStatus
    currency: str
    total_amount: Decimal | None
    valid_until: date | None
    terms: dict[str, Any]
    trust_label: TrustLabel
    source_ref: str | None
    user_confirmed_at: datetime | None
    data_version: int
    items: list[QuotationItemOut] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class QuotationRejectRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=300)


# ---------------------------------------------------------------------------
# FR-11: Supplier / Quotation Comparison
# ---------------------------------------------------------------------------


class SupplierComparisonRequest(BaseModel):
    description_query: str = Field(min_length=1, max_length=200)
    required_quantity: Decimal = Field(gt=0)
    required_unit: str = Field(min_length=1, max_length=40)
    delivery_area: str | None = Field(default=None, max_length=120)
    require_valid_status: bool = True
    require_document: bool = False
    as_of_date: date | None = None


class ComparisonOfferOut(BaseModel):
    quotation_id: uuid.UUID
    item_id: uuid.UUID
    supplier_id: uuid.UUID
    supplier_name: str
    quotation_status: QuotationStatus
    trust_label: TrustLabel
    eligible: bool
    disqualification_reasons: list[str] = Field(default_factory=list)
    comparable_unit: bool
    unit: str
    offered_quantity: Decimal | None = None
    unit_price: Decimal | None = None
    subtotal: Decimal
    delivery_cost: Decimal
    additional_cost: Decimal
    total_landed_cost: Decimal
    unknown_cost_components: list[str] = Field(default_factory=list)
    delivery_days: int | None = None
    warranty_months: int | None = None
    valid_until: date | None = None
    is_lowest_known_cost: bool = False


class SupplierComparisonOut(BaseModel):
    description_query: str
    required_quantity: Decimal
    required_unit: str
    normalized_required_quantity: Decimal | None = None
    normalized_required_unit: str | None = None
    eligible_offers: list[ComparisonOfferOut]
    ineligible_offers: list[ComparisonOfferOut]
    has_non_comparable_units: bool = False
    lowest_price_is_auto_best: bool = False
    notes: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# FR-13, FR-14, FR-15: Monitoring, Events, Risk Alerts
# ---------------------------------------------------------------------------


class MonitoringRuleUpsertRequest(BaseModel):
    rule_type: str = Field(min_length=1, max_length=80)
    cadence: str = Field(default="DAILY", min_length=1, max_length=60)
    threshold_config: dict[str, Any] = Field(
        default_factory=lambda: {
            "warning_pct": 80,
            "critical_pct": 100,
            "is_default": True,
        }
    )
    is_enabled: bool = True


class MonitoringRuleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    rule_type: str
    cadence: str
    threshold_config: dict[str, Any]
    is_enabled: bool
    last_run_at: datetime | None
    next_run_at: datetime | None
    created_at: datetime
    updated_at: datetime


class MonitoringRunResultOut(BaseModel):
    rule_id: uuid.UUID
    project_id: uuid.UUID
    status: str  # COMPLETED | SKIPPED | FAILED
    message: str
    next_run_at: datetime | None = None
    triggered_alert_id: uuid.UUID | None = None


class EventIngestRequest(BaseModel):
    event_type: EventType
    external_event_id: str = Field(min_length=1, max_length=160)
    payload: dict[str, Any] = Field(default_factory=dict)


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    event_type: EventType
    external_event_id: str
    payload: dict[str, Any]
    status: str
    received_at: datetime
    processed_at: datetime | None


class EventIngestOut(BaseModel):
    event: EventOut
    duplicate: bool
    matched_rule: str
    triggered_alert_id: uuid.UUID | None = None
    message: str


class RiskAlertOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    event_id: uuid.UUID | None
    severity: RiskSeverity
    status: RiskAlertStatus
    title: str
    impact_summary: str
    dismiss_reason: str | None
    dedupe_key: str
    created_at: datetime
    updated_at: datetime


class RiskAlertDismissRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def strip_reason(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Dismissal reason is required.")
        return stripped


# ---------------------------------------------------------------------------
# FR-16, FR-17, FR-19: Agent Orchestrator, Tools, Verification
# ---------------------------------------------------------------------------


class AgentInvestigateRequest(BaseModel):
    material_name: str = Field(min_length=1, max_length=200)
    quantity: Decimal = Field(gt=0)
    old_unit_price: Decimal = Field(ge=0)
    new_unit_price: Decimal = Field(ge=0)
    budget_baseline: Decimal | None = Field(default=None, gt=0)
    event_id: uuid.UUID | None = None
    source_ref: str = Field(default="Quotation update", max_length=255)


class AgentRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    trigger_type: str
    event_id: uuid.UUID | None
    status: AgentRunStatus
    goal: str
    context_refs: dict[str, Any]
    error_message: str | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime


class AgentToolExecuteRequest(BaseModel):
    tool_name: str = Field(min_length=1, max_length=120)
    agent_run_id: uuid.UUID
    idempotency_key: str = Field(min_length=1, max_length=160)
    payload: dict[str, Any] = Field(default_factory=dict)


class AgentActionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    agent_run_id: uuid.UUID
    project_id: uuid.UUID
    action_type: str
    action_class: ActionClass
    status: ActionStatus
    payload: dict[str, Any]
    data_version: int
    idempotency_key: str
    verification_evidence: dict[str, Any]
    verified_at: datetime | None
    created_at: datetime
    updated_at: datetime


class AgentActionVerifyRequest(BaseModel):
    expected_outcome: str = Field(min_length=1, max_length=300)
    observed_outcome: str | None = Field(default=None, max_length=300)
    evidence_ref: str | None = Field(default=None, max_length=500)
    risk_alert_id: uuid.UUID | None = None


class AgentActionVerifyOut(BaseModel):
    action: AgentActionOut
    verification_status: str  # PENDING_VERIFICATION | VERIFIED | MISMATCH
    risk_resolved: bool
    message: str


# ---------------------------------------------------------------------------
# FR-21, FR-23, FR-24: Notifications, External Search, RFQ Send
# ---------------------------------------------------------------------------


class NotificationDispatchRequest(BaseModel):
    recipient_user_ids: list[uuid.UUID] = Field(min_length=1)
    title: str = Field(min_length=1, max_length=200)
    message: str = Field(min_length=1, max_length=1000)
    severity: RiskSeverity = RiskSeverity.HIGH
    simulate_failure_user_ids: list[uuid.UUID] = Field(default_factory=list)


class NotificationResultOut(BaseModel):
    audit_log_id: uuid.UUID
    recipient_user_id: uuid.UUID
    status: str  # SENT | FAILED | BLOCKED_UNAUTHORIZED
    detail: str


class ExternalSupplierSearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=200)
    area: str | None = Field(default=None, max_length=120)
    provider_id: str | None = Field(default=None, max_length=100)
    simulate_provider_down: bool = False


class ExternalSupplierSearchOut(BaseModel):
    query: str
    external_available: bool
    fallback_used: bool
    warning: str | None = None
    results: list[dict[str, Any]]
    retrieved_at: datetime


class RfqSendRequest(BaseModel):
    supplier_id: uuid.UUID
    recipient_email: str = Field(min_length=3, max_length=255)
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=2000)
    approved: bool = False
    channel_enabled: bool = True
    simulate_missing_receipt: bool = False


class RfqSendOut(BaseModel):
    status: str  # SENT_CONFIRMED | SENT_UNCONFIRMED | DRAFT_ONLY | BLOCKED_NO_APPROVAL
    provider_message_id: str | None = None
    downloadable_draft: str | None = None
    detail: str
