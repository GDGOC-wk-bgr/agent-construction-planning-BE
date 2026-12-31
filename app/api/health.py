from typing import Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError

from app.db.session import check_db_connection

router = APIRouter(tags=["Health"])


class HealthResponse(BaseModel):
    status: Literal["ok"]


class DatabaseHealthResponse(BaseModel):
    status: Literal["ok"]
    database: Literal["connected"]


@router.get("/health")
async def health() -> HealthResponse:
    """Check that the API process is responding."""
    return HealthResponse(status="ok")


@router.get("/health/db")
def health_db() -> DatabaseHealthResponse:
    """Check that the PostgreSQL database is reachable."""
    try:
        check_db_connection()
    except SQLAlchemyError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Database connection failed: {exc.__class__.__name__}",
        ) from exc
    return DatabaseHealthResponse(status="ok", database="connected")
