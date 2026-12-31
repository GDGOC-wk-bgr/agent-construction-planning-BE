import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, Enum, ForeignKey, Integer, Numeric, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base
from app.models.enums import TrustLabel
from app.models.mixins import CreatedAtMixin, TimestampMixin, UUIDPrimaryKeyMixin


class Material(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "materials"

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str] = mapped_column(String(120), index=True, nullable=False)
    unit: Mapped[str] = mapped_column(String(40), nullable=False)
    specifications: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    standards: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    trust_label: Mapped[TrustLabel] = mapped_column(
        Enum(TrustLabel, name="trust_label"),
        default=TrustLabel.UNKNOWN,
        nullable=False,
    )
    source_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    retrieved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    tests: Mapped[list["MaterialTest"]] = relationship(
        back_populates="material",
        cascade="all, delete-orphan",
    )


class MaterialTest(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "material_tests"

    material_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("materials.id", ondelete="CASCADE"),
        nullable=False,
    )
    test_name: Mapped[str] = mapped_column(String(255), nullable=False)
    standard_code: Mapped[str | None] = mapped_column(String(120), nullable=True)
    result_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    passed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    evidence_document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("documents.id", ondelete="SET NULL"),
        nullable=True,
    )
    trust_label: Mapped[TrustLabel] = mapped_column(
        Enum(TrustLabel, name="trust_label"),
        default=TrustLabel.UNKNOWN,
        nullable=False,
    )
    tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    material: Mapped["Material"] = relationship(back_populates="tests")


class MaterialRequirement(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "material_requirements"

    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    material_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("materials.id", ondelete="SET NULL"),
        nullable=True,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    category: Mapped[str] = mapped_column(String(120), nullable=False)
    function_purpose: Mapped[str | None] = mapped_column(Text, nullable=True)
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    unit: Mapped[str] = mapped_column(String(40), nullable=False)
    original_quantity: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    original_unit: Mapped[str | None] = mapped_column(String(40), nullable=True)
    estimated_unit_price: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    required_specs: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    constraints: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    required_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    evidence_notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    trust_label: Mapped[TrustLabel] = mapped_column(
        Enum(TrustLabel, name="trust_label"),
        default=TrustLabel.USER_PROVIDED,
        nullable=False,
    )
    data_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
