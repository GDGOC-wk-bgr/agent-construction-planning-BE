from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from app.api.suppliers import RoleDep
from app.schemas.agent import (
    ActionVerificationRecord,
    ActionVerifyRequest,
    AgentRunRecord,
    InvestigationRequest,
    ToolExecutionRecord,
    ToolExecutionRequest,
)
from app.services.agent import AgentNotFoundError, AgentPermissionError, AgentService

router = APIRouter(prefix="/agent", tags=["Agent Orchestrator"])


def get_agent_service(request: Request) -> AgentService:
    return request.app.state.agent_service


ServiceDep = Annotated[AgentService, Depends(get_agent_service)]


def _raise_http(exc: Exception) -> None:
    if isinstance(exc, AgentNotFoundError):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    if isinstance(exc, AgentPermissionError):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    raise exc


@router.post("/investigate", response_model=AgentRunRecord, status_code=status.HTTP_201_CREATED)
async def investigate_and_plan(
    payload: InvestigationRequest,
    service: ServiceDep,
    role: RoleDep,
) -> AgentRunRecord:
    """Compute server-side cost impact and return a bounded action plan (FR-16)."""
    try:
        return service.investigate_and_plan(payload, role=role)
    except AgentPermissionError as exc:
        _raise_http(exc)


@router.get("/runs", response_model=list[AgentRunRecord])
async def list_agent_runs(
    service: ServiceDep,
    project_id: Annotated[str | None, Query()] = None,
) -> list[AgentRunRecord]:
    return service.list_runs(project_id=project_id)


@router.post(
    "/tools/execute",
    response_model=ToolExecutionRecord,
    status_code=status.HTTP_201_CREATED,
)
async def execute_tool(
    payload: ToolExecutionRequest,
    service: ServiceDep,
    role: RoleDep,
) -> ToolExecutionRecord:
    """Execute an allowlisted agent tool with idempotency key protection (FR-17)."""
    try:
        return service.execute_tool(payload, role=role)
    except AgentPermissionError as exc:
        _raise_http(exc)


@router.get("/actions", response_model=list[ToolExecutionRecord])
async def list_agent_actions(
    service: ServiceDep,
    project_id: Annotated[str | None, Query()] = None,
) -> list[ToolExecutionRecord]:
    return service.list_actions(project_id=project_id)


@router.post("/actions/{action_id}/verify", response_model=ActionVerificationRecord)
async def verify_action(
    action_id: str,
    payload: ActionVerifyRequest,
    service: ServiceDep,
    role: RoleDep,
) -> ActionVerificationRecord:
    """Verify action outcome against observable evidence before closing risk (FR-19)."""
    try:
        return service.verify_action(action_id, payload, role=role)
    except (AgentNotFoundError, AgentPermissionError) as exc:
        _raise_http(exc)
