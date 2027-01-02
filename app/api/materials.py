import csv
import io
import json
import uuid
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, HTTPException, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, DbSession, require_project_access
from app.models.agent import AuditLog
from app.models.enums import ProjectRole, TrustLabel
from app.models.material import Material, MaterialRequirement
from app.models.procurement import Budget, BudgetItem
from app.schemas.materials import (
    MaterialRequirementCreate,
    MaterialRequirementOut,
    MaterialRequirementUpdate,
    RabConfirmRequest,
    RabConfirmResponse,
    RabNormalizedRow,
    RabPreviewJsonRequest,
    RabPreviewResponse,
    RabRowError,
)

router = APIRouter(prefix="/projects/{project_id}", tags=["Materials & RAB (FR-04, FR-05)"])

_WRITE_ROLES = [ProjectRole.OWNER, ProjectRole.PROJECT_MANAGER, ProjectRole.PROCUREMENT_STAFF]

_DEFAULT_ALIASES: dict[str, str] = {
    "nama": "name",
    "nama_material": "name",
    "material": "name",
    "name": "name",
    "kategori": "category",
    "category": "category",
    "fungsi": "function_purpose",
    "pekerjaan": "function_purpose",
    "function_purpose": "function_purpose",
    "jumlah": "quantity",
    "qty": "quantity",
    "volume": "quantity",
    "quantity": "quantity",
    "satuan": "unit",
    "unit": "unit",
    "harga_satuan": "estimated_unit_price",
    "harga": "estimated_unit_price",
    "estimated_unit_price": "estimated_unit_price",
    "spesifikasi": "required_specs",
    "required_specs": "required_specs",
    "tenggat": "required_date",
    "required_date": "required_date",
    "bukti": "evidence_notes",
    "evidence_notes": "evidence_notes",
}


def _to_requirement_out(req: MaterialRequirement) -> MaterialRequirementOut:
    total_est = (
        req.quantity * req.estimated_unit_price
        if req.estimated_unit_price is not None
        else None
    )
    return MaterialRequirementOut(
        id=req.id,
        project_id=req.project_id,
        material_id=req.material_id,
        name=req.name,
        category=req.category,
        function_purpose=req.function_purpose,
        quantity=req.quantity,
        unit=req.unit,
        original_quantity=req.original_quantity,
        original_unit=req.original_unit,
        estimated_unit_price=req.estimated_unit_price,
        total_estimate=total_est,
        required_specs=req.required_specs,
        constraints=req.constraints,
        required_date=req.required_date,
        evidence_notes=req.evidence_notes,
        trust_label=req.trust_label,
        data_version=req.data_version,
        created_at=req.created_at,
        updated_at=req.updated_at,
    )


def _sync_budget_item_for_requirement(
    db: Session,
    project_id: uuid.UUID,
    req: MaterialRequirement,
) -> None:
    """Create or update a BudgetItem linked to a MaterialRequirement and recompute baseline."""
    if req.estimated_unit_price is None:
        return
    budget = db.scalar(select(Budget).where(Budget.project_id == project_id))
    if budget is None:
        budget = Budget(project_id=project_id, name="Project Baseline")
        db.add(budget)
        db.flush()

    baseline = req.quantity * req.estimated_unit_price
    item = db.scalar(select(BudgetItem).where(BudgetItem.material_requirement_id == req.id))
    if item is None:
        item = BudgetItem(
            budget_id=budget.id,
            material_requirement_id=req.id,
            category=req.category,
            item_name=req.name,
            baseline_amount=baseline,
            currency=budget.currency,
        )
        db.add(item)
    else:
        item.category = req.category
        item.item_name = req.name
        item.baseline_amount = baseline

    db.flush()
    total = db.scalar(
        select(func.coalesce(func.sum(BudgetItem.baseline_amount), 0)).where(
            BudgetItem.budget_id == budget.id
        )
    )
    budget.total_baseline = Decimal(str(total or 0))


