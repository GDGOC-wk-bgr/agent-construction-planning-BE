import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.deps import CurrentUser, DbSession, require_project_access
from app.models.agent import AuditLog
from app.models.enums import ProjectRole, QuotationStatus
from app.models.supplier import Quotation, QuotationItem, Supplier
from app.schemas.procurement_ext import (
    ComparisonOfferOut,
    QuotationCreateRequest,
    QuotationOut,
    QuotationRejectRequest,
    RfqSendOut,
    RfqSendRequest,
    SupplierComparisonOut,
    SupplierComparisonRequest,
)

router = APIRouter(
    prefix="/projects/{project_id}",
    tags=["Quotations, Comparison & RFQ (FR-08, FR-11, FR-24)"],
)

_WRITE_ROLES = [ProjectRole.OWNER, ProjectRole.PROJECT_MANAGER, ProjectRole.PROCUREMENT_STAFF]
_CONFIDENCE_THRESHOLD = Decimal("0.8")

_UNIT_MAP: dict[str, tuple[str, Decimal]] = {
    "kg": ("kg", Decimal("1")),
    "kilogram": ("kg", Decimal("1")),
    "g": ("kg", Decimal("0.001")),
    "gram": ("kg", Decimal("0.001")),
    "ton": ("kg", Decimal("1000")),
    "kwintal": ("kg", Decimal("100")),
    "m": ("m", Decimal("1")),
    "meter": ("m", Decimal("1")),
    "cm": ("m", Decimal("0.01")),
    "mm": ("m", Decimal("0.001")),
    "m2": ("m2", Decimal("1")),
    "m²": ("m2", Decimal("1")),
    "m3": ("m3", Decimal("1")),
    "m³": ("m3", Decimal("1")),
    "l": ("l", Decimal("1")),
    "liter": ("l", Decimal("1")),
    "ml": ("l", Decimal("0.001")),
    "sak": ("sak", Decimal("1")),
    "zak": ("sak", Decimal("1")),
    "pail": ("pail", Decimal("1")),
    "pcs": ("pcs", Decimal("1")),
    "buah": ("pcs", Decimal("1")),
    "lembar": ("lembar", Decimal("1")),
    "batang": ("batang", Decimal("1")),
    "box": ("box", Decimal("1")),
    "dus": ("box", Decimal("1")),
}


def normalize_unit(unit: str | None) -> tuple[str | None, Decimal | None]:
    if not unit:
        return None, None
    return _UNIT_MAP.get(unit.strip().casefold(), (None, None))


def _load_quotation(db: DbSession, project_id: uuid.UUID, quotation_id: uuid.UUID) -> Quotation:
    quotation = db.scalar(
        select(Quotation)
        .options(selectinload(Quotation.items))
        .where(Quotation.id == quotation_id, Quotation.project_id == project_id)
    )
    if quotation is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Quotation not found in this project.",
        )
    return quotation


@router.get("/quotations", response_model=list[QuotationOut])
def list_quotations(
    project_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
    quotation_status: Annotated[QuotationStatus | None, Query(alias="status")] = None,
) -> list[QuotationOut]:
    """List quotations scoped to the project."""
    require_project_access(project_id, current_user, db)
    stmt = (
        select(Quotation)
        .options(selectinload(Quotation.items))
        .where(Quotation.project_id == project_id)
        .order_by(Quotation.updated_at.desc())
    )
    if quotation_status is not None:
        stmt = stmt.where(Quotation.status == quotation_status)
    return [QuotationOut.model_validate(q) for q in db.scalars(stmt).all()]


