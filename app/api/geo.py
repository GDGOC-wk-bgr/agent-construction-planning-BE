import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, status
from sqlalchemy import select

from app.core.deps import CurrentUser, DbSession, require_project_access
from app.models.agent import AuditLog
from app.models.enums import ProjectRole
from app.models.project import GeographicProfile, ProjectLocation
from app.schemas.geo import GeographicProfileOut, GeoOverviewOut, GeoProfileCreateRequest
from app.schemas.projects import ProjectLocationInput, ProjectLocationOut

router = APIRouter(prefix="/projects/{project_id}/geo", tags=["Geo Profile (FR-03)"])

_WRITE_ROLES = [ProjectRole.OWNER, ProjectRole.PROJECT_MANAGER, ProjectRole.PROCUREMENT_STAFF]

_EXPECTED_GEO_ATTRIBUTES = (
    "elevation_mdpl",
    "climate_zone",
    "annual_rainfall_mm",
    "relative_humidity_pct",
    "avg_temperature_c",
    "salinity_risk",
    "flood_risk",
    "soil_condition",
)


def _compute_missing_attributes(attributes: dict | None) -> list[str]:
    if not attributes:
        return list(_EXPECTED_GEO_ATTRIBUTES)
    return [key for key in _EXPECTED_GEO_ATTRIBUTES if attributes.get(key) is None]


def _to_profile_out(profile: GeographicProfile) -> GeographicProfileOut:
    return GeographicProfileOut(
        id=profile.id,
        project_id=profile.project_id,
        attributes=profile.attributes,
        provider=profile.provider,
        trust_label=profile.trust_label,
        confidence=profile.confidence,
        retrieved_at=profile.retrieved_at,
        fresh_until=profile.fresh_until,
        is_manual_override=profile.is_manual_override,
        missing_attributes=_compute_missing_attributes(profile.attributes),
        created_at=profile.created_at,
    )


@router.get(
    "",
    response_model=GeoOverviewOut,
    summary="Get project location and latest geographic profile",
)
def get_project_geo(
    project_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> GeoOverviewOut:
    """Return location, latest geo profile, and explicitly missing attributes."""
    require_project_access(project_id, current_user, db)
    location = db.scalar(
        select(ProjectLocation).where(ProjectLocation.project_id == project_id)
    )
    profile = db.scalar(
        select(GeographicProfile)
        .where(GeographicProfile.project_id == project_id)
        .order_by(GeographicProfile.created_at.desc())
        .limit(1)
    )
    missing = _compute_missing_attributes(profile.attributes if profile else None)
    return GeoOverviewOut(
        project_id=project_id,
        location=ProjectLocationOut.model_validate(location) if location else None,
        profile=_to_profile_out(profile) if profile else None,
        missing_attributes=missing,
    )


@router.put(
    "/location",
    response_model=ProjectLocationOut,
    summary="Create or update project address and coordinates",
)
def upsert_project_location(
    project_id: uuid.UUID,
    payload: ProjectLocationInput,
    current_user: CurrentUser,
    db: DbSession,
) -> ProjectLocationOut:
    """Save or manually correct project address and coordinates with source and timestamp."""
    require_project_access(project_id, current_user, db, allowed_roles=_WRITE_ROLES)
    location = db.scalar(
        select(ProjectLocation).where(ProjectLocation.project_id == project_id)
    )
    now = datetime.now(UTC)

    if location is None:
        location = ProjectLocation(
            project_id=project_id,
            address=payload.address.strip(),
            city=payload.city,
            province=payload.province,
            country=payload.country,
            latitude=payload.latitude,
            longitude=payload.longitude,
            source=payload.source,
            captured_at=now,
        )
        db.add(location)
    else:
        location.address = payload.address.strip()
        location.city = payload.city
        location.province = payload.province
        location.country = payload.country
        location.latitude = payload.latitude
        location.longitude = payload.longitude
        location.source = payload.source
        location.captured_at = now

    db.add(
        AuditLog(
            project_id=project_id,
            actor_id=current_user.id,
            actor_type="USER",
            trigger="USER_ACTION",
            entity_type="project_location",
            entity_id=str(project_id),
            action="GEO_LOCATION_UPDATED",
            outcome="SUCCEEDED",
            details={"source": payload.source, "city": payload.city},
        )
    )
    db.commit()
    db.refresh(location)
    return ProjectLocationOut.model_validate(location)


@router.post(
    "/profile",
    response_model=GeographicProfileOut,
    status_code=status.HTTP_201_CREATED,
    summary="Record or manually override geographic profile attributes",
)
def create_geo_profile(
    project_id: uuid.UUID,
    payload: GeoProfileCreateRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> GeographicProfileOut:
    """Store geo attributes with provider, confidence, and timestamp; keep unknowns empty."""
    require_project_access(project_id, current_user, db, allowed_roles=_WRITE_ROLES)
    now = datetime.now(UTC)
    profile = GeographicProfile(
        project_id=project_id,
        attributes=payload.attributes,
        provider=payload.provider.strip(),
        trust_label=payload.trust_label,
        confidence=payload.confidence,
        retrieved_at=now,
        fresh_until=payload.fresh_until,
        is_manual_override=payload.is_manual_override,
    )
    db.add(profile)
    db.flush()

    db.add(
        AuditLog(
            project_id=project_id,
            actor_id=current_user.id,
            actor_type="USER",
            trigger="USER_ACTION",
            entity_type="geographic_profile",
            entity_id=str(profile.id),
            action="GEO_PROFILE_RECORDED",
            outcome="SUCCEEDED",
            details={
                "provider": profile.provider,
                "is_manual_override": profile.is_manual_override,
            },
        )
    )
    db.commit()
    db.refresh(profile)
    return _to_profile_out(profile)
