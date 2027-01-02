import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select

from app.core.deps import CurrentUser, DbSession, require_project_access
from app.models.agent import Event, MonitoringRule, RiskAlert
from app.models.enums import (
    EventType,
    ProjectRole,
    ProjectStatus,
    RiskAlertStatus,
    RiskSeverity,
)
from app.schemas.procurement_ext import (
    EventIngestOut,
    EventIngestRequest,
    EventOut,
    MonitoringRuleOut,
    MonitoringRuleUpsertRequest,
    MonitoringRunResultOut,
    RiskAlertDismissRequest,
    RiskAlertOut,
)

router = APIRouter(
    prefix="/projects/{project_id}",
    tags=["Monitoring, Events & Risk Alerts (FR-13, FR-14, FR-15)"],
)

_WRITE_ROLES = [ProjectRole.OWNER, ProjectRole.PROJECT_MANAGER, ProjectRole.PROCUREMENT_STAFF]

_EVENT_RULE_MAP: dict[EventType, tuple[str, RiskSeverity | None]] = {
    EventType.QUOTATION_RECEIVED: ("rule.quotation_intake_compare", None),
    EventType.PRICE_UPDATED: ("rule.price_impact_check", RiskSeverity.MEDIUM),
    EventType.PURCHASE_RECORDED: ("rule.budget_reconciliation", None),
    EventType.REQUIREMENT_CHANGED: ("rule.requirement_reevaluation", RiskSeverity.MEDIUM),
    EventType.DELIVERY_STATUS_CHANGED: ("rule.delivery_delay_check", RiskSeverity.HIGH),
    EventType.BUDGET_THRESHOLD_REACHED: ("rule.budget_threshold_alert", RiskSeverity.HIGH),
    EventType.GEO_PROFILE_UPDATED: ("rule.geo_material_reevaluation", RiskSeverity.LOW),
    EventType.QUOTATION_EXPIRING: ("rule.quotation_freshness_reminder", RiskSeverity.MEDIUM),
}


