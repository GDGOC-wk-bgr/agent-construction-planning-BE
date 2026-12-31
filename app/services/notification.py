from datetime import UTC, datetime
from threading import Lock
from uuid import uuid4

from app.schemas.common import UserRole, can_manage_suppliers
from app.schemas.notification import (
    NotificationDeliveryStatus,
    NotificationDispatchRequest,
    NotificationRecord,
)


class NotificationNotFoundError(LookupError):
    """Raised when a notification ID does not exist."""


class NotificationPermissionError(PermissionError):
    """Raised when a read-only role attempts to dispatch or retry notifications."""


def _utcnow() -> datetime:
    return datetime.now(UTC)


class NotificationService:
    """In-app notification dispatch, authorization filtering, and retry (FR-21)."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._items: dict[str, NotificationRecord] = {}

    def _require_write_access(self, role: UserRole) -> None:
        if not can_manage_suppliers(role):
            raise NotificationPermissionError(
                "Viewer role cannot dispatch or retry notifications."
            )

    def dispatch(
        self,
        payload: NotificationDispatchRequest,
        *,
        role: UserRole,
    ) -> list[NotificationRecord]:
        self._require_write_access(role)
        now = _utcnow()
        simulated_failures = set(payload.simulate_failure_for_user_ids)
        created: list[NotificationRecord] = []

        for recipient in payload.recipients:
            authorized = payload.project_id in recipient.project_ids
            if not authorized:
                status = NotificationDeliveryStatus.BLOCKED_UNAUTHORIZED
                error = (
                    f"Penerima '{recipient.user_id}' tidak memiliki akses ke proyek "
                    f"'{payload.project_id}'."
                )
            elif recipient.user_id in simulated_failures:
                status = NotificationDeliveryStatus.FAILED
                error = "Gagal mengirim notifikasi ke saluran dalam aplikasi (simulasi)."
            else:
                status = NotificationDeliveryStatus.SENT
                error = None

            record = NotificationRecord(
                id=f"ntf-{uuid4().hex[:10]}",
                project_id=payload.project_id,
                recipient_user_id=recipient.user_id,
                recipient_role=recipient.role,
                title=payload.title,
                message=payload.message,
                severity=payload.severity,
                status=status,
                attempt=1,
                error_message=error,
                read=False,
                created_at=now,
                updated_at=now,
            )
            with self._lock:
                self._items[record.id] = record.model_copy(deep=True)
            created.append(record)

        return created

    def list_notifications(
        self,
        *,
        project_id: str | None = None,
        recipient_user_id: str | None = None,
        status: NotificationDeliveryStatus | None = None,
    ) -> list[NotificationRecord]:
        with self._lock:
            return [
                n.model_copy(deep=True)
                for n in self._items.values()
                if (project_id is None or n.project_id == project_id)
                and (recipient_user_id is None or n.recipient_user_id == recipient_user_id)
                and (status is None or n.status == status)
            ]

    def retry_notification(
        self,
        notification_id: str,
        *,
        role: UserRole,
    ) -> NotificationRecord:
        self._require_write_access(role)
        with self._lock:
            record = self._items.get(notification_id)
            if record is None:
                raise NotificationNotFoundError(f"Notification '{notification_id}' not found.")
            if record.status == NotificationDeliveryStatus.BLOCKED_UNAUTHORIZED:
                raise NotificationPermissionError(
                    "Cannot retry notification for an unauthorized recipient."
                )
            updated = record.model_copy(
                update={
                    "status": NotificationDeliveryStatus.SENT,
                    "attempt": record.attempt + 1,
                    "error_message": None,
                    "updated_at": _utcnow(),
                }
            )
            self._items[notification_id] = updated.model_copy(deep=True)
            return updated
