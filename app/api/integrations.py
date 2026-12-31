from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from app.api.suppliers import RoleDep
from app.schemas.integrations import (
    ExternalSearchRequest,
    ExternalSearchResponse,
    RfqSendRecord,
    RfqSendRequest,
)
from app.services.integrations import IntegrationPermissionError, IntegrationService

router = APIRouter(prefix="/integrations", tags=["Integrations (P1)"])


def get_integration_service(request: Request) -> IntegrationService:
    return request.app.state.integration_service


ServiceDep = Annotated[IntegrationService, Depends(get_integration_service)]


@router.post("/suppliers/search", response_model=ExternalSearchResponse)
async def external_supplier_search(
    payload: ExternalSearchRequest,
    service: ServiceDep,
) -> ExternalSearchResponse:
    """Query an authorized external supplier provider with internal fallback (FR-23)."""
    return service.search_suppliers_with_external(payload)


@router.post("/rfq/send", response_model=RfqSendRecord, status_code=status.HTTP_201_CREATED)
async def send_rfq(
    payload: RfqSendRequest,
    service: ServiceDep,
    role: RoleDep,
) -> RfqSendRecord:
    """Send an approved RFQ through a configured channel or return a draft (FR-24)."""
    try:
        return service.send_rfq(payload, role=role)
    except IntegrationPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@router.get("/rfq/logs", response_model=list[RfqSendRecord])
async def list_rfq_logs(
    service: ServiceDep,
    project_id: Annotated[str | None, Query()] = None,
) -> list[RfqSendRecord]:
    return service.list_rfq_logs(project_id=project_id)