def _validate_rab_rows(
    raw_rows: list[dict[str, Any]],
    column_mapping: dict[str, str],
) -> RabPreviewResponse:
    effective_map = dict(_DEFAULT_ALIASES)
    for src, dst in column_mapping.items():
        effective_map[src.strip().lower()] = dst.strip()

    valid_rows: list[RabNormalizedRow] = []
    errors: list[RabRowError] = []

    for idx, raw in enumerate(raw_rows, start=1):
        mapped: dict[str, Any] = {}
        for k, v in raw.items():
            canonical = effective_map.get(str(k).strip().lower(), str(k).strip())
            mapped[canonical] = v

        row_errors_before = len(errors)
        name = str(mapped.get("name") or "").strip()
        if not name:
            errors.append(
                RabRowError(row_number=idx, field="name", message="Name is required.")
            )

        category = str(mapped.get("category") or "").strip()
        if not category:
            errors.append(
                RabRowError(row_number=idx, field="category", message="Category is required.")
            )

        unit = str(mapped.get("unit") or "").strip()
        if not unit:
            errors.append(
                RabRowError(row_number=idx, field="unit", message="Unit is required.")
            )

        qty: Decimal | None = None
        raw_qty = mapped.get("quantity")
        try:
            qty = Decimal(str(raw_qty).strip())
            if qty <= 0:
                errors.append(
                    RabRowError(
                        row_number=idx,
                        field="quantity",
                        message="Quantity must be greater than 0.",
                    )
                )
        except (InvalidOperation, ValueError, TypeError):
            errors.append(
                RabRowError(
                    row_number=idx, field="quantity", message="Invalid numeric quantity."
                )
            )

        price: Decimal | None = None
        raw_price = mapped.get("estimated_unit_price")
        if raw_price is not None and str(raw_price).strip() != "":
            try:
                price = Decimal(str(raw_price).strip())
                if price < 0:
                    errors.append(
                        RabRowError(
                            row_number=idx,
                            field="estimated_unit_price",
                            message="Price cannot be negative.",
                        )
                    )
            except (InvalidOperation, ValueError):
                errors.append(
                    RabRowError(
                        row_number=idx,
                        field="estimated_unit_price",
                        message="Invalid numeric price.",
                    )
                )

        req_date: date | None = None
        raw_date = mapped.get("required_date")
        if raw_date is not None and str(raw_date).strip() != "":
            try:
                req_date = date.fromisoformat(str(raw_date).strip())
            except ValueError:
                errors.append(
                    RabRowError(
                        row_number=idx,
                        field="required_date",
                        message="Date must be YYYY-MM-DD.",
                    )
                )

        specs_val = mapped.get("required_specs")
        specs_dict: dict[str, Any] = {}
        if isinstance(specs_val, dict):
            specs_dict = specs_val
        elif specs_val is not None and str(specs_val).strip():
            specs_dict = {"summary": str(specs_val).strip()}

        if len(errors) == row_errors_before and qty is not None:
            valid_rows.append(
                RabNormalizedRow(
                    row_number=idx,
                    name=name,
                    category=category,
                    function_purpose=(
                        str(mapped["function_purpose"]).strip()
                        if mapped.get("function_purpose")
                        else None
                    ),
                    quantity=qty,
                    unit=unit,
                    estimated_unit_price=price,
                    required_specs=specs_dict,
                    required_date=req_date,
                    evidence_notes=(
                        str(mapped["evidence_notes"]).strip()
                        if mapped.get("evidence_notes")
                        else None
                    ),
                )
            )

    return RabPreviewResponse(
        total_rows=len(raw_rows),
        valid_count=len(valid_rows),
        error_count=len(errors),
        valid_rows=valid_rows,
        errors=errors,
    )


@router.get(
    "/materials",
    response_model=list[MaterialRequirementOut],
    summary="List material requirements for a project",
)
def list_material_requirements(
    project_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> list[MaterialRequirementOut]:
    """Return all material requirements for the project."""
    require_project_access(project_id, current_user, db)
    rows = db.scalars(
        select(MaterialRequirement)
        .where(MaterialRequirement.project_id == project_id)
        .order_by(MaterialRequirement.created_at.asc())
    ).all()
    return [_to_requirement_out(row) for row in rows]


@router.post(
    "/materials",
    response_model=MaterialRequirementOut,
    status_code=status.HTTP_201_CREATED,
    summary="Add a material requirement manually",
)
def create_material_requirement(
    project_id: uuid.UUID,
    payload: MaterialRequirementCreate,
    current_user: CurrentUser,
    db: DbSession,
) -> MaterialRequirementOut:
    """Create a material requirement and optionally link/update its budget item."""
    require_project_access(project_id, current_user, db, allowed_roles=_WRITE_ROLES)

    if payload.material_id is not None and db.get(Material, payload.material_id) is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Referenced catalog material not found.",
        )

    req = MaterialRequirement(
        project_id=project_id,
        material_id=payload.material_id,
        name=payload.name.strip(),
        category=payload.category.strip(),
        function_purpose=payload.function_purpose,
        quantity=payload.quantity,
        unit=payload.unit.strip(),
        original_quantity=payload.quantity,
        original_unit=payload.unit.strip(),
        estimated_unit_price=payload.estimated_unit_price,
        required_specs=payload.required_specs,
        constraints=payload.constraints,
        required_date=payload.required_date,
        evidence_notes=payload.evidence_notes,
        trust_label=TrustLabel.USER_PROVIDED,
    )
    db.add(req)
    db.flush()

    if payload.link_to_budget:
        _sync_budget_item_for_requirement(db, project_id, req)

    db.commit()
    db.refresh(req)
    return _to_requirement_out(req)


