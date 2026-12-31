from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from app.core.deps import CurrentUser, DbSession
from app.core.security import create_access_token, hash_password, verify_password
from app.models.identity import Organization, OrganizationMember, User
from app.schemas.auth import (
    LoginRequest,
    RegisterRequest,
    TokenResponse,
    UserOut,
    UserProfileOut,
    WorkspaceOut,
)

router = APIRouter(prefix="/auth", tags=["Auth & Profile (FR-01)"])


@router.post(
    "/register",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new TenderMate user",
)
def register(payload: RegisterRequest, db: DbSession) -> TokenResponse:
    """Create a user account (Homeowner or Contractor) and return a Bearer JWT."""
    normalized_email = payload.email.strip().lower()
    existing = db.scalar(select(User).where(User.email == normalized_email))
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email is already registered.",
        )

    user = User(
        email=normalized_email,
        full_name=payload.full_name.strip(),
        password_hash=hash_password(payload.password),
        persona=payload.persona,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    token = create_access_token(user.id, user.email)
    return TokenResponse(access_token=token, user=UserOut.model_validate(user))


@router.post(
    "/login",
    response_model=TokenResponse,
    summary="Authenticate user and issue JWT token",
)
def login(payload: LoginRequest, db: DbSession) -> TokenResponse:
    """Verify email and password and return a signed Bearer access token."""
    normalized_email = payload.email.strip().lower()
    user = db.scalar(select(User).where(User.email == normalized_email))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is inactive.",
        )

    token = create_access_token(user.id, user.email)
    return TokenResponse(access_token=token, user=UserOut.model_validate(user))


@router.get(
    "/me",
    response_model=UserProfileOut,
    summary="Get current authenticated user profile and workspaces",
)
def get_me(
    current_user: CurrentUser,
    db: DbSession,
) -> UserProfileOut:
    """Return the authenticated user's profile and accessible organization workspaces."""
    rows = db.execute(
        select(Organization, OrganizationMember.role)
        .join(OrganizationMember, OrganizationMember.organization_id == Organization.id)
        .where(OrganizationMember.user_id == current_user.id)
        .order_by(Organization.created_at.desc())
    ).all()

    workspaces = [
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
    return UserProfileOut(user=UserOut.model_validate(current_user), workspaces=workspaces)
