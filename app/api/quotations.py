from datetime import date
from typing import Annotated

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)

from app.api.suppliers import RoleDep
from app.schemas.quotation import (
    QuotationConfirmRequest,
    QuotationCreate,
    QuotationListResponse,
    QuotationRecord,
    QuotationRejectRequest,
    QuotationStatus,
)
from app.services.quotation import (
    QuotationNotFoundError,
    QuotationPermissionError,
    QuotationService,
    QuotationValidationError,
)

router = APIRouter(prefix="/quotations", tags=["Quotations"])


def get_quotation_service(request: Request) -> QuotationService:
    return request.app.state.quotation_service


ServiceDep = Annotated[QuotationService, Depends(get_quotation_service)]


def _raise_http(exc: Exception) -> None:
    if isinstance(exc, QuotationNotFoundError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if isinstance(exc, QuotationPermissionError):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    if isinstance(exc, QuotationValidationError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    raise exc


@router.get("", response_model=QuotationListResponse)
async def list_quotations(
    service: ServiceDep,
    supplier_id: Annotated[str | None, Query(max_length=100)] = None,
    quotation_status: Annotated[QuotationStatus | None, Query(alias="status")] = None,
    category: Annotated[str | None, Query(max_length=120)] = None,
    needs_review: Annotated[bool | None, Query()] = None,
) -> QuotationListResponse:
    """List quotations filtered by supplier, lifecycle status, category, or review flag."""
    return service.list_quotations(
        supplier_id=supplier_id,
        status=quotation_status,
        category=category,
        needs_review=needs_review,
    )


@router.get("/{quotation_id}", response_model=QuotationRecord)
async def get_quotation(quotation_id: str, service: ServiceDep) -> QuotationRecord:
    """Retrieve a quotation with original raw values, normalized values, and review flags."""
    try:
        return service.get_quotation(quotation_id)
    except QuotationNotFoundError as exc:
        _raise_http(exc)


@router.get("/{quotation_id}/document")
async def download_quotation_document(quotation_id: str, service: ServiceDep) -> Response:
    """Download the untouched original uploaded quotation document."""
    try:
        document, raw = service.get_quotation_document(quotation_id)
    except QuotationNotFoundError as exc:
        _raise_http(exc)
    return Response(
        content=raw,
        media_type=document.content_type,
        headers={
            "Content-Disposition": f'attachment; filename="{document.filename}"',
            "X-Document-SHA256": document.sha256,
        },
    )


@router.post("", response_model=QuotationRecord, status_code=status.HTTP_201_CREATED)
async def create_quotation(
    payload: QuotationCreate,
    service: ServiceDep,
    role: RoleDep,
) -> QuotationRecord:
    """Create a manual quotation entry with deterministic unit & price normalization."""
    try:
        return service.create_quotation(payload, role=role)
    except (QuotationPermissionError, QuotationValidationError) as exc:
        _raise_http(exc)


@router.post("/upload", response_model=QuotationRecord, status_code=status.HTTP_201_CREATED)
async def upload_quotation(
    service: ServiceDep,
    role: RoleDep,
    supplier_id: Annotated[str, Form()],
    file: Annotated[UploadFile, File()],
    reference_number: Annotated[str | None, Form()] = None,
    valid_until: Annotated[date | None, Form()] = None,
    delivery_days: Annotated[int | None, Form(ge=0)] = None,
    warranty_terms: Annotated[str | None, Form()] = None,
    payment_terms: Annotated[str | None, Form()] = None,
) -> QuotationRecord:
    """Upload a quotation file, preserve original bytes, extract & normalize line items."""
    file_bytes = await file.read()
    try:
        return service.upload_quotation(
            supplier_id=supplier_id,
            filename=file.filename or "quotation.bin",
            content_type=file.content_type or "application/octet-stream",
            file_bytes=file_bytes,
            reference_number=reference_number,
            valid_until=valid_until,
            delivery_days=delivery_days,
            warranty_terms=warranty_terms,
            payment_terms=payment_terms,
            role=role,
        )
    except (QuotationPermissionError, QuotationValidationError) as exc:
        _raise_http(exc)


@router.post("/{quotation_id}/confirm", response_model=QuotationRecord)
async def confirm_quotation(
    quotation_id: str,
    payload: QuotationConfirmRequest,
    service: ServiceDep,
    role: RoleDep,
) -> QuotationRecord:
    """Confirm extracted/entered quotation fields (with optional corrections) and mark valid."""
    try:
        return service.confirm_quotation(quotation_id, payload, role=role)
    except (QuotationNotFoundError, QuotationPermissionError, QuotationValidationError) as exc:
        _raise_http(exc)


@router.post("/{quotation_id}/reject", response_model=QuotationRecord)
async def reject_quotation(
    quotation_id: str,
    payload: QuotationRejectRequest,
    service: ServiceDep,
    role: RoleDep,
) -> QuotationRecord:
    """Reject a quotation with a recorded reason."""
    try:
        return service.reject_quotation(quotation_id, reason=payload.reason, role=role)
    except (QuotationNotFoundError, QuotationPermissionError) as exc:
        _raise_http(exc)
