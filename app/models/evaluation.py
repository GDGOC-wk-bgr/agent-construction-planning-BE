import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, DateTime, Enum, ForeignKey, Integer, Numeric, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base
from app.models.enums import RecommendationStatus
from app.models.mixins import CreatedAtMixin, UUIDPrimaryKeyMixin


class Evaluation(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "evaluations"

    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    material_requirement_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("material_requirements.id", ondelete="CASCADE"),
        nullable=False,
    )
    material_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("materials.id", ondelete="SET NULL"),
        nullable=True,
    )
    quotation_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("quotation_items.id", ondelete="SET NULL"),
        nullable=True,
    )
    is_eligible: Mapped[bool] = mapped_column(Boolean, nullable=False)
    eligibility_failures: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    unknown_fields: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    score_quality: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    score_geo: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    score_cost: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    score_availability: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    score_warranty: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    total_score: Mapped[Decimal | None] = mapped_column(Numeric(6, 2), nullable=True)
    weights_used: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    data_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class Recommendation(UUIDPrimaryKeyMixin, CreatedAtMixin, Base):
    __tablename__ = "recommendations"

    project_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("projects.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    material_requirement_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("material_requirements.id", ondelete="CASCADE"),
        nullable=False,
    )
    evaluation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("evaluations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    status: Mapped[RecommendationStatus] = mapped_column(
        Enum(RecommendationStatus, name="recommendation_status"),
        default=RecommendationStatus.GENERATED,
        nullable=False,
    )
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    risks: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    evidence_refs: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    data_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
