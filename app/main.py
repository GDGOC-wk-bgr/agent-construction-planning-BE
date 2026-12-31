from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import health, suppliers
from app.config import Settings
from app.repositories.supplier import InMemorySupplierRepository
from app.services.supplier import SupplierService


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings or Settings()
    api = FastAPI(title=config.app_name, version="0.1.0")
    api.state.supplier_service = SupplierService(InMemorySupplierRepository())
    api.add_middleware(
        CORSMiddleware,
        allow_origins=config.cors_origins,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-User-Role"],
    )
    api.include_router(health.router, prefix="/api/v1")
    api.include_router(suppliers.router, prefix="/api/v1")
    return api


app = create_app()
