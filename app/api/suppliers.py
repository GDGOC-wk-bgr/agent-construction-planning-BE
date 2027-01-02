import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.deps import CurrentUser, DbSession
from app.models.enums import TrustLabel
from app.models.material import Material
from app.models.supplier import Supplier, SupplierProduct
from app.schemas.procurement_ext import (
    ExternalSupplierSearchOut,
    ExternalSupplierSearchRequest,
    SupplierCreateRequest,
    SupplierOut,
    SupplierProductCreateRequest,
    SupplierProductOut,
    SupplierUpdateRequest,
    SupplierVerifyRequest,
)

router = APIRouter(tags=["Suppliers & Discovery (FR-07, FR-23)"])

_AUTHORIZED_PROVIDERS: dict[str, dict[str, str]] = {
    "katalog-bina-konstruksi": {
        "name": "Katalog Bina Konstruksi (Simulasi Berizin)",
        "url": "https://directory.tendermate.example/bina-konstruksi",
    }
}


def _load_supplier(db: DbSession, supplier_id: uuid.UUID) -> Supplier:
    supplier = db.scalar(
        select(Supplier)
        .options(selectinload(Supplier.products))
        .where(Supplier.id == supplier_id)
    )
    if supplier is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Supplier not found.",
        )
    return supplier


@router.get("/suppliers", response_model=list[SupplierOut])
def list_suppliers(
    current_user: CurrentUser,
    db: DbSession,
    q: Annotated[str | None, Query()] = None,
    area: Annotated[str | None, Query()] = None,
    category: Annotated[str | None, Query()] = None,
    verification_status: Annotated[str | None, Query()] = None,
    trust_label: Annotated[TrustLabel | None, Query()] = None,
) -> list[SupplierOut]:
    """List suppliers filtered by keyword, service area, category, verification, and trust."""
    _ = current_user
    stmt = (
        select(Supplier)
        .options(selectinload(Supplier.products))
        .order_by(Supplier.updated_at.desc())
    )
    if verification_status:
        stmt = stmt.where(Supplier.verification_status == verification_status.strip().upper())
    if trust_label is not None:
        stmt = stmt.where(Supplier.trust_label == trust_label)

    rows = db.scalars(stmt).all()
    if q:
        q_key = q.strip().casefold()
        rows = [
            s
            for s in rows
            if q_key in s.name.casefold()
            or any(q_key in str(c).casefold() for c in (s.categories or []))
        ]
    if area:
        area_key = area.strip().casefold()
        rows = [
            s
            for s in rows
            if any(str(a).casefold() == area_key for a in (s.coverage_areas or []))
        ]
    if category:
        cat_key = category.strip().casefold()
        rows = [
            s for s in rows if any(cat_key in str(c).casefold() for c in (s.categories or []))
        ]
    return [SupplierOut.model_validate(s) for s in rows]


