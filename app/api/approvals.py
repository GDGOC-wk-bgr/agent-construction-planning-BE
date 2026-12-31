import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select

from app.core.deps import CurrentUser, DbSession, require_project_access
from app.models.agent import AgentAction, AgentRun, Approval, AuditLog
from app.models.enums import (
    ActionClass,
    ActionStatus,
    AgentRunStatus,
    ApprovalStatus,
    ProjectRole,
)
from app.schemas.approvals import ApprovalCreateRequest, ApprovalDecisionRequest, ApprovalOut

router = APIRouter(prefix="/projects/{project_id}/approvals", tags=["Approvals (FR-18)"])

_WRITE_ROLES = [ProjectRole.OWNER, ProjectRole.PROJECT_MANAGER, ProjectRole.PROCUREMENT_STAFF]


def _hash_payload(payload: dict) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _to_approval_out(approval: Approval, action: AgentAction) -> ApprovalOut:
    return ApprovalOut(
        id=approval.id,
        project_id=approval.project_id,
        agent_action_id=approval.agent_action_id,
        action_type=action.action_type,
        action_class=action.action_class,
        action_status=action.status,
        required_role=approval.required_role,
        status=approval.status,
        action_payload_hash=approval.action_payload_hash,
        data_version=approval.data_version,
        cost_impact=approval.cost_impact,
        reason=approval.reason,
        payload=action.payload,
        expires_at=approval.expires_at,
        decided_by=approval.decided_by,
        decision_note=approval.decision_note,
        decided_at=approval.decided_at,
        created_at=approval.created_at,
    )


@router.post(
    "/requests",
    response_model=ApprovalOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a human-in-the-loop approval request bound to an action and data version",
)
def create_approval_request(
    project_id: uuid.UUID,
    payload: ApprovalCreateRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> ApprovalOut:
    """Create a pending approval bound to a specific action payload hash and data version."""
    require_project_access(project_id, current_user, db, allowed_roles=_WRITE_ROLES)

    if payload.action_class == ActionClass.FINANCIAL_EXECUTION:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Autonomous financial execution (payments/transfers) is out of MVP scope.",
        )

    existing_action = db.scalar(
        select(AgentAction).where(AgentAction.idempotency_key == payload.idempotency_key)
    )
    if existing_action is not None:
        existing_approval = db.scalar(
            select(Approval).where(Approval.agent_action_id == existing_action.id)
        )
        if existing_approval is not None:
            return _to_approval_out(existing_approval, existing_action)

    now = datetime.now(UTC)
    run = AgentRun(
        project_id=project_id,
        trigger_type="APPROVAL_REQUEST",
        status=AgentRunStatus.WAITING_APPROVAL,
        goal=f"Approval for {payload.action_type}",
        context_refs={"data_version": payload.data_version},
        started_at=now,
    )
    db.add(run)
    db.flush()

    action = AgentAction(
        agent_run_id=run.id,
        project_id=project_id,
        action_type=payload.action_type.strip(),
        action_class=payload.action_class,
        status=ActionStatus.READY,
        payload=payload.payload,
        data_version=payload.data_version,
        idempotency_key=payload.idempotency_key,
    )
    db.add(action)
    db.flush()

    approval = Approval(
        project_id=project_id,
        agent_action_id=action.id,
        required_role=payload.required_role.value,
        status=ApprovalStatus.PENDING,
        action_payload_hash=_hash_payload(payload.payload),
        data_version=payload.data_version,
        cost_impact=payload.cost_impact,
        reason=payload.reason.strip(),
        expires_at=now + timedelta(hours=payload.expires_in_hours),
    )
    db.add(approval)
    db.flush()

    db.add(
        AuditLog(
            project_id=project_id,
            actor_id=current_user.id,
            actor_type="USER",
            trigger="APPROVAL_REQUESTED",
            entity_type="approval",
            entity_id=str(approval.id),
            action="APPROVAL_CREATED",
            input_version=payload.data_version,
            approval_id=approval.id,
            outcome="PENDING",
            details={
                "action_type": action.action_type,
                "required_role": approval.required_role,
            },
        )
    )
    db.commit()
    db.refresh(approval)
    db.refresh(action)
    return _to_approval_out(approval, action)


