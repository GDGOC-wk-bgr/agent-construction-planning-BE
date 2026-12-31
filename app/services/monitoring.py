from datetime import UTC, datetime, timedelta
from uuid import uuid4

from app.repositories.monitoring import MonitoringRepository
from app.schemas.common import UserRole, can_manage_suppliers
from app.schemas.monitoring import (
    EventType,
    MonitoringEventInput,
    MonitoringEventRecord,
    MonitoringEventResult,
    MonitoringRunRecord,
    MonitoringRunStatus,
    MonitoringRunTrigger,
    MonitoringScheduleRecord,
    MonitoringScheduleUpsert,
    ProjectStatus,
    RiskAlertRecord,
    RiskAlertStatus,
    RiskSeverity,
)

# Deterministic rule routing for EV-01 through EV-08.
EVENT_RULE_MAP: dict[EventType, tuple[str, RiskSeverity, str]] = {
    EventType.QUOTATION_RECEIVED: (
        "rule.quotation_intake_compare",
        RiskSeverity.INFO,
        "Normalisasi penawaran dan jalankan perbandingan pemasok.",
    ),
    EventType.PRICE_UPDATED: (
        "rule.price_impact_check",
        RiskSeverity.MEDIUM,
        "Hitung dampak perubahan harga terhadap sisa kebutuhan dan anggaran.",
    ),
    EventType.PURCHASE_RECORDED: (
        "rule.budget_reconciliation",
        RiskSeverity.INFO,
        "Perbarui realisasi anggaran dan rekonsiliasi sisa kebutuhan.",
    ),
    EventType.REQUIREMENT_CHANGED: (
        "rule.requirement_reevaluation",
        RiskSeverity.MEDIUM,
        "Evaluasi ulang kecocokan material/pemasok dan paparan biaya.",
    ),
    EventType.DELIVERY_STATUS_CHANGED: (
        "rule.delivery_delay_check",
        RiskSeverity.HIGH,
        "Bandingkan estimasi pengiriman dengan tanggal kebutuhan proyek.",
    ),
    EventType.BUDGET_THRESHOLD_REACHED: (
        "rule.budget_threshold_alert",
        RiskSeverity.HIGH,
        "Buat peringatan selisih anggaran dan tinjau alternatif biaya.",
    ),
    EventType.GEO_PROFILE_UPDATED: (
        "rule.geo_material_reevaluation",
        RiskSeverity.LOW,
        "Tinjau ulang kelayakan material yang terdampak konteks lokasi.",
    ),
    EventType.QUOTATION_EXPIRING: (
        "rule.quotation_freshness_reminder",
        RiskSeverity.MEDIUM,
        "Minta pembaruan penawaran sebelum masa berlaku berakhir.",
    ),
}

DEFAULT_WARNING_THRESHOLD_PCT = 80.0
DEFAULT_CRITICAL_THRESHOLD_PCT = 100.0
DEFAULT_STALE_FRESHNESS_MINUTES = 1440  # 24 hours


class MonitoringNotFoundError(LookupError):
    """Raised when a schedule or alert ID is not found."""


class MonitoringPermissionError(PermissionError):
    """Raised when a read-only role attempts to mutate monitoring state."""


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _severity_rank(severity: RiskSeverity) -> int:
    order = {
        RiskSeverity.INFO: 0,
        RiskSeverity.LOW: 1,
        RiskSeverity.MEDIUM: 2,
        RiskSeverity.HIGH: 3,
        RiskSeverity.CRITICAL: 4,
    }
    return order[severity]


