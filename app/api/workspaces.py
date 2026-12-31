import uuid

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from app.core.deps import CurrentUser, DbSession, require_org_access
from app.models.enums import OrgRole
from app.models.identity import Organization, OrganizationMember, User
from app.schemas.auth import (
    WorkspaceCreateRequest,
    WorkspaceMemberAddRequest,
    WorkspaceMemberOut,
    WorkspaceOut,
)

router = APIRouter(prefix="/workspaces", tags=["Workspaces (FR-01)"])


@router.post(
    "",
    response_model=WorkspaceOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a contractor organization workspace",
)
def create_workspace(
    payload: WorkspaceCreateRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> WorkspaceOut:
    """Create an organization workspace and assign the creator as OWNER."""
    existing = db.scalar(select(Organization).where(Organization.slug == payload.slug))
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Workspace slug already exists.",
        )

    org = Organization(
        name=payload.name.strip(),
        slug=payload.slug.strip(),
        owner_id=current_user.id,
    )
    db.add(org)
    db.flush()

    membership = OrganizationMember(
        organization_id=org.id,
        user_id=current_user.id,
        role=OrgRole.OWNER,
    )
    db.add(membership)
    db.commit()
    db.refresh(org)

    return WorkspaceOut(
        id=org.id,
        name=org.name,
        slug=org.slug,
        owner_id=org.owner_id,
        role=OrgRole.OWNER,
        created_at=org.created_at,
    )


@router.get(
    "",
    response_model=list[WorkspaceOut],
    summary="List organization workspaces for the current user",
)
def list_workspaces(
    current_user: CurrentUser,
    db: DbSession,
) -> list[WorkspaceOut]:
    """Return only organizations where the authenticated user is a member."""
    rows = db.execute(
        select(Organization, OrganizationMember.role)
        .join(OrganizationMember, OrganizationMember.organization_id == Organization.id)
        .where(OrganizationMember.user_id == current_user.id)
        .order_by(Organization.created_at.desc())
    ).all()

    return [
        WorkspaceOut(
            id=org.id,
            name=org.name,
            slug=org.slug,
            owner_id=org.owner_id,
            role=role,
            created_at=org.created_at,
        )
        for org, role in rows
    ]


@router.get(
    "/{org_id}/members",
    response_model=list[WorkspaceMemberOut],
    summary="List members of an organization workspace",
)
def list_workspace_members(
    org_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> list[WorkspaceMemberOut]:
    """List workspace members; restricted to members of that workspace."""
    require_org_access(org_id, current_user, db)
    rows = db.execute(
        select(OrganizationMember, User)
        .join(User, User.id == OrganizationMember.user_id)
        .where(OrganizationMember.organization_id == org_id)
        .order_by(OrganizationMember.created_at.asc())
    ).all()

    return [
        WorkspaceMemberOut(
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
    "/{org_id}/members",
    response_model=WorkspaceMemberOut,
    status_code=status.HTTP_201_CREATED,
    summary="Add a member to an organization workspace",
)
def add_workspace_member(
    org_id: uuid.UUID,
    payload: WorkspaceMemberAddRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> WorkspaceMemberOut:
    """Invite/add an existing user by email into the workspace (OWNER/ADMIN only)."""
    require_org_access(org_id, current_user, db, allowed_roles=[OrgRole.OWNER, OrgRole.ADMIN])
    target_user = db.scalar(select(User).where(User.email == payload.email.strip().lower()))
    if target_user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Target user email not found.",
        )

    existing = db.scalar(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == org_id,
            OrganizationMember.user_id == target_user.id,
        )
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="User is already a member of this workspace.",
        )

    member = OrganizationMember(
        organization_id=org_id,
        user_id=target_user.id,
        role=payload.role,
    )
    db.add(member)
    db.commit()
    db.refresh(member)

    return WorkspaceMemberOut(
        id=member.id,
        user_id=target_user.id,
        email=target_user.email,
        full_name=target_user.full_name,
        role=member.role,
        created_at=member.created_at,
    )