@router.post(
    "/quotations",
    response_model=QuotationOut,
    status_code=status.HTTP_201_CREATED,
)
def create_quotation(
    project_id: uuid.UUID,
    payload: QuotationCreateRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> QuotationOut:
    """Create a quotation with deterministic unit normalization and review gating (FR-08)."""
    require_project_access(project_id, current_user, db, allowed_roles=_WRITE_ROLES)
    if db.get(Supplier, payload.supplier_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Supplier not found.",
        )

    terms = dict(payload.terms)
    unknown_delivery_items: list[str] = []
    any_needs_review = False
    total_before_tax = Decimal("0")

    quotation = Quotation(
        project_id=project_id,
        supplier_id=payload.supplier_id,
        document_id=payload.document_id,
        status=QuotationStatus.RECEIVED,
        currency=payload.currency.upper(),
        valid_until=payload.valid_until,
        terms=terms,
        trust_label=payload.trust_label,
        source_ref=payload.source_ref,
        data_version=1,
    )
    db.add(quotation)
    db.flush()

    for raw_item in payload.items:
        canonical_unit, factor = normalize_unit(raw_item.unit)
        needs_confirmation = (
            canonical_unit is None or raw_item.confidence < _CONFIDENCE_THRESHOLD
        )
        if needs_confirmation:
            any_needs_review = True

        norm_qty = (raw_item.quantity * factor) if factor is not None else raw_item.quantity
        norm_price = (
            (raw_item.unit_price / factor) if factor is not None else raw_item.unit_price
        )
        delivery_cost = (
            raw_item.delivery_cost if raw_item.delivery_cost is not None else Decimal("0")
        )
        if raw_item.delivery_cost is None:
            unknown_delivery_items.append(raw_item.description)
        subtotal = raw_item.quantity * raw_item.unit_price
        total_landed = subtotal + delivery_cost + raw_item.additional_cost
        total_before_tax += total_landed

        db.add(
            QuotationItem(
                quotation_id=quotation.id,
                material_requirement_id=raw_item.material_requirement_id,
                supplier_product_id=raw_item.supplier_product_id,
                description=raw_item.description.strip(),
                quantity=norm_qty,
                unit=canonical_unit or raw_item.unit.strip(),
                unit_price=norm_price,
                delivery_cost=delivery_cost,
                total_landed_cost=total_landed,
                original_quantity=raw_item.quantity,
                original_unit=raw_item.unit.strip(),
                original_unit_price=raw_item.unit_price,
                original_currency=raw_item.currency.upper(),
                delivery_days=raw_item.delivery_days,
                warranty_months=raw_item.warranty_months,
                confidence=raw_item.confidence,
                trust_label=raw_item.trust_label,
                needs_confirmation=needs_confirmation,
            )
        )

    tax_amount = Decimal("0")
    if not payload.tax_included and payload.tax_rate_pct > 0:
        tax_amount = (total_before_tax * payload.tax_rate_pct / Decimal("100")).quantize(
            Decimal("0.01")
        )
    quotation.total_amount = total_before_tax + tax_amount

    tax_summary: dict[str, object] = {
        "tax_included": payload.tax_included,
        "tax_rate_pct": str(payload.tax_rate_pct),
        "tax_amount": str(tax_amount),
        "tax_note": payload.tax_note,
    }
    if not payload.tax_included and payload.tax_rate_pct == 0:
        tax_summary["warning"] = (
            f"Total belum termasuk pajak ({payload.tax_note})."
            if payload.tax_note
            else "Total belum termasuk pajak (PPN belum dihitung)."
        )
    updated_terms: dict[str, object] = {**terms, "tax_summary": tax_summary}
    if unknown_delivery_items:
        updated_terms["unknown_delivery_items"] = unknown_delivery_items
    quotation.terms = updated_terms
    today = datetime.now(UTC).date()
    if payload.valid_until is not None and payload.valid_until < today:
        quotation.status = QuotationStatus.EXPIRED
    elif any_needs_review:
        quotation.status = QuotationStatus.NEEDS_REVIEW
    else:
        quotation.status = QuotationStatus.RECEIVED

    db.commit()
    return QuotationOut.model_validate(_load_quotation(db, project_id, quotation.id))


@router.get("/quotations/{quotation_id}", response_model=QuotationOut)
def get_quotation(
    project_id: uuid.UUID,
    quotation_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> QuotationOut:
    require_project_access(project_id, current_user, db)
    return QuotationOut.model_validate(_load_quotation(db, project_id, quotation_id))


@router.post("/quotations/{quotation_id}/confirm", response_model=QuotationOut)
def confirm_quotation(
    project_id: uuid.UUID,
    quotation_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> QuotationOut:
    """Confirm quotation fields and mark VALID (or EXPIRED if past valid_until)."""
    require_project_access(project_id, current_user, db, allowed_roles=_WRITE_ROLES)
    quotation = _load_quotation(db, project_id, quotation_id)
    now = datetime.now(UTC)
    for item in quotation.items:
        item.needs_confirmation = False
    quotation.user_confirmed_at = now
    quotation.status = (
        QuotationStatus.EXPIRED
        if quotation.valid_until is not None and quotation.valid_until < now.date()
        else QuotationStatus.VALID
    )
    quotation.data_version += 1
    db.commit()
    return QuotationOut.model_validate(_load_quotation(db, project_id, quotation_id))


@router.post("/quotations/{quotation_id}/reject", response_model=QuotationOut)
def reject_quotation(
    project_id: uuid.UUID,
    quotation_id: uuid.UUID,
    payload: QuotationRejectRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> QuotationOut:
    require_project_access(project_id, current_user, db, allowed_roles=_WRITE_ROLES)
    quotation = _load_quotation(db, project_id, quotation_id)
    quotation.status = QuotationStatus.REJECTED
    quotation.terms = {**(quotation.terms or {}), "rejection_reason": payload.reason.strip()}
    db.commit()
    return QuotationOut.model_validate(_load_quotation(db, project_id, quotation_id))


@router.post("/comparisons/suppliers", response_model=SupplierComparisonOut)
def compare_suppliers(
    project_id: uuid.UUID,
    payload: SupplierComparisonRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> SupplierComparisonOut:
    """Compare supplier offers with hard constraints and BR-03 total landed cost (FR-11)."""
    require_project_access(project_id, current_user, db)
    today = payload.as_of_date or datetime.now(UTC).date()
    req_unit, req_factor = normalize_unit(payload.required_unit)
    norm_req_qty = (payload.required_quantity * req_factor) if req_factor is not None else None
    desc_key = payload.description_query.strip().casefold()
    area_key = payload.delivery_area.strip().casefold() if payload.delivery_area else None

    quotations = db.scalars(
        select(Quotation)
        .options(selectinload(Quotation.items))
        .where(Quotation.project_id == project_id)
    ).all()

    eligible: list[ComparisonOfferOut] = []
    ineligible: list[ComparisonOfferOut] = []
    has_non_comparable = False

    for q in quotations:
        supplier = db.get(Supplier, q.supplier_id)
        if supplier is None:
            continue
        unknown_del_list = set((q.terms or {}).get("unknown_delivery_items") or [])

        for item in q.items:
            if desc_key not in item.description.casefold():
                continue

            disq: list[str] = []
            unknown_costs: list[str] = []

            if payload.require_valid_status and q.status != QuotationStatus.VALID:
                disq.append(f"Status penawaran '{q.status.value}' belum VALID.")
            if q.valid_until is not None and q.valid_until < today:
                disq.append(f"Masa berlaku penawaran berakhir ({q.valid_until.isoformat()}).")
            if payload.require_document and q.document_id is None:
                disq.append("Dokumen penawaran wajib belum dilampirkan.")
            if area_key and not any(
                str(a).casefold() == area_key for a in (supplier.coverage_areas or [])
            ):
                disq.append(f"Pemasok tidak melayani wilayah '{payload.delivery_area}'.")

            item_unit, _ = normalize_unit(item.unit)
            comparable_unit = req_unit is not None and item_unit == req_unit
            if not comparable_unit:
                has_non_comparable = True
                disq.append(f"Satuan tidak setara ({item.unit} vs {payload.required_unit}).")
            elif norm_req_qty is not None and item.quantity < norm_req_qty:
                disq.append(
                    f"Jumlah penawaran ({item.quantity} {item.unit}) kurang dari "
                    f"kebutuhan ({norm_req_qty} {req_unit})."
                )

            if item.description in unknown_del_list:
                unknown_costs.append("delivery_cost")

            subtotal = item.quantity * item.unit_price
            additional_cost = max(
                Decimal("0"),
                item.total_landed_cost - subtotal - item.delivery_cost,
            )
            offer = ComparisonOfferOut(
                quotation_id=q.id,
                item_id=item.id,
                supplier_id=supplier.id,
                supplier_name=supplier.name,
                quotation_status=q.status,
                trust_label=item.trust_label,
                eligible=not disq,
                disqualification_reasons=disq,
                comparable_unit=comparable_unit,
                unit=item.unit,
                offered_quantity=item.quantity,
                unit_price=item.unit_price,
                subtotal=subtotal,
                delivery_cost=item.delivery_cost,
                additional_cost=additional_cost,
                total_landed_cost=item.total_landed_cost,
                unknown_cost_components=unknown_costs,
                delivery_days=item.delivery_days,
                warranty_months=item.warranty_months,
                valid_until=q.valid_until,
                is_lowest_known_cost=False,
            )
            if offer.eligible:
                eligible.append(offer)
            else:
                ineligible.append(offer)

    eligible.sort(key=lambda o: (bool(o.unknown_cost_components), o.total_landed_cost))
    if eligible:
        min_cost = min(o.total_landed_cost for o in eligible)
        eligible = [
            o.model_copy(update={"is_lowest_known_cost": o.total_landed_cost == min_cost})
            for o in eligible
        ]

    return SupplierComparisonOut(
        description_query=payload.description_query,
        required_quantity=payload.required_quantity,
        required_unit=payload.required_unit,
        normalized_required_quantity=norm_req_qty,
        normalized_required_unit=req_unit,
        eligible_offers=eligible,
        ineligible_offers=ineligible,
        has_non_comparable_units=has_non_comparable,
        lowest_price_is_auto_best=False,
        notes=[
            "Harga terendah tidak otomatis terbaik; pertimbangkan ongkir, bukti, dan garansi."
        ],
    )


@router.post("/rfq/send", response_model=RfqSendOut, status_code=status.HTTP_201_CREATED)
def send_rfq(
    project_id: uuid.UUID,
    payload: RfqSendRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> RfqSendOut:
    """Send an approved RFQ or return a downloadable draft if channel inactive (FR-24)."""
    require_project_access(project_id, current_user, db, allowed_roles=_WRITE_ROLES)
    draft = f"TO: {payload.recipient_email}\nSUBJECT: {payload.subject}\n\n{payload.body}"
    if not payload.approved:
        result = RfqSendOut(
            status="BLOCKED_NO_APPROVAL",
            downloadable_draft=draft,
            detail="Pengiriman RFQ memerlukan persetujuan manusia terlebih dahulu.",
        )
    elif not payload.channel_enabled:
        result = RfqSendOut(
            status="DRAFT_ONLY",
            downloadable_draft=draft,
            detail="Kanal tidak aktif; draf RFQ disediakan untuk diunduh.",
        )
    elif payload.simulate_missing_receipt:
        result = RfqSendOut(
            status="SENT_UNCONFIRMED",
            downloadable_draft=draft,
            detail="Permintaan terkirim tanpa ID bukti kirim dari penyedia.",
        )
    else:
        result = RfqSendOut(
            status="SENT_CONFIRMED",
            provider_message_id=f"msg-{uuid.uuid4().hex[:12]}",
            detail="RFQ terkirim dan ID bukti kirim tersimpan.",
        )

    db.add(
        AuditLog(
            project_id=project_id,
            actor_id=current_user.id,
            actor_type="USER",
            trigger="MANUAL_RFQ_SEND",
            entity_type="rfq",
            entity_id=str(payload.supplier_id),
            action="SEND_RFQ",
            outcome=result.status,
            details={
                "recipient": payload.recipient_email,
                "message_id": result.provider_message_id,
            },
        )
    )
    db.commit()
    return result