@router.get(
    "",
    response_model=list[ApprovalOut],
    summary="List approval requests for a project",
)
def list_approvals(
    project_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
    approval_status: Annotated[ApprovalStatus | None, Query(alias="status")] = None,
) -> list[ApprovalOut]:
    """List approval requests with their bound action payload and status."""
    require_project_access(project_id, current_user, db)
    stmt = (
        select(Approval, AgentAction)
        .join(AgentAction, AgentAction.id == Approval.agent_action_id)
        .where(Approval.project_id == project_id)
        .order_by(Approval.created_at.desc())
    )
    if approval_status is not None:
        stmt = stmt.where(Approval.status == approval_status)
    rows = db.execute(stmt).all()
    return [_to_approval_out(approval, action) for approval, action in rows]


@router.post(
    "/{approval_id}/decision",
    response_model=ApprovalOut,
    summary="Approve, reject, or cancel a pending approval request",
)
def decide_approval(
    project_id: uuid.UUID,
    approval_id: uuid.UUID,
    payload: ApprovalDecisionRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> ApprovalOut:
    """Enforce role, expiry, data_version, and single-execution guarantees on approval."""
    _, effective_role = require_project_access(project_id, current_user, db)

    approval = db.scalar(
        select(Approval)
        .where(Approval.id == approval_id, Approval.project_id == project_id)
        .with_for_update()
    )
    if approval is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Approval request not found.",
        )

    action = db.get(AgentAction, approval.agent_action_id)
    assert action is not None

    if approval.status != ApprovalStatus.PENDING:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Approval is already {approval.status}; duplicate execution prevented.",
        )

    if effective_role != ProjectRole.OWNER and effective_role.value != approval.required_role:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=(
                f"Role {approval.required_role} (or OWNER) is required to decide this approval."
            ),
        )

    now = datetime.now(UTC)
    if now > approval.expires_at:
        approval.status = ApprovalStatus.EXPIRED
        action.status = ActionStatus.FAILED
        db.add(
            AuditLog(
                project_id=project_id,
                actor_id=current_user.id,
                actor_type="USER",
                trigger="APPROVAL_DECISION",
                entity_type="approval",
                entity_id=str(approval.id),
                action="APPROVAL_EXPIRED",
                input_version=approval.data_version,
                approval_id=approval.id,
                outcome="EXPIRED",
            )
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Approval request has expired.",
        )

    if (
        payload.current_data_version is not None
        and payload.current_data_version != approval.data_version
    ):
        approval.status = ApprovalStatus.CANCELLED
        approval.decided_by = current_user.id
        approval.decided_at = now
        approval.decision_note = "Cancelled automatically due to data version change."
        action.status = ActionStatus.ROLLED_BACK
        db.add(
            AuditLog(
                project_id=project_id,
                actor_id=current_user.id,
                actor_type="SYSTEM",
                trigger="DATA_VERSION_CHANGED",
                entity_type="approval",
                entity_id=str(approval.id),
                action="APPROVAL_CANCELLED_STALE_DATA",
                input_version=payload.current_data_version,
                approval_id=approval.id,
                outcome="CANCELLED",
                details={
                    "expected_version": approval.data_version,
                    "current_version": payload.current_data_version,
                },
            )
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Data version changed; approval cancelled and must be re-requested.",
        )

    if payload.decision not in (
        ApprovalStatus.APPROVED,
        ApprovalStatus.REJECTED,
        ApprovalStatus.CANCELLED,
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Decision must be APPROVED, REJECTED, or CANCELLED.",
        )

    approval.status = payload.decision
    approval.decided_by = current_user.id
    approval.decided_at = now
    approval.decision_note = payload.note

    if payload.decision == ApprovalStatus.APPROVED:
        action.status = ActionStatus.VERIFIED
        action.verified_at = now
        action.verification_evidence = {
            "approved_by": str(current_user.id),
            "payload_hash": approval.action_payload_hash,
            "note": "Draft/commitment action recorded; no autonomous payment executed.",
        }
        outcome = "SUCCEEDED"
    else:
        action.status = ActionStatus.FAILED
        outcome = payload.decision.value

    db.add(
        AuditLog(
            project_id=project_id,
            actor_id=current_user.id,
            actor_type="USER",
            trigger="APPROVAL_DECISION",
            entity_type="approval",
            entity_id=str(approval.id),
            action=f"APPROVAL_{payload.decision}",
            input_version=approval.data_version,
            tool_name=action.action_type,
            approval_id=approval.id,
            outcome=outcome,
            details={"note": payload.note, "payload_hash": approval.action_payload_hash},
        )
    )
    db.commit()
    db.refresh(approval)
    db.refresh(action)
    return _to_approval_out(approval, action)