class MonitoringService:
    """Deterministic business logic for FR-13, FR-14, and FR-15."""

    def __init__(self, repository: MonitoringRepository) -> None:
        self._repository = repository

    def _require_write_access(self, role: UserRole) -> None:
        if not can_manage_suppliers(role):
            raise MonitoringPermissionError("Viewer role has read-only access to monitoring.")

    def upsert_schedule(
        self,
        payload: MonitoringScheduleUpsert,
        *,
        role: UserRole,
    ) -> MonitoringScheduleRecord:
        self._require_write_access(role)
        now = _utcnow()
        next_run = (
            now + timedelta(minutes=payload.cadence_minutes)
            if payload.enabled
            and (payload.project_status == ProjectStatus.ACTIVE or payload.allow_non_active)
            else None
        )
        record = MonitoringScheduleRecord(
            **payload.model_dump(),
            next_run_at=next_run,
            last_run_at=None,
            consecutive_failures=0,
            updated_at=now,
        )
        return self._repository.save_schedule(record)

    def list_schedules(self) -> list[MonitoringScheduleRecord]:
        return self._repository.list_schedules()

    def _create_or_group_alert(
        self,
        *,
        project_id: str,
        dedupe_key: str,
        event_type: EventType | None,
        affected_item: str,
        severity: RiskSeverity,
        title: str,
        evidence: list[str],
        recommended_next_step: str,
        is_default_threshold: bool = False,
        now: datetime | None = None,
    ) -> RiskAlertRecord:
        ts = now or _utcnow()
        existing = self._repository.find_open_alert_by_dedupe_key(project_id, dedupe_key)
        if existing is not None:
            merged_severity = (
                severity
                if _severity_rank(severity) > _severity_rank(existing.severity)
                else existing.severity
            )
            merged_evidence = list(existing.evidence)
            for ev in evidence:
                if ev not in merged_evidence:
                    merged_evidence.append(ev)
            updated = existing.model_copy(
                update={
                    "severity": merged_severity,
                    "title": title if _severity_rank(severity) >= _severity_rank(existing.severity) else existing.title,
                    "evidence": merged_evidence,
                    "recommended_next_step": recommended_next_step,
                    "occurrence_count": existing.occurrence_count + 1,
                    "escalated": existing.escalated or merged_severity == RiskSeverity.CRITICAL,
                    "updated_at": ts,
                }
            )
            return self._repository.save_alert(updated)

        alert = RiskAlertRecord(
            id=f"alt-{uuid4().hex[:10]}",
            project_id=project_id,
            dedupe_key=dedupe_key,
            event_type=event_type,
            affected_item=affected_item,
            severity=severity,
            status=RiskAlertStatus.OPEN,
            title=title,
            evidence=evidence,
            recommended_next_step=recommended_next_step,
            occurrence_count=1,
            escalated=severity == RiskSeverity.CRITICAL,
            is_default_threshold=is_default_threshold,
            created_at=ts,
            updated_at=ts,
        )
        return self._repository.save_alert(alert)

    def _evaluate_budget_threshold(
        self,
        *,
        project_id: str,
        used_pct: float,
        warning_pct: float,
        critical_pct: float,
        is_default_threshold: bool,
        affected_item: str,
        source_note: str,
        now: datetime,
    ) -> RiskAlertRecord | None:
        threshold_label = " (ambang default)" if is_default_threshold else ""
        if used_pct >= critical_pct:
            return self._create_or_group_alert(
                project_id=project_id,
                dedupe_key=f"budget:{affected_item.casefold()}",
                event_type=EventType.BUDGET_THRESHOLD_REACHED,
                affected_item=affected_item,
                severity=RiskSeverity.CRITICAL,
                title=f"Anggaran mencapai {used_pct:.1f}% (kritis >= {critical_pct:.0f}%{threshold_label})",
                evidence=[source_note, f"Pemakaian anggaran: {used_pct:.1f}%"],
                recommended_next_step=(
                    "Eskalasi segera ke pemilik/manajer proyek dan tahan komitmen pembelian baru."
                ),
                is_default_threshold=is_default_threshold,
                now=now,
            )
        if used_pct >= warning_pct:
            return self._create_or_group_alert(
                project_id=project_id,
                dedupe_key=f"budget:{affected_item.casefold()}",
                event_type=EventType.BUDGET_THRESHOLD_REACHED,
                affected_item=affected_item,
                severity=RiskSeverity.HIGH,
                title=f"Anggaran mencapai {used_pct:.1f}% (peringatan >= {warning_pct:.0f}%{threshold_label})",
                evidence=[source_note, f"Pemakaian anggaran: {used_pct:.1f}%"],
                recommended_next_step="Tinjau selisih anggaran dan siapkan penawaran alternatif.",
                is_default_threshold=is_default_threshold,
                now=now,
            )
        return None

    def run_scheduled_monitoring(
        self,
        project_id: str,
        payload: MonitoringRunTrigger,
        *,
        role: UserRole,
    ) -> MonitoringRunRecord:
        self._require_write_access(role)
        schedule = self._repository.get_schedule(project_id)
        if schedule is None:
            raise MonitoringNotFoundError(f"Monitoring schedule for '{project_id}' not found.")

        now = _utcnow()
        # BR-07: scheduled monitoring only runs for ACTIVE projects unless explicitly allowed.
        if not schedule.enabled:
            run = MonitoringRunRecord(
                id=f"run-{uuid4().hex[:10]}",
                project_id=project_id,
                status=MonitoringRunStatus.SKIPPED,
                attempt=0,
                max_retries=schedule.max_retries,
                findings=["Jadwal pemantauan sedang dinonaktifkan."],
                started_at=now,
                finished_at=now,
            )
            return self._repository.save_run(run)

        if schedule.project_status != ProjectStatus.ACTIVE and not schedule.allow_non_active:
            run = MonitoringRunRecord(
                id=f"run-{uuid4().hex[:10]}",
                project_id=project_id,
                status=MonitoringRunStatus.SKIPPED,
                attempt=0,
                max_retries=schedule.max_retries,
                findings=[
                    f"Proyek berstatus '{schedule.project_status}'; pemantauan terjadwal "
                    "hanya berjalan untuk proyek ACTIVE (BR-07)."
                ],
                started_at=now,
                finished_at=now,
            )
            return self._repository.save_run(run)

        if payload.simulate_failure:
            attempt = schedule.consecutive_failures + 1
            retry_scheduled = attempt <= schedule.max_retries
            # Bounded exponential backoff: 5m, 10m, 20m, ... capped at 60m.
            backoff_minutes = min(5 * (2 ** (attempt - 1)), 60)
            next_retry_at = now + timedelta(minutes=backoff_minutes) if retry_scheduled else None
            updated_schedule = schedule.model_copy(
                update={
                    "consecutive_failures": attempt,
                    "last_run_at": now,
                    "next_run_at": next_retry_at,
                    "updated_at": now,
                }
            )
            self._repository.save_schedule(updated_schedule)
            run = MonitoringRunRecord(
                id=f"run-{uuid4().hex[:10]}",
                project_id=project_id,
                status=MonitoringRunStatus.FAILED,
                attempt=attempt,
                max_retries=schedule.max_retries,
                error_message=payload.error_detail or "Koneksi penyedia data gagal sementara.",
                next_retry_at=next_retry_at,
                next_run_at=next_retry_at,
                findings=[
                    f"Percobaan {attempt}/{schedule.max_retries} gagal; "
                    + (
                        f"dijadwalkan ulang dalam {backoff_minutes} menit."
                        if retry_scheduled
                        else "batas percobaan ulang tercapai."
                    )
                ],
                started_at=now,
                finished_at=now,
            )
            return self._repository.save_run(run)

        used_pct = (
            payload.budget_used_pct
            if payload.budget_used_pct is not None
            else schedule.budget_used_pct
        )
        findings = [f"Sumber diperiksa: {', '.join(schedule.sources)}."]
        alert_ids: list[str] = []
        if used_pct is not None:
            alert = self._evaluate_budget_threshold(
                project_id=project_id,
                used_pct=used_pct,
                warning_pct=schedule.warning_threshold_pct,
                critical_pct=schedule.critical_threshold_pct,
                is_default_threshold=schedule.is_default_threshold,
                affected_item="project_budget",
                source_note=f"Pemeriksaan terjadwal {now.isoformat()}",
                now=now,
            )
            if alert is not None:
                alert_ids.append(alert.id)
                findings.append(f"Ambang anggaran terpicu: {alert.severity} ({used_pct:.1f}%).")

        next_run_at = now + timedelta(minutes=schedule.cadence_minutes)
        updated_schedule = schedule.model_copy(
            update={
                "budget_used_pct": used_pct,
                "consecutive_failures": 0,
                "last_run_at": now,
                "next_run_at": next_run_at,
                "updated_at": now,
            }
        )
        self._repository.save_schedule(updated_schedule)
        run = MonitoringRunRecord(
            id=f"run-{uuid4().hex[:10]}",
            project_id=project_id,
            status=MonitoringRunStatus.COMPLETED,
            attempt=1,
            max_retries=schedule.max_retries,
            next_run_at=next_run_at,
            findings=findings,
            triggered_alert_ids=alert_ids,
            started_at=now,
            finished_at=now,
        )
        return self._repository.save_run(run)

    def list_runs(self, *, project_id: str | None = None) -> list[MonitoringRunRecord]:
        return self._repository.list_runs(project_id=project_id)

    def ingest_event(
        self,
        event: MonitoringEventInput,
        *,
        role: UserRole,
    ) -> MonitoringEventResult:
        self._require_write_access(role)
        now = _utcnow()
        existing = self._repository.get_event(event.event_id)
        if existing is not None:
            return MonitoringEventResult(
                event_id=existing.event_id,
                event_type=existing.event_type,
                project_id=existing.project_id,
                duplicate=True,
                matched_rule=existing.matched_rule,
                triggered_alert_id=None,
                message="Peristiwa duplikat diabaikan; tidak memicu aksi kedua (BR-08).",
                received_at=now,
            )

        rule_name, base_severity, next_step = EVENT_RULE_MAP[event.event_type]
        affected_item = event.affected_item or str(event.payload.get("item") or "general")
        evidence = [
            f"Event {event.event_id} ({event.event_type}) dari {event.source_label}",
            f"Waktu kejadian: {event.occurred_at.isoformat()}",
        ]
        if (
            event.freshness_minutes is not None
            and event.freshness_minutes > DEFAULT_STALE_FRESHNESS_MINUTES
        ):
            evidence.append(
                f"PERINGATAN STALE: usia data {event.freshness_minutes} menit "
                f"(> {DEFAULT_STALE_FRESHNESS_MINUTES} menit)."
            )

        alert: RiskAlertRecord | None = None
        if event.event_type == EventType.BUDGET_THRESHOLD_REACHED:
            schedule = self._repository.get_schedule(event.project_id)
            warn_pct = (
                schedule.warning_threshold_pct if schedule else DEFAULT_WARNING_THRESHOLD_PCT
            )
            crit_pct = (
                schedule.critical_threshold_pct if schedule else DEFAULT_CRITICAL_THRESHOLD_PCT
            )
            is_default = schedule.is_default_threshold if schedule else True
            used_pct = float(event.payload.get("budget_used_pct", warn_pct))
            alert = self._evaluate_budget_threshold(
                project_id=event.project_id,
                used_pct=used_pct,
                warning_pct=warn_pct,
                critical_pct=crit_pct,
                is_default_threshold=is_default,
                affected_item=affected_item,
                source_note=evidence[0],
                now=now,
            )
        elif base_severity != RiskSeverity.INFO:
            dedupe_key = f"{event.event_type}:{affected_item.casefold()}"
            alert = self._create_or_group_alert(
                project_id=event.project_id,
                dedupe_key=dedupe_key,
                event_type=event.event_type,
                affected_item=affected_item,
                severity=base_severity,
                title=f"{event.event_type} terdeteksi pada {affected_item}",
                evidence=evidence,
                recommended_next_step=next_step,
                now=now,
            )

        record = MonitoringEventRecord(
            **event.model_dump(),
            matched_rule=rule_name,
            triggered_alert_id=alert.id if alert is not None else None,
            received_at=now,
        )
        self._repository.save_event(record)

        return MonitoringEventResult(
            event_id=record.event_id,
            event_type=record.event_type,
            project_id=record.project_id,
            duplicate=False,
            matched_rule=rule_name,
            triggered_alert_id=record.triggered_alert_id,
            message=f"Peristiwa diterima dan diarahkan ke aturan '{rule_name}'.",
            received_at=now,
        )

    def list_events(self, *, project_id: str | None = None) -> list[MonitoringEventRecord]:
        return self._repository.list_events(project_id=project_id)

    def list_alerts(
        self,
        *,
        project_id: str | None = None,
        severity: RiskSeverity | None = None,
        status: RiskAlertStatus | None = None,
    ) -> list[RiskAlertRecord]:
        alerts = [
            a
            for a in self._repository.list_alerts()
            if (project_id is None or a.project_id == project_id)
            and (severity is None or a.severity == severity)
            and (status is None or a.status == status)
        ]
        alerts.sort(key=lambda a: (_severity_rank(a.severity), a.updated_at), reverse=True)
        return alerts

    def acknowledge_alert(self, alert_id: str, *, role: UserRole) -> RiskAlertRecord:
        self._require_write_access(role)
        alert = self._repository.get_alert(alert_id)
        if alert is None:
            raise MonitoringNotFoundError(f"Risk alert '{alert_id}' not found.")
        updated = alert.model_copy(
            update={"status": RiskAlertStatus.ACKNOWLEDGED, "updated_at": _utcnow()}
        )
        return self._repository.save_alert(updated)

    def dismiss_alert(self, alert_id: str, *, reason: str, role: UserRole) -> RiskAlertRecord:
        self._require_write_access(role)
        alert = self._repository.get_alert(alert_id)
        if alert is None:
            raise MonitoringNotFoundError(f"Risk alert '{alert_id}' not found.")
        updated = alert.model_copy(
            update={
                "status": RiskAlertStatus.DISMISSED,
                "dismiss_reason": reason.strip(),
                "updated_at": _utcnow(),
            }
        )
        return self._repository.save_alert(updated)
