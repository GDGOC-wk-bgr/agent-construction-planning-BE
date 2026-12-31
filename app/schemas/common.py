from enum import StrEnum


class TrustState(StrEnum):
    """Data source and trust labels per TenderMate BR-04 and BR-05."""

    VERIFIED = "verified"
    SUPPLIER_CLAIM = "supplier_claim"
    USER_PROVIDED = "user_provided"
    ESTIMATED = "estimated"
    UNKNOWN = "unknown"
    STALE = "stale"


class UserRole(StrEnum):
    """Shared homeowner and contractor workspace roles."""

    HOMEOWNER = "homeowner"
    CONTRACTOR_ADMIN = "contractor_admin"
    PROJECT_MANAGER = "project_manager"
    PROCUREMENT_STAFF = "procurement_staff"
    VIEWER = "viewer"


def can_manage_suppliers(role: UserRole) -> bool:
    """Return True when the role is allowed to create or modify suppliers."""
    return role != UserRole.VIEWER
