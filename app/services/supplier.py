from datetime import UTC, datetime
from uuid import uuid4

from app.repositories.supplier import SupplierRepository
from app.schemas.common import TrustState, UserRole, can_manage_suppliers
from app.schemas.supplier import (
    SupplierCreate,
    SupplierListResponse,
    SupplierProductCreate,
    SupplierProductOffer,
    SupplierRecord,
    SupplierUpdate,
)


class SupplierNotFoundError(LookupError):
    """Raised when a supplier ID does not exist."""


class SupplierPermissionError(PermissionError):
    """Raised when a read-only role attempts to mutate supplier data."""


def _clean_optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _utcnow() -> datetime:
    return datetime.now(UTC)


class SupplierService:
    """Deterministic business logic for FR-07 supplier directory."""

    def __init__(self, repository: SupplierRepository) -> None:
        self._repository = repository

    def _require_write_access(self, role: UserRole) -> None:
        if not can_manage_suppliers(role):
            raise SupplierPermissionError("Viewer role has read-only access to suppliers.")

    def _get_or_raise(self, supplier_id: str) -> SupplierRecord:
        record = self._repository.get(supplier_id)
        if record is None:
            raise SupplierNotFoundError(f"Supplier '{supplier_id}' not found.")
        return record

    def list_suppliers(
        self,
        *,
        search: str | None = None,
        area: str | None = None,
        category: str | None = None,
        trust_status: TrustState | None = None,
        shortlisted: bool | None = None,
        include_archived: bool = False,
    ) -> SupplierListResponse:
        all_records = self._repository.list_all()

        available_areas = sorted({a for record in all_records for a in record.service_areas})
        available_categories = sorted({c for record in all_records for c in record.categories})

        query = search.strip().casefold() if search else None
        area_key = area.strip().casefold() if area else None
        category_key = category.strip().casefold() if category else None

        filtered: list[SupplierRecord] = []
        for record in all_records:
            if not include_archived and record.archived:
                continue
            if trust_status is not None and record.trust_status != trust_status:
                continue
            if shortlisted is not None and record.shortlisted != shortlisted:
                continue
            if area_key and not any(a.casefold() == area_key for a in record.service_areas):
                continue
            if category_key and not any(c.casefold() == category_key for c in record.categories):
                continue
            if query:
                haystack = " ".join(
                    [
                        record.name,
                        record.tagline,
                        *record.service_areas,
                        *record.categories,
                    ]
                ).casefold()
                if query not in haystack:
                    continue
            filtered.append(record)

        filtered.sort(key=lambda r: r.updated_at, reverse=True)
        return SupplierListResponse(
            items=filtered,
            total=len(filtered),
            available_areas=available_areas,
            available_categories=available_categories,
        )

    def get_supplier(self, supplier_id: str) -> SupplierRecord:
        return self._get_or_raise(supplier_id)

    def create_supplier(self, payload: SupplierCreate, *, role: UserRole) -> SupplierRecord:
        self._require_write_access(role)
        now = _utcnow()
        delivery_coverage = _clean_optional_text(payload.delivery_coverage)
        record = SupplierRecord(
            id=f"sup-{uuid4().hex[:10]}",
            name=payload.name,
            tagline=_clean_optional_text(payload.tagline) or "",
            service_areas=payload.service_areas,
            categories=payload.categories,
            trust_status=TrustState.USER_PROVIDED,
            shortlisted=False,
            archived=False,
            source_label=_clean_optional_text(payload.source_label)
            or "Diinput oleh pengguna aktif",
            updated_at=now,
            contributor_name=_clean_optional_text(payload.contributor_name),
            verified_at=None,
            is_stale=False,
            contact_person=_clean_optional_text(payload.contact_person),
            phone=_clean_optional_text(payload.phone),
            email=_clean_optional_text(payload.email),
            address=_clean_optional_text(payload.address),
            delivery_coverage=delivery_coverage,
            delivery_trust=TrustState.USER_PROVIDED if delivery_coverage else TrustState.UNKNOWN,
            supporting_docs=payload.supporting_docs,
            performance_summary=_clean_optional_text(payload.performance_summary),
            products=[],
        )
        return self._repository.save(record)

    def update_supplier(
        self,
        supplier_id: str,
        payload: SupplierUpdate,
        *,
        role: UserRole,
    ) -> SupplierRecord:
        self._require_write_access(role)
        current = self._get_or_raise(supplier_id)
        updates = payload.model_dump(exclude_unset=True)

        if "tagline" in updates:
            updates["tagline"] = _clean_optional_text(updates["tagline"]) or ""
        for field in (
            "contact_person",
            "phone",
            "email",
            "address",
            "delivery_coverage",
            "performance_summary",
        ):
            if field in updates:
                updates[field] = _clean_optional_text(updates[field])

        if "delivery_coverage" in updates:
            updates["delivery_trust"] = (
                TrustState.USER_PROVIDED if updates["delivery_coverage"] else TrustState.UNKNOWN
            )

        updated = current.model_copy(update={**updates, "updated_at": _utcnow()})
        return self._repository.save(updated)

    def set_shortlisted(
        self,
        supplier_id: str,
        *,
        shortlisted: bool,
        role: UserRole,
    ) -> SupplierRecord:
        self._require_write_access(role)
        current = self._get_or_raise(supplier_id)
        updated = current.model_copy(
            update={"shortlisted": shortlisted, "updated_at": _utcnow()}
        )
        return self._repository.save(updated)

    def verify_supplier(
        self,
        supplier_id: str,
        *,
        source_label: str,
        role: UserRole,
    ) -> SupplierRecord:
        self._require_write_access(role)
        current = self._get_or_raise(supplier_id)
        now = _utcnow()
        updated = current.model_copy(
            update={
                "trust_status": TrustState.VERIFIED,
                "is_stale": False,
                "source_label": source_label.strip(),
                "verified_at": now,
                "updated_at": now,
            }
        )
        return self._repository.save(updated)

    def archive_supplier(
        self,
        supplier_id: str,
        *,
        reason: str | None,
        role: UserRole,
    ) -> SupplierRecord:
        self._require_write_access(role)
        current = self._get_or_raise(supplier_id)
        updated = current.model_copy(
            update={
                "archived": True,
                "archive_reason": _clean_optional_text(reason),
                "updated_at": _utcnow(),
            }
        )
        return self._repository.save(updated)

    def delete_supplier(self, supplier_id: str, *, role: UserRole) -> None:
        self._require_write_access(role)
        deleted = self._repository.delete(supplier_id)
        if not deleted:
            raise SupplierNotFoundError(f"Supplier '{supplier_id}' not found.")

    def add_product_offer(
        self,
        supplier_id: str,
        payload: SupplierProductCreate,
        *,
        role: UserRole,
    ) -> SupplierRecord:
        self._require_write_access(role)
        current = self._get_or_raise(supplier_id)
        now = _utcnow()
        offer = SupplierProductOffer(
            id=f"prod-{uuid4().hex[:10]}",
            name=payload.name,
            unit_price=payload.unit_price,
            unit=payload.unit,
            evidence=payload.evidence or "Input pengguna",
            evidence_trust=payload.evidence_trust,
            source_updated_at=now,
        )
        updated = current.model_copy(
            update={"products": [*current.products, offer], "updated_at": now}
        )
        return self._repository.save(updated)
