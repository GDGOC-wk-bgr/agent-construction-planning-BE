from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from app.api.suppliers import RoleDep
from app.schemas.notification import (
    NotificationDeliveryStatus,
    NotificationDispatchRequest,
    NotificationRecord,
)
from app.services.notification import (
    NotificationNotFoundError,
    NotificationPermissionError,
    NotificationService,
)

router = APIRouter(prefix="/notifications", tags=["Notifications"])


def get_notification_service(request: Request) -> NotificationService:
    return request.app.state.notification_service


ServiceDep = Annotated[NotificationService, Depends(get_notification_service)]


def _raise_http(exc: Exception) -> None:
    if isinstance(exc, NotificationNotFoundError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if isinstance(exc, NotificationPermissionError):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    raise exc


@router.post("/dispatch", response_model=list[NotificationRecord], status_code=status.HTTP_201_CREATED)
async def dispatch_notifications(
    payload: NotificationDispatchRequest,
    service: ServiceDep,
    role: RoleDep,
) -> list[NotificationRecord]:
    """Send in-app notifications only to authorized project recipients (FR-21)."""
    try:
        return service.dispatch(payload, role=role)
    except NotificationPermissionError as exc:
        _raise_http(exc)


@router.get("", response_model=list[NotificationRecord])
async def list_notifications(
    service: ServiceDep,
    project_id: Annotated[str | None, Query()] = None,
    recipient_user_id: Annotated[str | None, Query()] = None,
    delivery_status: Annotated[NotificationDeliveryStatus | None, Query(alias="status")] = None,
) -> list[NotificationRecord]:
    return service.list_notifications(
        project_id=project_id,
        recipient_user_id=recipient_user_id,
        status=delivery_status,
    )


@router.post("/{notification_id}/retry", response_model=NotificationRecord)
async def retry_notification(
    notification_id: str,
    service: ServiceDep,
    role: RoleDep,
) -> NotificationRecord:
    """Retry a previously failed notification delivery."""
    try:
        return service.retry_notification(notification_id, role=role)
    except (NotificationNotFoundError, NotificationPermissionError) as exc:
        _raise_http(exc)
