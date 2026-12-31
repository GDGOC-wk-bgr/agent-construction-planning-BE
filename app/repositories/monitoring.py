from threading import Lock
from typing import Protocol

from app.schemas.monitoring import (
    MonitoringEventRecord,
    MonitoringRunRecord,
    MonitoringScheduleRecord,
    RiskAlertRecord,
    RiskAlertStatus,
)


class MonitoringRepository(Protocol):
    """Storage abstraction for schedules, runs, deduplicated events, and risk alerts."""

    def get_schedule(self, project_id: str) -> MonitoringScheduleRecord | None: ...

    def list_schedules(self) -> list[MonitoringScheduleRecord]: ...

    def save_schedule(self, schedule: MonitoringScheduleRecord) -> MonitoringScheduleRecord: ...

    def save_run(self, run: MonitoringRunRecord) -> MonitoringRunRecord: ...

    def list_runs(self, project_id: str | None = None) -> list[MonitoringRunRecord]: ...

    def get_event(self, event_id: str) -> MonitoringEventRecord | None: ...

    def list_events(self, project_id: str | None = None) -> list[MonitoringEventRecord]: ...

    def save_event(self, event: MonitoringEventRecord) -> MonitoringEventRecord: ...

    def get_alert(self, alert_id: str) -> RiskAlertRecord | None: ...

    def find_open_alert_by_dedupe_key(
        self, project_id: str, dedupe_key: str
    ) -> RiskAlertRecord | None: ...

    def list_alerts(self) -> list[RiskAlertRecord]: ...

    def save_alert(self, alert: RiskAlertRecord) -> RiskAlertRecord: ...


class InMemoryMonitoringRepository:
    """Thread-safe in-memory monitoring repository for MVP development and testing."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._schedules: dict[str, MonitoringScheduleRecord] = {}
        self._runs: list[MonitoringRunRecord] = []
        self._events: dict[str, MonitoringEventRecord] = {}
        self._alerts: dict[str, RiskAlertRecord] = {}

    def get_schedule(self, project_id: str) -> MonitoringScheduleRecord | None:
        with self._lock:
            record = self._schedules.get(project_id)
            return record.model_copy(deep=True) if record is not None else None

    def list_schedules(self) -> list[MonitoringScheduleRecord]:
        with self._lock:
            return [s.model_copy(deep=True) for s in self._schedules.values()]

    def save_schedule(self, schedule: MonitoringScheduleRecord) -> MonitoringScheduleRecord:
        with self._lock:
            self._schedules[schedule.project_id] = schedule.model_copy(deep=True)
            return schedule.model_copy(deep=True)

    def save_run(self, run: MonitoringRunRecord) -> MonitoringRunRecord:
        with self._lock:
            self._runs.append(run.model_copy(deep=True))
            return run.model_copy(deep=True)

    def list_runs(self, project_id: str | None = None) -> list[MonitoringRunRecord]:
        with self._lock:
            runs = [
                r.model_copy(deep=True)
                for r in self._runs
                if project_id is None or r.project_id == project_id
            ]
            runs.reverse()
            return runs

    def get_event(self, event_id: str) -> MonitoringEventRecord | None:
        with self._lock:
            record = self._events.get(event_id)
            return record.model_copy(deep=True) if record is not None else None

    def list_events(self, project_id: str | None = None) -> list[MonitoringEventRecord]:
        with self._lock:
            return [
                e.model_copy(deep=True)
                for e in self._events.values()
                if project_id is None or e.project_id == project_id
            ]

    def save_event(self, event: MonitoringEventRecord) -> MonitoringEventRecord:
        with self._lock:
            self._events[event.event_id] = event.model_copy(deep=True)
            return event.model_copy(deep=True)

    def get_alert(self, alert_id: str) -> RiskAlertRecord | None:
        with self._lock:
            record = self._alerts.get(alert_id)
            return record.model_copy(deep=True) if record is not None else None

    def find_open_alert_by_dedupe_key(
        self, project_id: str, dedupe_key: str
    ) -> RiskAlertRecord | None:
        with self._lock:
            for alert in self._alerts.values():
                if (
                    alert.project_id == project_id
                    and alert.dedupe_key == dedupe_key
                    and alert.status not in (RiskAlertStatus.RESOLVED, RiskAlertStatus.DISMISSED)
                ):
                    return alert.model_copy(deep=True)
            return None

    def list_alerts(self) -> list[RiskAlertRecord]:
        with self._lock:
            return [a.model_copy(deep=True) for a in self._alerts.values()]

    def save_alert(self, alert: RiskAlertRecord) -> RiskAlertRecord:
        with self._lock:
            self._alerts[alert.id] = alert.model_copy(deep=True)
            return alert.model_copy(deep=True)