@router.patch(
    "/materials/{requirement_id}",
    response_model=MaterialRequirementOut,
    summary="Update a material requirement",
)
def update_material_requirement(
    project_id: uuid.UUID,
    requirement_id: uuid.UUID,
    payload: MaterialRequirementUpdate,
    current_user: CurrentUser,
    db: DbSession,
) -> MaterialRequirementOut:
    """Update fields on a material requirement and increment data_version."""
    require_project_access(project_id, current_user, db, allowed_roles=_WRITE_ROLES)
    req = db.scalar(
        select(MaterialRequirement).where(
            MaterialRequirement.id == requirement_id,
            MaterialRequirement.project_id == project_id,
        )
    )
    if req is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Material requirement not found.",
        )

    for field in (
        "name",
        "category",
        "function_purpose",
        "quantity",
        "unit",
        "estimated_unit_price",
        "required_specs",
        "constraints",
        "required_date",
        "evidence_notes",
    ):
        value = getattr(payload, field)
        if value is not None:
            setattr(req, field, value.strip() if isinstance(value, str) else value)

    req.data_version += 1
    _sync_budget_item_for_requirement(db, project_id, req)
    db.commit()
    db.refresh(req)
    return _to_requirement_out(req)


@router.delete(
    "/materials/{requirement_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a material requirement",
)
def delete_material_requirement(
    project_id: uuid.UUID,
    requirement_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> None:
    """Delete a material requirement from a project."""
    require_project_access(project_id, current_user, db, allowed_roles=_WRITE_ROLES)
    req = db.scalar(
        select(MaterialRequirement).where(
            MaterialRequirement.id == requirement_id,
            MaterialRequirement.project_id == project_id,
        )
    )
    if req is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Material requirement not found.",
        )
    db.delete(req)
    db.commit()


@router.post(
    "/rab/preview",
    response_model=RabPreviewResponse,
    summary="Validate RAB rows (JSON) without saving to database",
)
def preview_rab_json(
    project_id: uuid.UUID,
    payload: RabPreviewJsonRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> RabPreviewResponse:
    """Validate RAB template rows and column mapping, returning per-row errors."""
    require_project_access(project_id, current_user, db, allowed_roles=_WRITE_ROLES)
    return _validate_rab_rows(payload.rows, payload.column_mapping)


@router.post(
    "/rab/preview-csv",
    response_model=RabPreviewResponse,
    summary="Upload and validate a CSV RAB template without saving",
)
async def preview_rab_csv(
    project_id: uuid.UUID,
    file: Annotated[UploadFile, File(...)],
    current_user: CurrentUser,
    db: DbSession,
    column_mapping_json: Annotated[str, Form()] = "{}",
) -> RabPreviewResponse:
    """Parse a CSV RAB file, apply optional column mapping, and return per-row validation."""
    require_project_access(project_id, current_user, db, allowed_roles=_WRITE_ROLES)
    try:
        mapping = json.loads(column_mapping_json) if column_mapping_json else {}
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="column_mapping_json must be valid JSON.",
        ) from exc

    raw_bytes = await file.read()
    try:
        text_content = raw_bytes.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="CSV file must be UTF-8 encoded.",
        ) from exc

    reader = csv.DictReader(io.StringIO(text_content))
    rows = [dict(row) for row in reader]
    if not rows:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="File CSV tidak memiliki baris data.",
        )
    return _validate_rab_rows(rows, mapping)


@router.post(
    "/rab/confirm",
    response_model=RabConfirmResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Confirm and commit validated RAB rows without duplicates",
)
def confirm_rab_import(
    project_id: uuid.UUID,
    payload: RabConfirmRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> RabConfirmResponse:
    """Persist validated RAB rows atomically; repeated import_batch_key is idempotent."""
    require_project_access(project_id, current_user, db, allowed_roles=_WRITE_ROLES)

    existing_audit = db.scalar(
        select(AuditLog).where(
            AuditLog.project_id == project_id,
            AuditLog.action == "RAB_IMPORT_CONFIRMED",
            AuditLog.entity_id == payload.import_batch_key,
        )
    )
    if existing_audit is not None:
        return RabConfirmResponse(
            import_batch_key=payload.import_batch_key,
            created_count=0,
            skipped_duplicate=True,
            items=[],
        )

    created_items: list[MaterialRequirement] = []
    for row in payload.rows:
        req = MaterialRequirement(
            project_id=project_id,
            name=row.name,
            category=row.category,
            function_purpose=row.function_purpose,
            quantity=row.quantity,
            unit=row.unit,
            original_quantity=row.quantity,
            original_unit=row.unit,
            estimated_unit_price=row.estimated_unit_price,
            required_specs=row.required_specs,
            required_date=row.required_date,
            evidence_notes=row.evidence_notes,
            trust_label=TrustLabel.USER_PROVIDED,
        )
        db.add(req)
        db.flush()
        if payload.link_to_budget:
            _sync_budget_item_for_requirement(db, project_id, req)
        created_items.append(req)

    db.add(
        AuditLog(
            project_id=project_id,
            actor_id=current_user.id,
            actor_type="USER",
            trigger="USER_ACTION",
            entity_type="rab_import",
            entity_id=payload.import_batch_key,
            action="RAB_IMPORT_CONFIRMED",
            outcome="SUCCEEDED",
            details={"created_count": len(created_items)},
        )
    )
    db.commit()
    for item in created_items:
        db.refresh(item)

    return RabConfirmResponse(
        import_batch_key=payload.import_batch_key,
        created_count=len(created_items),
        skipped_duplicate=False,
        items=[_to_requirement_out(item) for item in created_items],
    )
