from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from app.core.deps import CurrentUser, DbSession
from app.core.security import create_access_token, hash_password, verify_password
from app.models.identity import Organization, OrganizationMember, User
from app.schemas.auth import (
    LoginRequest,
    PasswordChangeRequest,
    ProfileUpdateRequest,
    RegisterRequest,
    TokenResponse,
    UserOut,
    UserProfileOut,
    WorkspaceOut,
)

router = APIRouter(prefix="/auth", tags=["Auth & Profile (FR-01)"])


def _issue_token(user: User) -> TokenResponse:
    token = create_access_token(user.id, user.email, session_version=user.session_version)
    return TokenResponse(access_token=token, user=UserOut.model_validate(user))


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

    return _issue_token(user)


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

    return _issue_token(user)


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


@router.patch("/me", response_model=UserOut, summary="Update my display name")
def update_me(
    payload: ProfileUpdateRequest, current_user: CurrentUser, db: DbSession
) -> UserOut:
    current_user.full_name = payload.full_name
    db.commit()
    db.refresh(current_user)
    return UserOut.model_validate(current_user)


@router.post("/me/password", response_model=TokenResponse, summary="Change my password")
def change_password(
    payload: PasswordChangeRequest, current_user: CurrentUser, db: DbSession
) -> TokenResponse:
    """Rotate this account's sessions and return a fresh login to the current client."""
    version = current_user.session_version
    db.refresh(current_user, with_for_update=True)
    if current_user.session_version != version or not current_user.is_active:
        raise HTTPException(
            status_code=401, detail="Sesi telah berakhir. Silakan masuk kembali."
        )
    current = payload.current_password.get_secret_value()
    new = payload.new_password.get_secret_value()
    if not verify_password(current, current_user.password_hash):
        raise HTTPException(status_code=400, detail="Kata sandi saat ini salah.")
    if new == current or not new.strip():
        raise HTTPException(status_code=400, detail="Gunakan kata sandi baru yang berbeda.")

    current_user.password_hash = hash_password(new)
    current_user.session_version += 1
    response = _issue_token(current_user)
    db.commit()
    return response
