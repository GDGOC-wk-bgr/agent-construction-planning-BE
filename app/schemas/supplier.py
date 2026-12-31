from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from app.schemas.common import TrustState


def _normalize_string_list(values: list[str]) -> list[str]:
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in values:
        item = raw.strip()
        if not item:
            continue
        key = item.casefold()
        if key not in seen:
            seen.add(key)
            cleaned.append(item)
    return cleaned


class SupplierProductCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    unit_price: float = Field(gt=0)
    unit: str = Field(min_length=1, max_length=50)
    evidence: str | None = Field(default=None, max_length=500)
    evidence_trust: TrustState = TrustState.USER_PROVIDED

    @field_validator("name", "unit")
    @classmethod
    def strip_required_text(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Field cannot be empty or whitespace only.")
        return stripped

    @field_validator("evidence")
    @classmethod
    def normalize_optional_evidence(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        return stripped or None


class SupplierProductOffer(BaseModel):
    id: str
    name: str
    unit_price: float
    unit: str
    evidence: str
    evidence_trust: TrustState
    source_updated_at: datetime


class SupplierCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    tagline: str | None = Field(default=None, max_length=300)
    service_areas: list[str] = Field(min_length=1)
    categories: list[str] = Field(min_length=1)
    source_label: str | None = Field(default=None, max_length=250)
    contributor_name: str | None = Field(default=None, max_length=120)
    contact_person: str | None = Field(default=None, max_length=120)
    phone: str | None = Field(default=None, max_length=60)
    email: str | None = Field(default=None, max_length=200)
    address: str | None = Field(default=None, max_length=400)
    delivery_coverage: str | None = Field(default=None, max_length=300)
    supporting_docs: list[str] = Field(default_factory=list)
    performance_summary: str | None = Field(default=None, max_length=500)

    @field_validator("name")
    @classmethod
    def strip_name(cls, value: str) -> str:
        stripped = value.strip()
        if not stripped:
            raise ValueError("Supplier name cannot be empty.")
        return stripped

    @field_validator("service_areas", "categories")
    @classmethod
    def validate_non_empty_list(cls, value: list[str]) -> list[str]:
        cleaned = _normalize_string_list(value)
        if not cleaned:
            raise ValueError("At least one non-empty entry is required.")
        return cleaned

    @field_validator("supporting_docs")
    @classmethod
    def clean_docs(cls, value: list[str]) -> list[str]:
        return _normalize_string_list(value)


class SupplierUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    tagline: str | None = Field(default=None, max_length=300)
    service_areas: list[str] | None = None
    categories: list[str] | None = None
    contact_person: str | None = Field(default=None, max_length=120)
    phone: str | None = Field(default=None, max_length=60)
    email: str | None = Field(default=None, max_length=200)
    address: str | None = Field(default=None, max_length=400)
    delivery_coverage: str | None = Field(default=None, max_length=300)
    supporting_docs: list[str] | None = None
    performance_summary: str | None = Field(default=None, max_length=500)

    @field_validator("name")
    @classmethod
    def strip_optional_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("Supplier name cannot be empty.")
        return stripped

    @field_validator("service_areas", "categories")
    @classmethod
    def validate_optional_non_empty_list(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        cleaned = _normalize_string_list(value)
        if not cleaned:
            raise ValueError("At least one non-empty entry is required.")
        return cleaned

    @field_validator("supporting_docs")
    @classmethod
    def clean_optional_docs(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return _normalize_string_list(value)


class SupplierShortlistRequest(BaseModel):
    shortlisted: bool


class SupplierVerifyRequest(BaseModel):
    source_label: str = Field(
        default="Verifikasi dokumen legalitas internal",
        min_length=1,
        max_length=250,
    )


class SupplierArchiveRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=300)


class SupplierRecord(BaseModel):
    id: str
    name: str
    tagline: str
    service_areas: list[str]
    categories: list[str]
    trust_status: TrustState
    shortlisted: bool = False
    archived: bool = False
    archive_reason: str | None = None
    source_label: str
    updated_at: datetime
    contributor_name: str | None = None
    verified_at: datetime | None = None
    is_stale: bool = False
    contact_person: str | None = None
    phone: str | None = None
    email: str | None = None
    address: str | None = None
    delivery_coverage: str | None = None
    delivery_trust: TrustState = TrustState.UNKNOWN
    supporting_docs: list[str] = Field(default_factory=list)
    performance_summary: str | None = None
    products: list[SupplierProductOffer] = Field(default_factory=list)


class SupplierListResponse(BaseModel):
    items: list[SupplierRecord]
    total: int
    available_areas: list[str]
    available_categories: list[str]
