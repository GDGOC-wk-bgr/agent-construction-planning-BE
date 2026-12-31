import uuid
from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import select

from app.core.deps import CurrentUser, DbSession, require_project_access
from app.models.agent import AuditLog
from app.schemas.approvals import AuditLogOut

router = APIRouter(prefix="/projects/{project_id}/audit-logs", tags=["Audit Logs (FR-20)"])


@router.get(
    "",
    response_model=list[AuditLogOut],
    summary="List append-only activity and audit logs for a project",
)
def list_audit_logs(
    project_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> list[AuditLogOut]:
    """Return immutable append-only audit log entries for the project."""
    require_project_access(project_id, current_user, db)
    rows = db.scalars(
        select(AuditLog)
        .where(AuditLog.project_id == project_id)
        .order_by(AuditLog.created_at.desc())
        .limit(limit)
    ).all()
    return [AuditLogOut.model_validate(row) for row in rows]