@router.post("/suppliers", response_model=SupplierOut, status_code=status.HTTP_201_CREATED)
def create_supplier(
    payload: SupplierCreateRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> SupplierOut:
    """Create a supplier record in PostgreSQL with explicit trust label."""
    _ = current_user
    supplier = Supplier(
        name=payload.name.strip(),
        contact_name=payload.contact_name.strip() if payload.contact_name else None,
        contact_email=payload.contact_email.strip() if payload.contact_email else None,
        contact_phone=payload.contact_phone.strip() if payload.contact_phone else None,
        coverage_areas=[a.strip() for a in payload.coverage_areas if a.strip()],
        categories=[c.strip() for c in payload.categories if c.strip()],
        verification_status="UNVERIFIED",
        trust_label=payload.trust_label,
    )
    db.add(supplier)
    db.commit()
    return SupplierOut.model_validate(_load_supplier(db, supplier.id))


@router.get("/suppliers/{supplier_id}", response_model=SupplierOut)
def get_supplier(
    supplier_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> SupplierOut:
    """Get supplier profile with linked product offers."""
    _ = current_user
    return SupplierOut.model_validate(_load_supplier(db, supplier_id))


@router.patch("/suppliers/{supplier_id}", response_model=SupplierOut)
def update_supplier(
    supplier_id: uuid.UUID,
    payload: SupplierUpdateRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> SupplierOut:
    """Update supplier identity, contact info, or coverage areas."""
    _ = current_user
    supplier = _load_supplier(db, supplier_id)
    updates = payload.model_dump(exclude_unset=True)
    if "coverage_areas" in updates and updates["coverage_areas"] is not None:
        updates["coverage_areas"] = [a.strip() for a in updates["coverage_areas"] if a.strip()]
    if "categories" in updates and updates["categories"] is not None:
        updates["categories"] = [c.strip() for c in updates["categories"] if c.strip()]
    for key, value in updates.items():
        setattr(supplier, key, value)
    db.commit()
    return SupplierOut.model_validate(_load_supplier(db, supplier_id))


@router.post("/suppliers/{supplier_id}/verify", response_model=SupplierOut)
def verify_supplier(
    supplier_id: uuid.UUID,
    payload: SupplierVerifyRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> SupplierOut:
    """Update supplier verification status and trust label."""
    _ = current_user
    supplier = _load_supplier(db, supplier_id)
    supplier.verification_status = payload.verification_status.strip().upper()
    supplier.trust_label = payload.trust_label
    db.commit()
    return SupplierOut.model_validate(_load_supplier(db, supplier_id))


@router.post(
    "/suppliers/{supplier_id}/products",
    response_model=SupplierProductOut,
    status_code=status.HTTP_201_CREATED,
)
def add_supplier_product(
    supplier_id: uuid.UUID,
    payload: SupplierProductCreateRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> SupplierProductOut:
    """Attach a product offer from a supplier to a catalog material."""
    _ = current_user
    _load_supplier(db, supplier_id)
    if db.get(Material, payload.material_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Catalog material not found.",
        )
    product = SupplierProduct(
        supplier_id=supplier_id,
        material_id=payload.material_id,
        sku=payload.sku,
        unit_price=payload.unit_price,
        currency=payload.currency.upper(),
        original_price=payload.unit_price,
        original_currency=payload.currency.upper(),
        unit=payload.unit.strip(),
        lead_time_days=payload.lead_time_days,
        warranty_terms=payload.warranty_terms,
        trust_label=payload.trust_label,
        source_ref=payload.source_ref,
        retrieved_at=datetime.now(UTC),
    )
    db.add(product)
    db.commit()
    db.refresh(product)
    return SupplierProductOut.model_validate(product)


@router.post("/integrations/suppliers/search", response_model=ExternalSupplierSearchOut)
def external_supplier_search(
    payload: ExternalSupplierSearchRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> ExternalSupplierSearchOut:
    """Search authorized external providers with automatic fallback to PostgreSQL (FR-23)."""
    _ = current_user
    now = datetime.now(UTC)
    stmt = select(Supplier).where(Supplier.name.ilike(f"%{payload.query.strip()}%"))
    rows = db.scalars(stmt).all()
    if payload.area:
        area_key = payload.area.strip().casefold()
        rows = [
            s
            for s in rows
            if any(str(a).casefold() == area_key for a in (s.coverage_areas or []))
        ]

    internal_results = [
        {
            "id": str(s.id),
            "name": s.name,
            "coverage_areas": s.coverage_areas,
            "source_type": "internal",
            "trust_label": s.trust_label.value,
            "retrieved_at": now.isoformat(),
        }
        for s in rows
    ]

    if not payload.provider_id:
        return ExternalSupplierSearchOut(
            query=payload.query,
            external_available=False,
            fallback_used=True,
            warning="Konektor eksternal tidak dipilih; menampilkan hasil internal.",
            results=internal_results,
            retrieved_at=now,
        )

    provider = _AUTHORIZED_PROVIDERS.get(payload.provider_id)
    if provider is None:
        return ExternalSupplierSearchOut(
            query=payload.query,
            external_available=False,
            fallback_used=True,
            warning=f"Penyedia '{payload.provider_id}' tidak berizin; fallback ke internal.",
            results=internal_results,
            retrieved_at=now,
        )

    if payload.simulate_provider_down:
        return ExternalSupplierSearchOut(
            query=payload.query,
            external_available=False,
            fallback_used=True,
            warning=f"Penyedia '{provider['name']}' sedang mati; fallback ke internal.",
            results=internal_results,
            retrieved_at=now,
        )

    return ExternalSupplierSearchOut(
        query=payload.query,
        external_available=True,
        fallback_used=False,
        warning=None,
        results=[
            *internal_results,
            {
                "name": f"[Eksternal] Mitra {payload.query}",
                "area": payload.area,
                "source_type": "external",
                "source_name": provider["name"],
                "reference_url": f"{provider['url']}?q={payload.query}",
                "trust_label": TrustLabel.SUPPLIER_CLAIM.value,
                "retrieved_at": now.isoformat(),
            },
        ],
        retrieved_at=now,
    )
