import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import selectinload

from app.core.deps import CurrentUser, DbSession, require_org_access, require_project_access
from app.models.agent import Approval, RiskAlert
from app.models.enums import (
    ApprovalStatus,
    OrgRole,
    ProjectRole,
    ProjectStatus,
    RiskAlertStatus,
)
from app.models.identity import OrganizationMember, User
from app.models.material import MaterialRequirement
from app.models.procurement import Budget, BudgetItem
from app.models.project import Project, ProjectLocation, ProjectMember
from app.schemas.projects import (
    ProjectCreateRequest,
    ProjectLocationOut,
    ProjectMemberOut,
    ProjectMemberUpsertRequest,
    ProjectOut,
    ProjectSummaryOut,
    ProjectUpdateRequest,
)

router = APIRouter(prefix="/projects", tags=["Projects & Members (FR-02)"])

_ALLOWED_STATUS_TRANSITIONS: dict[ProjectStatus, set[ProjectStatus]] = {
    ProjectStatus.DRAFT: {ProjectStatus.ACTIVE, ProjectStatus.ON_HOLD, ProjectStatus.ARCHIVED},
    ProjectStatus.ACTIVE: {
        ProjectStatus.ON_HOLD,
        ProjectStatus.COMPLETED,
        ProjectStatus.ARCHIVED,
    },
    ProjectStatus.ON_HOLD: {ProjectStatus.ACTIVE, ProjectStatus.ARCHIVED},
    ProjectStatus.COMPLETED: {ProjectStatus.ARCHIVED},
    ProjectStatus.ARCHIVED: set(),
}


def _to_project_out(project: Project, role: ProjectRole) -> ProjectOut:
    return ProjectOut(
        id=project.id,
        owner_id=project.owner_id,
        organization_id=project.organization_id,
        name=project.name,
        project_type=project.project_type,
        status=project.status,
        currency=project.currency,
        total_budget=project.total_budget,
        start_date=project.start_date,
        target_end_date=project.target_end_date,
        location=(
            ProjectLocationOut.model_validate(project.location) if project.location else None
        ),
        current_user_role=role,
        created_at=project.created_at,
        updated_at=project.updated_at,
    )