@router.post(
    "/monitoring/rules",
    response_model=MonitoringRuleOut,
    status_code=status.HTTP_201_CREATED,
)
def create_monitoring_rule(
    project_id: uuid.UUID,
    payload: MonitoringRuleUpsertRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> MonitoringRuleOut:
    """Create a scheduled monitoring rule (default thresholds 80% / 100%, BR-06)."""
    project, _ = require_project_access(
        project_id, current_user, db, allowed_roles=_WRITE_ROLES
    )
    now = datetime.now(UTC)
    next_run = (
        now + timedelta(days=1)
        if payload.is_enabled and project.status == ProjectStatus.ACTIVE
        else None
    )
    rule = MonitoringRule(
        project_id=project_id,
        rule_type=payload.rule_type.strip(),
        cadence=payload.cadence.strip().upper(),
        threshold_config=payload.threshold_config,
        is_enabled=payload.is_enabled,
        next_run_at=next_run,
    )
    db.add(rule)
    db.commit()
    db.refresh(rule)
    return MonitoringRuleOut.model_validate(rule)


@router.get("/monitoring/rules", response_model=list[MonitoringRuleOut])
def list_monitoring_rules(
    project_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> list[MonitoringRuleOut]:
    require_project_access(project_id, current_user, db)
    rows = db.scalars(
        select(MonitoringRule)
        .where(MonitoringRule.project_id == project_id)
        .order_by(MonitoringRule.created_at.desc())
    ).all()
    return [MonitoringRuleOut.model_validate(r) for r in rows]


@router.post("/monitoring/rules/{rule_id}/run", response_model=MonitoringRunResultOut)
def run_monitoring_rule(
    project_id: uuid.UUID,
    rule_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
    simulate_failure: Annotated[bool, Query()] = False,
) -> MonitoringRunResultOut:
    """Run a scheduled monitoring rule (only ACTIVE projects execute per BR-07)."""
    project, _ = require_project_access(
        project_id, current_user, db, allowed_roles=_WRITE_ROLES
    )
    rule = db.scalar(
        select(MonitoringRule).where(
            MonitoringRule.id == rule_id,
            MonitoringRule.project_id == project_id,
        )
    )
    if rule is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Monitoring rule not found.",
        )

    if not rule.is_enabled or project.status != ProjectStatus.ACTIVE:
        return MonitoringRunResultOut(
            rule_id=rule.id,
            project_id=project_id,
            status="SKIPPED",
            message=(
                f"Proyek berstatus '{project.status.value}'; "
                "pemantauan terjadwal hanya berjalan untuk proyek ACTIVE (BR-07)."
            ),
            next_run_at=rule.next_run_at,
        )

    now = datetime.now(UTC)
    if simulate_failure:
        retry_at = now + timedelta(minutes=15)
        rule.last_run_at = now
        rule.next_run_at = retry_at
        db.commit()
        return MonitoringRunResultOut(
            rule_id=rule.id,
            project_id=project_id,
            status="FAILED",
            message="Gagal memeriksa sumber; percobaan ulang dijadwalkan.",
            next_run_at=retry_at,
        )

    next_run = now + timedelta(days=1)
    rule.last_run_at = now
    rule.next_run_at = next_run
    db.commit()
    return MonitoringRunResultOut(
        rule_id=rule.id,
        project_id=project_id,
        status="COMPLETED",
        message="Pemeriksaan terjadwal selesai.",
        next_run_at=next_run,
    )


@router.post("/events", response_model=EventIngestOut)
def ingest_event(
    project_id: uuid.UUID,
    payload: EventIngestRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> EventIngestOut:
    """Ingest EV-01..EV-08 with unique external_event_id deduplication (FR-14, BR-08)."""
    require_project_access(project_id, current_user, db, allowed_roles=_WRITE_ROLES)
    existing = db.scalar(
        select(Event).where(Event.external_event_id == payload.external_event_id.strip())
    )
    if existing is not None:
        rule_name, _ = _EVENT_RULE_MAP[existing.event_type]
        return EventIngestOut(
            event=EventOut.model_validate(existing),
            duplicate=True,
            matched_rule=rule_name,
            triggered_alert_id=None,
            message="Peristiwa duplikat diabaikan; tidak memicu aksi kedua (BR-08).",
        )

    now = datetime.now(UTC)
    rule_name, base_severity = _EVENT_RULE_MAP[payload.event_type]
    event = Event(
        project_id=project_id,
        event_type=payload.event_type,
        external_event_id=payload.external_event_id.strip(),
        payload=payload.payload,
        status="PROCESSED",
        processed_at=now,
    )
    db.add(event)
    db.flush()

    alert_id: uuid.UUID | None = None
    if payload.event_type == EventType.BUDGET_THRESHOLD_REACHED:
        used_pct = float(payload.payload.get("budget_used_pct", 80))
        severity = RiskSeverity.CRITICAL if used_pct >= 100 else RiskSeverity.HIGH
        dedupe_key = f"budget:{payload.payload.get('item', 'project_budget')}"
        alert = _create_or_update_alert(
            db,
            project_id=project_id,
            event_id=event.id,
            dedupe_key=dedupe_key,
            severity=severity,
            title=f"Anggaran mencapai {used_pct:.1f}%",
            impact_summary=f"Ambang anggaran terpicu oleh event {payload.external_event_id}.",
        )
        alert_id = alert.id
    elif base_severity is not None:
        item_key = str(payload.payload.get("item") or "general")
        dedupe_key = f"{payload.event_type.value}:{item_key}"
        alert = _create_or_update_alert(
            db,
            project_id=project_id,
            event_id=event.id,
            dedupe_key=dedupe_key,
            severity=base_severity,
            title=f"{payload.event_type.value} pada {item_key}",
            impact_summary=f"Event {payload.external_event_id} diarahkan ke {rule_name}.",
        )
        alert_id = alert.id

    db.commit()
    db.refresh(event)
    return EventIngestOut(
        event=EventOut.model_validate(event),
        duplicate=False,
        matched_rule=rule_name,
        triggered_alert_id=alert_id,
        message=f"Peristiwa diproses melalui aturan '{rule_name}'.",
    )


def _create_or_update_alert(
    db: DbSession,
    *,
    project_id: uuid.UUID,
    event_id: uuid.UUID,
    dedupe_key: str,
    severity: RiskSeverity,
    title: str,
    impact_summary: str,
) -> RiskAlert:
    existing = db.scalar(
        select(RiskAlert).where(
            RiskAlert.project_id == project_id,
            RiskAlert.dedupe_key == dedupe_key,
            RiskAlert.status.notin_([RiskAlertStatus.RESOLVED, RiskAlertStatus.DISMISSED]),
        )
    )
    if existing is not None:
        rank = {
            RiskSeverity.LOW: 1,
            RiskSeverity.MEDIUM: 2,
            RiskSeverity.HIGH: 3,
            RiskSeverity.CRITICAL: 4,
        }
        if rank[severity] >= rank[existing.severity]:
            existing.severity = severity
            existing.title = title
        existing.impact_summary = f"{existing.impact_summary} | {impact_summary}"
        db.flush()
        return existing

    alert = RiskAlert(
        project_id=project_id,
        event_id=event_id,
        severity=severity,
        status=RiskAlertStatus.OPEN,
        title=title,
        impact_summary=impact_summary,
        dedupe_key=dedupe_key,
    )
    db.add(alert)
    db.flush()
    return alert


@router.get("/events", response_model=list[EventOut])
def list_events(
    project_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> list[EventOut]:
    require_project_access(project_id, current_user, db)
    rows = db.scalars(
        select(Event).where(Event.project_id == project_id).order_by(Event.received_at.desc())
    ).all()
    return [EventOut.model_validate(e) for e in rows]


@router.get("/risk-alerts", response_model=list[RiskAlertOut])
def list_risk_alerts(
    project_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
    severity: Annotated[RiskSeverity | None, Query()] = None,
    alert_status: Annotated[RiskAlertStatus | None, Query(alias="status")] = None,
) -> list[RiskAlertOut]:
    require_project_access(project_id, current_user, db)
    stmt = (
        select(RiskAlert)
        .where(RiskAlert.project_id == project_id)
        .order_by(RiskAlert.updated_at.desc())
    )
    if severity is not None:
        stmt = stmt.where(RiskAlert.severity == severity)
    if alert_status is not None:
        stmt = stmt.where(RiskAlert.status == alert_status)
    return [RiskAlertOut.model_validate(a) for a in db.scalars(stmt).all()]


@router.post("/risk-alerts/{alert_id}/acknowledge", response_model=RiskAlertOut)
def acknowledge_risk_alert(
    project_id: uuid.UUID,
    alert_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> RiskAlertOut:
    require_project_access(project_id, current_user, db, allowed_roles=_WRITE_ROLES)
    alert = db.scalar(
        select(RiskAlert).where(RiskAlert.id == alert_id, RiskAlert.project_id == project_id)
    )
    if alert is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Risk alert not found."
        )
    alert.status = RiskAlertStatus.ACKNOWLEDGED
    db.commit()
    db.refresh(alert)
    return RiskAlertOut.model_validate(alert)


@router.post("/risk-alerts/{alert_id}/dismiss", response_model=RiskAlertOut)
def dismiss_risk_alert(
    project_id: uuid.UUID,
    alert_id: uuid.UUID,
    payload: RiskAlertDismissRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> RiskAlertOut:
    require_project_access(project_id, current_user, db, allowed_roles=_WRITE_ROLES)
    alert = db.scalar(
        select(RiskAlert).where(RiskAlert.id == alert_id, RiskAlert.project_id == project_id)
    )
    if alert is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Risk alert not found."
        )
    alert.status = RiskAlertStatus.DISMISSED
    alert.dismiss_reason = payload.reason
    db.commit()
    db.refresh(alert)
    return RiskAlertOut.model_validate(alert)
