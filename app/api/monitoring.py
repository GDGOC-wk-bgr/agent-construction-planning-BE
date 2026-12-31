from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from app.api.suppliers import RoleDep
from app.schemas.monitoring import (
    MonitoringEventInput,
    MonitoringEventRecord,
    MonitoringEventResult,
    MonitoringRunRecord,
    MonitoringRunTrigger,
    MonitoringScheduleRecord,
    MonitoringScheduleUpsert,
    RiskAlertDismissRequest,
    RiskAlertRecord,
    RiskAlertStatus,
    RiskSeverity,
)
from app.services.monitoring import (
    MonitoringNotFoundError,
    MonitoringPermissionError,
    MonitoringService,
)

router = APIRouter(prefix="/monitoring", tags=["Monitoring & Risk Alerts"])


def get_monitoring_service(request: Request) -> MonitoringService:
    return request.app.state.monitoring_service


ServiceDep = Annotated[MonitoringService, Depends(get_monitoring_service)]


def _raise_http(exc: Exception) -> None:
    if isinstance(exc, MonitoringNotFoundError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if isinstance(exc, MonitoringPermissionError):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    raise exc


@router.post("/schedules", response_model=MonitoringScheduleRecord)
async def upsert_schedule(
    payload: MonitoringScheduleUpsert,
    service: ServiceDep,
    role: RoleDep,
) -> MonitoringScheduleRecord:
    """Create or update a project's scheduled monitoring configuration."""
    try:
        return service.upsert_schedule(payload, role=role)
    except MonitoringPermissionError as exc:
        _raise_http(exc)


@router.get("/schedules", response_model=list[MonitoringScheduleRecord])
async def list_schedules(service: ServiceDep) -> list[MonitoringScheduleRecord]:
    return service.list_schedules()


@router.post("/schedules/{project_id}/run", response_model=MonitoringRunRecord)
async def run_schedule(
    project_id: str,
    payload: MonitoringRunTrigger,
    service: ServiceDep,
    role: RoleDep,
) -> MonitoringRunRecord:
    """Trigger scheduled monitoring for a project (skips non-ACTIVE by default)."""
    try:
        return service.run_scheduled_monitoring(project_id, payload, role=role)
    except (MonitoringNotFoundError, MonitoringPermissionError) as exc:
        _raise_http(exc)


@router.get("/runs", response_model=list[MonitoringRunRecord])
async def list_runs(
    service: ServiceDep,
    project_id: Annotated[str | None, Query()] = None,
) -> list[MonitoringRunRecord]:
    return service.list_runs(project_id=project_id)


@router.post("/events", response_model=MonitoringEventResult)
async def ingest_event(
    event: MonitoringEventInput,
    service: ServiceDep,
    role: RoleDep,
) -> MonitoringEventResult:
    """Ingest EV-01 through EV-08 with unique event ID deduplication."""
    try:
        return service.ingest_event(event, role=role)
    except MonitoringPermissionError as exc:
        _raise_http(exc)


@router.get("/events", response_model=list[MonitoringEventRecord])
async def list_events(
    service: ServiceDep,
    project_id: Annotated[str | None, Query()] = None,
) -> list[MonitoringEventRecord]:
    return service.list_events(project_id=project_id)


@router.get("/alerts", response_model=list[RiskAlertRecord])
async def list_alerts(
    service: ServiceDep,
    project_id: Annotated[str | None, Query()] = None,
    severity: Annotated[RiskSeverity | None, Query()] = None,
    alert_status: Annotated[RiskAlertStatus | None, Query(alias="status")] = None,
) -> list[RiskAlertRecord]:
    return service.list_alerts(project_id=project_id, severity=severity, status=alert_status)


@router.post("/alerts/{alert_id}/acknowledge", response_model=RiskAlertRecord)
async def acknowledge_alert(
    alert_id: str,
    service: ServiceDep,
    role: RoleDep,
) -> RiskAlertRecord:
    try:
        return service.acknowledge_alert(alert_id, role=role)
    except (MonitoringNotFoundError, MonitoringPermissionError) as exc:
        _raise_http(exc)


@router.post("/alerts/{alert_id}/dismiss", response_model=RiskAlertRecord)
async def dismiss_alert(
    alert_id: str,
    payload: RiskAlertDismissRequest,
    service: ServiceDep,
    role: RoleDep,
) -> RiskAlertRecord:
    """Dismiss a risk alert (reason is mandatory per PRD §2.8)."""
    try:
        return service.dismiss_alert(alert_id, reason=payload.reason, role=role)
    except (MonitoringNotFoundError, MonitoringPermissionError) as exc:
        _raise_http(exc)
