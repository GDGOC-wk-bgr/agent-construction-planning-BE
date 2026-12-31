import uuid
from decimal import Decimal

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, DbSession, require_project_access
from app.models.enums import ProjectRole, TransactionType
from app.models.procurement import ActualTransaction, Budget, BudgetItem
from app.schemas.budget import (
    BudgetItemCreateRequest,
    BudgetItemOut,
    BudgetOverviewOut,
    TransactionCreateRequest,
    TransactionOut,
)

router = APIRouter(prefix="/projects/{project_id}", tags=["Budget & Procurement (FR-12)"])

_WRITE_ROLES = [ProjectRole.OWNER, ProjectRole.PROJECT_MANAGER, ProjectRole.PROCUREMENT_STAFF]


def _to_budget_item_out(item: BudgetItem) -> BudgetItemOut:
    forecast = item.committed_amount + item.actual_amount
    return BudgetItemOut(
        id=item.id,
        budget_id=item.budget_id,
        material_requirement_id=item.material_requirement_id,
        category=item.category,
        item_name=item.item_name,
        baseline_amount=item.baseline_amount,
        committed_amount=item.committed_amount,
        actual_amount=item.actual_amount,
        remaining_amount=item.baseline_amount - forecast,
        variance_amount=forecast - item.baseline_amount,
        currency=item.currency,
    )


def _get_or_create_budget(db: Session, project_id: uuid.UUID, currency: str) -> Budget:
    budget = db.scalar(select(Budget).where(Budget.project_id == project_id))
    if budget is None:
        budget = Budget(project_id=project_id, name="Project Baseline", currency=currency)
        db.add(budget)
        db.flush()
    return budget


@router.get(
    "/budget",
    response_model=BudgetOverviewOut,
    summary="Get project budget baseline, commitments, actuals, and variance",
)
def get_project_budget(
    project_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> BudgetOverviewOut:
    """Return budget overview and per-item reconciliation without double-counting."""
    project, _ = require_project_access(project_id, current_user, db)
    budget = _get_or_create_budget(db, project_id, project.currency)
    items = db.scalars(
        select(BudgetItem)
        .where(BudgetItem.budget_id == budget.id)
        .order_by(BudgetItem.created_at.asc())
    ).all()

    item_outs = [_to_budget_item_out(item) for item in items]
    item_baseline_sum = sum((i.baseline_amount for i in items), Decimal("0"))
    total_baseline = item_baseline_sum if item_baseline_sum > 0 else budget.total_baseline
    total_committed = sum((i.committed_amount for i in items), Decimal("0"))
    total_actual = sum((i.actual_amount for i in items), Decimal("0"))
    forecast_total = total_committed + total_actual

    return BudgetOverviewOut(
        budget_id=budget.id,
        project_id=project_id,
        name=budget.name,
        currency=budget.currency,
        total_baseline=total_baseline,
        total_committed=total_committed,
        total_actual=total_actual,
        remaining_budget=total_baseline - forecast_total,
        forecast_total=forecast_total,
        variance_total=forecast_total - total_baseline,
        warning_threshold_pct=budget.warning_threshold_pct,
        critical_threshold_pct=budget.critical_threshold_pct,
        items=item_outs,
    )


@router.post(
    "/budget/items",
    response_model=BudgetItemOut,
    status_code=status.HTTP_201_CREATED,
    summary="Add a baseline budget item",
)
def create_budget_item(
    project_id: uuid.UUID,
    payload: BudgetItemCreateRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> BudgetItemOut:
    """Create a budget line item and update project baseline total."""
    project, _ = require_project_access(
        project_id, current_user, db, allowed_roles=_WRITE_ROLES
    )
    budget = _get_or_create_budget(db, project_id, project.currency)

    item = BudgetItem(
        budget_id=budget.id,
        material_requirement_id=payload.material_requirement_id,
        category=payload.category.strip(),
        item_name=payload.item_name.strip(),
        baseline_amount=payload.baseline_amount,
        currency=payload.currency.upper(),
    )
    db.add(item)
    db.flush()

    all_items = db.scalars(select(BudgetItem).where(BudgetItem.budget_id == budget.id)).all()
    budget.total_baseline = sum((i.baseline_amount for i in all_items), Decimal("0"))

    db.commit()
    db.refresh(item)
    return _to_budget_item_out(item)


@router.get(
    "/transactions",
    response_model=list[TransactionOut],
    summary="List purchase and commitment transactions for a project",
)
def list_transactions(
    project_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> list[TransactionOut]:
    """List recorded commitment and actual transactions in descending chronological order."""
    require_project_access(project_id, current_user, db)
    rows = db.scalars(
        select(ActualTransaction)
        .where(ActualTransaction.project_id == project_id)
        .order_by(ActualTransaction.recorded_at.desc())
    ).all()
    return [TransactionOut.model_validate(row) for row in rows]


@router.post(
    "/transactions",
    response_model=TransactionOut,
    status_code=status.HTTP_201_CREATED,
    summary="Record a commitment or actual purchase transaction",
)
def record_transaction(
    project_id: uuid.UUID,
    payload: TransactionCreateRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> TransactionOut:
    """Reconcile a commitment or actual purchase atomically without double-counting."""
    require_project_access(project_id, current_user, db, allowed_roles=_WRITE_ROLES)

    existing = db.scalar(
        select(ActualTransaction).where(
            ActualTransaction.idempotency_key == payload.idempotency_key
        )
    )
    if existing is not None:
        return TransactionOut.model_validate(existing)

    budget = db.scalar(select(Budget).where(Budget.project_id == project_id))
    if budget is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project budget not found.",
        )

    item = db.scalar(
        select(BudgetItem)
        .where(
            BudgetItem.id == payload.budget_item_id,
            BudgetItem.budget_id == budget.id,
        )
        .with_for_update()
    )
    if item is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Budget item not found for this project.",
        )

    if payload.transaction_type == TransactionType.COMMITTED:
        item.committed_amount += payload.amount
    elif payload.transaction_type == TransactionType.ACTUAL:
        item.actual_amount += payload.amount
        if payload.convert_from_committed:
            item.committed_amount = max(Decimal("0"), item.committed_amount - payload.amount)
    elif payload.transaction_type == TransactionType.ADJUSTMENT:
        item.actual_amount += payload.amount

    tx = ActualTransaction(
        project_id=project_id,
        budget_item_id=item.id,
        purchase_order_id=payload.purchase_order_id,
        transaction_type=payload.transaction_type,
        amount=payload.amount,
        currency=payload.currency.upper(),
        original_amount=payload.original_amount,
        original_currency=(
            payload.original_currency.upper() if payload.original_currency else None
        ),
        reference_no=payload.reference_no,
        idempotency_key=payload.idempotency_key,
        recorded_by=current_user.id,
    )
    db.add(tx)
    db.commit()
    db.refresh(tx)
    return TransactionOut.model_validate(tx)
