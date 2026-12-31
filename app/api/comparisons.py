from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.schemas.comparison import SupplierComparisonRequest, SupplierComparisonResponse
from app.services.comparison import ComparisonService

router = APIRouter(prefix="/comparisons", tags=["Comparisons"])


def get_comparison_service(request: Request) -> ComparisonService:
    return request.app.state.comparison_service


ServiceDep = Annotated[ComparisonService, Depends(get_comparison_service)]


@router.post("/suppliers", response_model=SupplierComparisonResponse)
async def compare_suppliers(
    payload: SupplierComparisonRequest,
    service: ServiceDep,
) -> SupplierComparisonResponse:
    """Compare supplier quotations using hard constraints and BR-03 total landed cost."""
    return service.compare_suppliers(payload)
