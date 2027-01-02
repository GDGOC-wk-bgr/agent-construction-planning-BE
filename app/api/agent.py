import uuid
from datetime import UTC, datetime
from decimal import Decimal

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from app.core.deps import CurrentUser, DbSession, require_project_access
from app.models.agent import AgentAction, AgentRun, AuditLog, RiskAlert
from app.models.enums import (
    ActionClass,
    ActionStatus,
    AgentRunStatus,
    ProjectRole,
    RiskAlertStatus,
)
from app.models.identity import User
from app.schemas.procurement_ext import (
    AgentActionOut,
    AgentActionVerifyOut,
    AgentActionVerifyRequest,
    AgentInvestigateRequest,
    AgentRunOut,
    AgentToolExecuteRequest,
    NotificationDispatchRequest,
    NotificationResultOut,
)
from app.services.llm import LlmClient

router = APIRouter(
    prefix="/projects/{project_id}",
    tags=["Agent, Verification & Notifications (FR-16, FR-17, FR-19, FR-21)"],
)

_WRITE_ROLES = [ProjectRole.OWNER, ProjectRole.PROJECT_MANAGER, ProjectRole.PROCUREMENT_STAFF]

_ALLOWED_TOOLS: dict[str, ActionClass] = {
    "calculate_price_impact": ActionClass.READ_ANALYZE,
    "create_draft_rfq": ActionClass.INTERNAL_DRAFT,
    "create_draft_po": ActionClass.INTERNAL_DRAFT,
    "create_comparison_report": ActionClass.INTERNAL_DRAFT,
    "send_in_app_notification": ActionClass.NOTIFY_REQUEST,
}


