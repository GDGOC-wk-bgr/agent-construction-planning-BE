from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware

from app.api import (
    agent,
    approvals,
    audit,
    auth,
    budget,
    catalog,
    evaluations,
    geo,
    health,
    materials,
    monitoring,
    projects,
    quotations,
    reports,
    suppliers,
    workspaces,
)
from app.config import Settings
from app.core.exceptions import validation_exception_handler


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings or Settings()
    api = FastAPI(
        title=config.app_name,
        version="0.1.0",
        description=(
            "TenderMate Backend API — Construction Procurement, Material Intelligence, "
            "Budget Monitoring, and Human-in-the-Loop Agent Workflow."
        ),
    )
    api.add_exception_handler(RequestValidationError, validation_exception_handler)
    api.add_middleware(
        CORSMiddleware,
        allow_origins=config.cors_origins,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )
    api.include_router(health.router, prefix="/api/v1")
    api.include_router(auth.router, prefix="/api/v1")
    api.include_router(workspaces.router, prefix="/api/v1")
    api.include_router(projects.router, prefix="/api/v1")
    api.include_router(materials.router, prefix="/api/v1")
    api.include_router(budget.router, prefix="/api/v1")
    api.include_router(geo.router, prefix="/api/v1")
    api.include_router(catalog.router, prefix="/api/v1")
    api.include_router(evaluations.router, prefix="/api/v1")
    api.include_router(approvals.router, prefix="/api/v1")
    api.include_router(audit.router, prefix="/api/v1")
    api.include_router(reports.router, prefix="/api/v1")
    api.include_router(suppliers.router, prefix="/api/v1")
    api.include_router(quotations.router, prefix="/api/v1")
    api.include_router(monitoring.router, prefix="/api/v1")
    api.include_router(agent.router, prefix="/api/v1")
    return api


app = create_app()
