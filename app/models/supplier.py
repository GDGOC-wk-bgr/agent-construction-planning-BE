import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, Enum, ForeignKey, Integer, Numeric, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base
from app.models.enums import QuotationStatus, TrustLabel
from app.models.mixins import CreatedAtMixin, TimestampMixin, UUIDPrimaryKeyMixin


class Supplier(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "suppliers"

    name: Mapped[str] = mapped_column(String(255), nullable=False)
    contact_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    contact_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    contact_phone: Mapped[str | None] = mapped_column(String(60), nullable=True)
    coverage_areas: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    categories: Mapped[list] = mapped_column(
        JSONB, default=list, server_default="[]", nullable=False
    )
    verification_status: Mapped[str] = mapped_column(
        String(60),
        default="UNVERIFIED",
        nullable=False,
    )
    trust_label: Mapped[TrustLabel] = mapped_column(
        Enum(TrustLabel, name="trust_label"),
        default=TrustLabel.SUPPLIER_CLAIM,
        nullable=False,
    )

    products: Mapped[list["SupplierProduct"]] = relationship(
        back_populates="supplier",
        cascade="all, delete-orphan",
    )


class SupplierProduct(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "supplier_products"

    supplier_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("suppliers.id", ondelete="CASCADE"),
        nullable=False,
    )
    material_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("materials.id", ondelete="CASCADE"),
        nullable=False,
    )
    sku: Mapped[str | None] = mapped_column(String(120), nullable=True)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="IDR", nullable=False)
    original_price: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    original_currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    unit: Mapped[str] = mapped_column(String(40), nullable=False)
    lead_time_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    warranty_terms: Mapped[str | None] = mapped_column(Text, nullable=True)
    trust_label: Mapped[TrustLabel] = mapped_column(
        Enum(TrustLabel, name="trust_label"),
        default=TrustLabel.SUPPLIER_CLAIM,
        nullable=False,
    )
    source_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    retrieved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    supplier: Mapped["Supplier"] = relationship(back_populates="products")


class Quotation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "quotations"

    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    supplier_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("suppliers.id", ondelete="RESTRICT"),
        nullable=False,
    )
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("documents.id", ondelete="SET NULL"),
        nullable=True,
    )
    status: Mapped[QuotationStatus] = mapped_column(
        Enum(QuotationStatus, name="quotation_status"),
        default=QuotationStatus.DRAFT,
        nullable=False,
    )
    currency: Mapped[str] = mapped_column(String(3), default="IDR", nullable=False)
    total_amount: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    valid_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    terms: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    trust_label: Mapped[TrustLabel] = mapped_column(
        Enum(TrustLabel, name="trust_label"),
        default=TrustLabel.SUPPLIER_CLAIM,
        nullable=False,
    )
    source_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    user_confirmed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    data_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)

    items: Mapped[list["QuotationItem"]] = relationship(
        back_populates="quotation",
        cascade="all, delete-orphan",
    )


class QuotationItem(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "quotation_items"

    quotation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("quotations.id", ondelete="CASCADE"),
        nullable=False,
    )
    material_requirement_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("material_requirements.id", ondelete="SET NULL"),
        nullable=True,
    )
    supplier_product_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("supplier_products.id", ondelete="SET NULL"),
        nullable=True,
    )
    description: Mapped[str] = mapped_column(Text, nullable=False)
    quantity: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    unit: Mapped[str] = mapped_column(String(40), nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    delivery_cost: Mapped[Decimal] = mapped_column(
        Numeric(18, 2),
        default=Decimal("0"),
        nullable=False,
    )
    total_landed_cost: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    original_quantity: Mapped[Decimal | None] = mapped_column(Numeric(18, 4), nullable=True)
    original_unit: Mapped[str | None] = mapped_column(String(40), nullable=True)
    original_unit_price: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    original_currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    delivery_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    warranty_months: Mapped[int | None] = mapped_column(Integer, nullable=True)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4), nullable=True)
    trust_label: Mapped[TrustLabel] = mapped_column(
        Enum(TrustLabel, name="trust_label"),
        default=TrustLabel.SUPPLIER_CLAIM,
        nullable=False,
    )
    needs_confirmation: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    quotation: Mapped["Quotation"] = relationship(back_populates="items")
