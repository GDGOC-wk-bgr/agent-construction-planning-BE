from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status

from app.schemas.common import TrustState, UserRole
from app.schemas.supplier import (
    SupplierArchiveRequest,
    SupplierCreate,
    SupplierListResponse,
    SupplierProductCreate,
    SupplierRecord,
    SupplierShortlistRequest,
    SupplierUpdate,
    SupplierVerifyRequest,
)
from app.services.supplier import (
    SupplierNotFoundError,
    SupplierPermissionError,
    SupplierService,
)

router = APIRouter(prefix="/suppliers", tags=["Suppliers"])


def get_supplier_service(request: Request) -> SupplierService:
    return request.app.state.supplier_service


def get_current_role(
    x_user_role: Annotated[UserRole | None, Header(alias="X-User-Role")] = None,
) -> UserRole:
    # Temporary role header until FR-01 authentication & session context are integrated.
    return x_user_role or UserRole.PROCUREMENT_STAFF


ServiceDep = Annotated[SupplierService, Depends(get_supplier_service)]
RoleDep = Annotated[UserRole, Depends(get_current_role)]


def _raise_http(exc: Exception) -> None:
    if isinstance(exc, SupplierNotFoundError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if isinstance(exc, SupplierPermissionError):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    raise exc


@router.get("", response_model=SupplierListResponse)
async def list_suppliers(
    service: ServiceDep,
    search: Annotated[str | None, Query(max_length=200)] = None,
    area: Annotated[str | None, Query(max_length=120)] = None,
    category: Annotated[str | None, Query(max_length=120)] = None,
    trust_status: Annotated[TrustState | None, Query()] = None,
    shortlisted: Annotated[bool | None, Query()] = None,
    include_archived: Annotated[bool, Query()] = False,
) -> SupplierListResponse:
    """List and filter suppliers by area, category, trust status, shortlist, or keyword."""
    return service.list_suppliers(
        search=search,
        area=area,
        category=category,
        trust_status=trust_status,
        shortlisted=shortlisted,
        include_archived=include_archived,
    )


@router.get("/{supplier_id}", response_model=SupplierRecord)
async def get_supplier(supplier_id: str, service: ServiceDep) -> SupplierRecord:
    """Retrieve full supplier profile, trust metadata, and product offers."""
    try:
        return service.get_supplier(supplier_id)
    except SupplierNotFoundError as exc:
        _raise_http(exc)


@router.post("", response_model=SupplierRecord, status_code=status.HTTP_201_CREATED)
async def create_supplier(
    payload: SupplierCreate,
    service: ServiceDep,
    role: RoleDep,
) -> SupplierRecord:
    """Create a new supplier record labeled as user_provided."""
    try:
        return service.create_supplier(payload, role=role)
    except SupplierPermissionError as exc:
        _raise_http(exc)


@router.patch("/{supplier_id}", response_model=SupplierRecord)
async def update_supplier(
    supplier_id: str,
    payload: SupplierUpdate,
    service: ServiceDep,
    role: RoleDep,
) -> SupplierRecord:
    """Update supplier identity, service areas, categories, or contact details."""
    try:
        return service.update_supplier(supplier_id, payload, role=role)
    except (SupplierNotFoundError, SupplierPermissionError) as exc:
        _raise_http(exc)


@router.post("/{supplier_id}/shortlist", response_model=SupplierRecord)
async def set_supplier_shortlist(
    supplier_id: str,
    payload: SupplierShortlistRequest,
    service: ServiceDep,
    role: RoleDep,
) -> SupplierRecord:
    """Add or remove a supplier from the project shortlist."""
    try:
        return service.set_shortlisted(supplier_id, shortlisted=payload.shortlisted, role=role)
    except (SupplierNotFoundError, SupplierPermissionError) as exc:
        _raise_http(exc)


@router.post("/{supplier_id}/verify", response_model=SupplierRecord)
async def verify_supplier(
    supplier_id: str,
    payload: SupplierVerifyRequest,
    service: ServiceDep,
    role: RoleDep,
) -> SupplierRecord:
    """Mark a supplier as verified with source label and timestamp."""
    try:
        return service.verify_supplier(supplier_id, source_label=payload.source_label, role=role)
    except (SupplierNotFoundError, SupplierPermissionError) as exc:
        _raise_http(exc)


@router.post("/{supplier_id}/archive", response_model=SupplierRecord)
async def archive_supplier(
    supplier_id: str,
    payload: SupplierArchiveRequest,
    service: ServiceDep,
    role: RoleDep,
) -> SupplierRecord:
    """Archive a supplier (soft delete) with an optional reason."""
    try:
        return service.archive_supplier(supplier_id, reason=payload.reason, role=role)
    except (SupplierNotFoundError, SupplierPermissionError) as exc:
        _raise_http(exc)


@router.delete("/{supplier_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_supplier(
    supplier_id: str,
    service: ServiceDep,
    role: RoleDep,
) -> Response:
    """Delete a supplier record from the directory."""
    try:
        service.delete_supplier(supplier_id, role=role)
    except (SupplierNotFoundError, SupplierPermissionError) as exc:
        _raise_http(exc)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{supplier_id}/products",
    response_model=SupplierRecord,
    status_code=status.HTTP_201_CREATED,
)
async def add_supplier_product(
    supplier_id: str,
    payload: SupplierProductCreate,
    service: ServiceDep,
    role: RoleDep,
) -> SupplierRecord:
    """Attach a product offer with trust label and timestamp to a supplier."""
    try:
        return service.add_product_offer(supplier_id, payload, role=role)
    except (SupplierNotFoundError, SupplierPermissionError) as exc:
        _raise_http(exc)
