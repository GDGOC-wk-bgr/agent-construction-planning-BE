import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.models.enums import TrustLabel


class MaterialTestCreateRequest(BaseModel):
    test_name: str = Field(..., min_length=2, max_length=255)
    standard_code: str | None = Field(default=None, max_length=120)
    result_summary: str | None = None
    passed: bool | None = None
    evidence_document_id: uuid.UUID | None = None
    trust_label: TrustLabel = TrustLabel.SUPPLIER_CLAIM
    tested_at: datetime | None = None


class MaterialTestOut(BaseModel):
    id: uuid.UUID
    material_id: uuid.UUID
    test_name: str
    standard_code: str | None
    result_summary: str | None
    passed: bool | None
    evidence_document_id: uuid.UUID | None
    trust_label: TrustLabel
    tested_at: datetime | None
    created_at: datetime

    model_config = {"from_attributes": True}


class CatalogMaterialCreateRequest(BaseModel):
    name: str = Field(..., min_length=2, max_length=255)
    category: str = Field(..., min_length=2, max_length=120)
    unit: str = Field(..., min_length=1, max_length=40)
    specifications: dict[str, Any] = Field(default_factory=dict)
    standards: list[str] = Field(default_factory=list)
    trust_label: TrustLabel = TrustLabel.SUPPLIER_CLAIM
    source_ref: str | None = Field(default=None, max_length=255)


class CatalogMaterialOut(BaseModel):
    id: uuid.UUID
    name: str
    category: str
    unit: str
    specifications: dict[str, Any]
    standards: list[str]
    trust_label: TrustLabel
    source_ref: str | None
    retrieved_at: datetime | None
    tests: list[MaterialTestOut]
    missing_critical_fields: list[str]
    created_at: datetime
    updated_at: datetime


class DocumentRegisterRequest(BaseModel):
    file_name: str = Field(..., min_length=1, max_length=255)
    content_type: str = Field(..., min_length=3, max_length=120)
    storage_path: str = Field(..., min_length=1, max_length=500)
    sha256: str = Field(..., min_length=64, max_length=64)
    trust_label: TrustLabel = TrustLabel.USER_PROVIDED
    source_ref: str | None = Field(default=None, max_length=255)


class DocumentOut(BaseModel):
    id: uuid.UUID
    project_id: uuid.UUID | None
    uploaded_by: uuid.UUID | None
    file_name: str
    content_type: str
    storage_path: str
    sha256: str
    trust_label: TrustLabel
    source_ref: str | None
    retrieved_at: datetime | None
    created_at: datetime

    model_config = {"from_attributes": True}