@router.post(
    "",
    response_model=ProjectOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a construction project",
)
def create_project(
    payload: ProjectCreateRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> ProjectOut:
    """Create a personal or organization project, optional location, and initial budget."""
    if payload.organization_id is not None:
        require_org_access(
            payload.organization_id,
            current_user,
            db,
            allowed_roles=[OrgRole.OWNER, OrgRole.ADMIN, OrgRole.MEMBER],
        )

    if (
        payload.start_date is not None
        and payload.target_end_date is not None
        and payload.target_end_date < payload.start_date
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Tanggal selesai tidak boleh lebih awal dari tanggal mulai.",
        )

    project = Project(
        owner_id=current_user.id,
        organization_id=payload.organization_id,
        name=payload.name.strip(),
        project_type=payload.project_type.strip(),
        status=ProjectStatus.DRAFT,
        currency=payload.currency.upper(),
        total_budget=payload.total_budget,
        start_date=payload.start_date,
        target_end_date=payload.target_end_date,
    )
    db.add(project)
    db.flush()

    db.add(
        ProjectMember(
            project_id=project.id,
            user_id=current_user.id,
            role=ProjectRole.OWNER,
        )
    )

    if payload.location is not None:
        db.add(
            ProjectLocation(
                project_id=project.id,
                address=payload.location.address.strip(),
                city=payload.location.city,
                province=payload.location.province,
                country=payload.location.country,
                latitude=payload.location.latitude,
                longitude=payload.location.longitude,
                source=payload.location.source,
                captured_at=datetime.now(UTC),
            )
        )

    db.add(
        Budget(
            project_id=project.id,
            name="Project Baseline",
            currency=project.currency,
            total_baseline=payload.total_budget or Decimal("0"),
        )
    )

    db.commit()
    loaded = db.scalar(
        select(Project).options(selectinload(Project.location)).where(Project.id == project.id)
    )
    assert loaded is not None
    return _to_project_out(loaded, ProjectRole.OWNER)


@router.get(
    "",
    response_model=list[ProjectOut],
    summary="List projects accessible to the authenticated user",
)
def list_projects(
    current_user: CurrentUser,
    db: DbSession,
    organization_id: Annotated[uuid.UUID | None, Query()] = None,
    project_status: Annotated[ProjectStatus | None, Query(alias="status")] = None,
) -> list[ProjectOut]:
    """List projects owned by, shared with, or belonging to the user's organizations."""
    org_ids_subq = select(OrganizationMember.organization_id).where(
        OrganizationMember.user_id == current_user.id
    )
    member_proj_subq = select(ProjectMember.project_id).where(
        ProjectMember.user_id == current_user.id
    )

    stmt = (
        select(Project)
        .options(selectinload(Project.location))
        .where(
            or_(
                Project.owner_id == current_user.id,
                Project.id.in_(member_proj_subq),
                Project.organization_id.in_(org_ids_subq),
            )
        )
        .order_by(Project.created_at.desc())
    )
    if organization_id is not None:
        stmt = stmt.where(Project.organization_id == organization_id)
    if project_status is not None:
        stmt = stmt.where(Project.status == project_status)

    projects = db.scalars(stmt).all()
    results: list[ProjectOut] = []
    for proj in projects:
        _, role = require_project_access(proj.id, current_user, db)
        results.append(_to_project_out(proj, role))
    return results


@router.get(
    "/{project_id}",
    response_model=ProjectOut,
    summary="Get project details",
)
def get_project(
    project_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> ProjectOut:
    """Retrieve a single project if the user has read access."""
    _, role = require_project_access(project_id, current_user, db)
    project = db.scalar(
        select(Project).options(selectinload(Project.location)).where(Project.id == project_id)
    )
    assert project is not None
    return _to_project_out(project, role)


@router.patch(
    "/{project_id}",
    response_model=ProjectOut,
    summary="Update project profile or status",
)
def update_project(
    project_id: uuid.UUID,
    payload: ProjectUpdateRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> ProjectOut:
    """Update project metadata or transition status (OWNER or PROJECT_MANAGER)."""
    project, role = require_project_access(
        project_id,
        current_user,
        db,
        allowed_roles=[ProjectRole.OWNER, ProjectRole.PROJECT_MANAGER],
    )

    if payload.status is not None and payload.status != project.status:
        allowed_next = _ALLOWED_STATUS_TRANSITIONS[project.status]
        if payload.status not in allowed_next:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Cannot transition project status from {project.status} "
                    f"to {payload.status}."
                ),
            )
        project.status = payload.status

    if payload.name is not None:
        project.name = payload.name.strip()
    if payload.project_type is not None:
        project.project_type = payload.project_type.strip()
    if payload.total_budget is not None:
        project.total_budget = payload.total_budget
    if payload.start_date is not None:
        project.start_date = payload.start_date
    if payload.target_end_date is not None:
        project.target_end_date = payload.target_end_date

    if (
        project.start_date is not None
        and project.target_end_date is not None
        and project.target_end_date < project.start_date
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Tanggal selesai tidak boleh lebih awal dari tanggal mulai.",
        )

    db.commit()
    loaded = db.scalar(
        select(Project).options(selectinload(Project.location)).where(Project.id == project_id)
    )
    assert loaded is not None
    return _to_project_out(loaded, role)


@router.get(
    "/{project_id}/summary",
    response_model=ProjectSummaryOut,
    summary="Get project cost and risk summary",
)
def get_project_summary(
    project_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> ProjectSummaryOut:
    """Return aggregated budget, committed/actual spend, requirements, alerts, and approvals."""
    project, _ = require_project_access(project_id, current_user, db)
    budget = db.scalar(select(Budget).where(Budget.project_id == project_id))

    baseline_amount = Decimal("0")
    committed_amount = Decimal("0")
    actual_amount = Decimal("0")
    if budget is not None:
        sums = db.execute(
            select(
                func.coalesce(func.sum(BudgetItem.baseline_amount), 0),
                func.coalesce(func.sum(BudgetItem.committed_amount), 0),
                func.coalesce(func.sum(BudgetItem.actual_amount), 0),
            ).where(BudgetItem.budget_id == budget.id)
        ).one()
        item_baseline = Decimal(str(sums[0]))
        committed_amount = Decimal(str(sums[1]))
        actual_amount = Decimal(str(sums[2]))
        baseline_amount = item_baseline if item_baseline > 0 else budget.total_baseline

    total_budget = project.total_budget if project.total_budget is not None else baseline_amount
    forecast_amount = committed_amount + actual_amount
    remaining_budget = baseline_amount - forecast_amount
    variance_amount = forecast_amount - baseline_amount

    req_count = db.scalar(
        select(func.count(MaterialRequirement.id)).where(
            MaterialRequirement.project_id == project_id
        )
    )
    alert_count = db.scalar(
        select(func.count(RiskAlert.id)).where(
            RiskAlert.project_id == project_id,
            RiskAlert.status.in_(
                [
                    RiskAlertStatus.OPEN,
                    RiskAlertStatus.ACKNOWLEDGED,
                    RiskAlertStatus.INVESTIGATING,
                    RiskAlertStatus.ACTION_PENDING,
                ]
            ),
        )
    )
    approval_count = db.scalar(
        select(func.count(Approval.id)).where(
            Approval.project_id == project_id,
            Approval.status == ApprovalStatus.PENDING,
        )
    )

    return ProjectSummaryOut(
        project_id=project.id,
        name=project.name,
        status=project.status,
        currency=project.currency,
        total_budget=total_budget,
        baseline_amount=baseline_amount,
        committed_amount=committed_amount,
        actual_amount=actual_amount,
        remaining_budget=remaining_budget,
        forecast_amount=forecast_amount,
        variance_amount=variance_amount,
        material_requirements_count=int(req_count or 0),
        open_risk_alerts_count=int(alert_count or 0),
        pending_approvals_count=int(approval_count or 0),
    )


@router.get(
    "/{project_id}/members",
    response_model=list[ProjectMemberOut],
    summary="List members of a project",
)
def list_project_members(
    project_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> list[ProjectMemberOut]:
    """List users assigned to the project."""
    require_project_access(project_id, current_user, db)
    rows = db.execute(
        select(ProjectMember, User)
        .join(User, User.id == ProjectMember.user_id)
        .where(ProjectMember.project_id == project_id)
        .order_by(ProjectMember.created_at.asc())
    ).all()
    return [
        ProjectMemberOut(
            id=member.id,
            user_id=user.id,
            email=user.email,
            full_name=user.full_name,
            role=member.role,
            created_at=member.created_at,
        )
        for member, user in rows
    ]


@router.post(
    "/{project_id}/members",
    response_model=ProjectMemberOut,
    status_code=status.HTTP_201_CREATED,
    summary="Add or update a project member role",
)
def upsert_project_member(
    project_id: uuid.UUID,
    payload: ProjectMemberUpsertRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> ProjectMemberOut:
    """Assign a user to a project with a specific role (OWNER only)."""
    project, _ = require_project_access(
        project_id,
        current_user,
        db,
        allowed_roles=[ProjectRole.OWNER],
    )
    target_user = db.scalar(select(User).where(User.email == payload.email.strip().lower()))
    if target_user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Target user email not found.",
        )
    if target_user.id == project.owner_id and payload.role != ProjectRole.OWNER:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot downgrade the project owner's role.",
        )

    member = db.scalar(
        select(ProjectMember).where(
            ProjectMember.project_id == project_id,
            ProjectMember.user_id == target_user.id,
        )
    )
    if member is None:
        member = ProjectMember(
            project_id=project_id,
            user_id=target_user.id,
            role=payload.role,
        )
        db.add(member)
    else:
        member.role = payload.role

    db.commit()
    db.refresh(member)
    return ProjectMemberOut(
        id=member.id,
        user_id=target_user.id,
        email=target_user.email,
        full_name=target_user.full_name,
        role=member.role,
        created_at=member.created_at,
    )


@router.delete(
    "/{project_id}/members/{user_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a member from a project",
)
def remove_project_member(
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> None:
    """Remove a project member (OWNER only; cannot remove the project owner)."""
    project, _ = require_project_access(
        project_id,
        current_user,
        db,
        allowed_roles=[ProjectRole.OWNER],
    )
    if user_id == project.owner_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot remove the project owner.",
        )
    member = db.scalar(
        select(ProjectMember).where(
            ProjectMember.project_id == project_id,
            ProjectMember.user_id == user_id,
        )
    )
    if member is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project member not found.",
        )
    db.delete(member)
    db.commit()