@router.post(
    "/agent/investigate",
    response_model=AgentRunOut,
    status_code=status.HTTP_201_CREATED,
)
def investigate_and_plan(
    project_id: uuid.UUID,
    payload: AgentInvestigateRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> AgentRunOut:
    """Calculate deterministic server-side cost impact and propose a bounded plan (FR-16)."""
    require_project_access(project_id, current_user, db, allowed_roles=_WRITE_ROLES)
    now = datetime.now(UTC)
    delta = payload.new_unit_price - payload.old_unit_price
    total_impact = payload.quantity * delta
    budget_pct = (
        float((total_impact / payload.budget_baseline) * Decimal("100"))
        if payload.budget_baseline is not None
        else None
    )

    llm_result = LlmClient().summarize_investigation(
        material_name=payload.material_name,
        quantity=str(payload.quantity),
        old_unit_price=str(payload.old_unit_price),
        new_unit_price=str(payload.new_unit_price),
        price_delta_per_unit=str(delta),
        total_cost_impact=str(total_impact),
        budget_impact_pct=budget_pct,
        source_ref=payload.source_ref,
    )

    run = AgentRun(
        project_id=project_id,
        trigger_type="USER_OR_EVENT",
        event_id=payload.event_id,
        status=AgentRunStatus.WAITING_APPROVAL,
        goal=f"Investigasi perubahan harga {payload.material_name}",
        context_refs={
            "source_ref": payload.source_ref,
            "quantity": str(payload.quantity),
            "old_unit_price": str(payload.old_unit_price),
            "new_unit_price": str(payload.new_unit_price),
            "price_delta_per_unit": str(delta),
            "total_cost_impact": str(total_impact),
            "budget_impact_pct": budget_pct,
            "llm_summary": llm_result.content,
            "llm_model": llm_result.model,
            "llm_latency_ms": llm_result.latency_ms,
            "llm_used_fallback": llm_result.used_fallback,
            "llm_error": llm_result.error,
            "assumptions": [
                "Perhitungan dilakukan deterministik di backend.",
                "Belum mencakup ongkir atau biaya tambahan yang belum diketahui.",
            ],
            "uncertainties": ["Stok dan jadwal kirim memerlukan konfirmasi pemasok."],
            "auto_executed": False,
        },
        started_at=now,
        finished_at=now,
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return AgentRunOut.model_validate(run)


@router.get("/agent/runs", response_model=list[AgentRunOut])
def list_agent_runs(
    project_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> list[AgentRunOut]:
    require_project_access(project_id, current_user, db)
    rows = db.scalars(
        select(AgentRun)
        .where(AgentRun.project_id == project_id)
        .order_by(AgentRun.created_at.desc())
    ).all()
    return [AgentRunOut.model_validate(r) for r in rows]


@router.post(
    "/agent/tools/execute",
    response_model=AgentActionOut,
    status_code=status.HTTP_201_CREATED,
)
def execute_agent_tool(
    project_id: uuid.UUID,
    payload: AgentToolExecuteRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> AgentActionOut:
    """Execute an allowlisted tool with idempotency_key deduplication (FR-17, BR-08, BR-09)."""
    require_project_access(project_id, current_user, db, allowed_roles=_WRITE_ROLES)
    existing = db.scalar(
        select(AgentAction).where(
            AgentAction.idempotency_key == payload.idempotency_key.strip()
        )
    )
    if existing is not None:
        return AgentActionOut.model_validate(existing)

    action_class = _ALLOWED_TOOLS.get(payload.tool_name)
    if action_class is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Tool '{payload.tool_name}' is not in the MVP allowlist.",
        )

    run = db.scalar(
        select(AgentRun).where(
            AgentRun.id == payload.agent_run_id,
            AgentRun.project_id == project_id,
        )
    )
    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Agent run not found in this project.",
        )

    action_status = (
        ActionStatus.DRAFT
        if action_class == ActionClass.INTERNAL_DRAFT
        else ActionStatus.EXECUTED
    )
    action = AgentAction(
        agent_run_id=run.id,
        project_id=project_id,
        action_type=payload.tool_name,
        action_class=action_class,
        status=action_status,
        payload={**payload.payload, "binding": False},
        idempotency_key=payload.idempotency_key.strip(),
    )
    db.add(action)
    db.commit()
    db.refresh(action)
    return AgentActionOut.model_validate(action)


@router.get("/agent/actions", response_model=list[AgentActionOut])
def list_agent_actions(
    project_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> list[AgentActionOut]:
    require_project_access(project_id, current_user, db)
    rows = db.scalars(
        select(AgentAction)
        .where(AgentAction.project_id == project_id)
        .order_by(AgentAction.created_at.desc())
    ).all()
    return [AgentActionOut.model_validate(a) for a in rows]


@router.post("/agent/actions/{action_id}/verify", response_model=AgentActionVerifyOut)
def verify_agent_action(
    project_id: uuid.UUID,
    action_id: uuid.UUID,
    payload: AgentActionVerifyRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> AgentActionVerifyOut:
    """Verify action outcome against observable evidence before resolving risk (FR-19)."""
    require_project_access(project_id, current_user, db, allowed_roles=_WRITE_ROLES)
    action = db.scalar(
        select(AgentAction).where(
            AgentAction.id == action_id,
            AgentAction.project_id == project_id,
        )
    )
    if action is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Agent action not found.",
        )

    evidence = (payload.evidence_ref or "").strip()
    observed = (payload.observed_outcome or "").strip()
    expected = payload.expected_outcome.strip()
    now = datetime.now(UTC)
    risk_resolved = False

    if not evidence or not observed:
        action.status = ActionStatus.EXECUTED
        verification_status = "PENDING_VERIFICATION"
        message = "Bukti hasil belum tersedia; status dipertahankan menunggu verifikasi."
    elif observed != expected:
        action.status = ActionStatus.FAILED
        action.verification_evidence = {
            "expected": expected,
            "observed": observed,
            "evidence_ref": evidence,
        }
        verification_status = "MISMATCH"
        message = "Bukti berbeda dari hasil yang diharapkan; risiko belum ditutup."
    else:
        action.status = ActionStatus.VERIFIED
        action.verified_at = now
        action.verification_evidence = {
            "expected": expected,
            "observed": observed,
            "evidence_ref": evidence,
        }
        verification_status = "VERIFIED"
        risk_resolved = True
        message = "Hasil cocok dengan bukti; risiko ditutup dan pemantauan dilanjutkan."
        if payload.risk_alert_id is not None:
            alert = db.scalar(
                select(RiskAlert).where(
                    RiskAlert.id == payload.risk_alert_id,
                    RiskAlert.project_id == project_id,
                )
            )
            if alert is not None:
                alert.status = RiskAlertStatus.RESOLVED

    db.commit()
    db.refresh(action)
    return AgentActionVerifyOut(
        action=AgentActionOut.model_validate(action),
        verification_status=verification_status,
        risk_resolved=risk_resolved,
        message=message,
    )


@router.post(
    "/notifications/dispatch",
    response_model=list[NotificationResultOut],
    status_code=status.HTTP_201_CREATED,
)
def dispatch_notifications(
    project_id: uuid.UUID,
    payload: NotificationDispatchRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> list[NotificationResultOut]:
    """Dispatch in-app notifications only to authorized project members (FR-21)."""
    require_project_access(project_id, current_user, db, allowed_roles=_WRITE_ROLES)
    fail_ids = set(payload.simulate_failure_user_ids)
    results: list[NotificationResultOut] = []

    for recipient_id in payload.recipient_user_ids:
        user = db.get(User, recipient_id)
        authorized = False
        if user is not None:
            try:
                require_project_access(project_id, user, db)
                authorized = True
            except HTTPException:
                authorized = False

        if not authorized:
            outcome = "BLOCKED_UNAUTHORIZED"
            detail = "Penerima tidak memiliki akses ke proyek ini."
        elif recipient_id in fail_ids:
            outcome = "FAILED"
            detail = "Pengiriman gagal (simulasi) dan dapat dicoba ulang."
        else:
            outcome = "SENT"
            detail = "Notifikasi dalam aplikasi berhasil dikirim."

        log = AuditLog(
            project_id=project_id,
            actor_id=current_user.id,
            actor_type="SYSTEM",
            trigger="NOTIFICATION_DISPATCH",
            entity_type="notification",
            entity_id=str(recipient_id),
            action="SEND_IN_APP_NOTIFICATION",
            outcome=outcome,
            details={
                "title": payload.title,
                "message": payload.message,
                "severity": payload.severity.value,
                "detail": detail,
            },
        )
        db.add(log)
        db.flush()
        results.append(
            NotificationResultOut(
                audit_log_id=log.id,
                recipient_user_id=recipient_id,
                status=outcome,
                detail=detail,
            )
        )

    db.commit()
    return results
