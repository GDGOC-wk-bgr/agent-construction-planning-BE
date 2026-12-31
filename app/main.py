from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import (
    agent,
    comparisons,
    health,
    integrations,
    monitoring,
    notifications,
    quotations,
    suppliers,
)
from app.config import Settings
from app.repositories.monitoring import InMemoryMonitoringRepository
from app.repositories.quotation import InMemoryQuotationRepository
from app.repositories.supplier import InMemorySupplierRepository
from app.services.agent import AgentService
from app.services.comparison import ComparisonService
from app.services.integrations import IntegrationService
from app.services.monitoring import MonitoringService
from app.services.notification import NotificationService
from app.services.quotation import QuotationService
from app.services.supplier import SupplierService


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings or Settings()
    api = FastAPI(title=config.app_name, version="0.1.0")
    supplier_repository = InMemorySupplierRepository()
    quotation_repository = InMemoryQuotationRepository()
    monitoring_repository = InMemoryMonitoringRepository()
    api.state.supplier_service = SupplierService(supplier_repository)
    api.state.quotation_service = QuotationService(quotation_repository, supplier_repository)
    api.state.comparison_service = ComparisonService(quotation_repository, supplier_repository)
    api.state.monitoring_service = MonitoringService(monitoring_repository)
    api.state.agent_service = AgentService(monitoring_repository)
    api.state.notification_service = NotificationService()
    api.state.integration_service = IntegrationService(supplier_repository)
    api.add_middleware(
        CORSMiddleware,
        allow_origins=config.cors_origins,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-User-Role"],
    )
    api.include_router(health.router, prefix="/api/v1")
    api.include_router(suppliers.router, prefix="/api/v1")
    api.include_router(quotations.router, prefix="/api/v1")
    api.include_router(comparisons.router, prefix="/api/v1")
    api.include_router(monitoring.router, prefix="/api/v1")
    api.include_router(agent.router, prefix="/api/v1")
    api.include_router(notifications.router, prefix="/api/v1")
    api.include_router(integrations.router, prefix="/api/v1")
    return api


app = create_app()
