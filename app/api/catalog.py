import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.deps import CurrentUser, DbSession, require_project_access
from app.models.agent import Document
from app.models.enums import ProjectRole
from app.models.material import Material, MaterialTest
from app.schemas.catalog import (
    CatalogMaterialCreateRequest,
    CatalogMaterialOut,
    DocumentOut,
    DocumentRegisterRequest,
    MaterialTestCreateRequest,
    MaterialTestOut,
)

router = APIRouter(tags=["Material Catalog & Evidence (FR-06)"])

_WRITE_ROLES = [ProjectRole.OWNER, ProjectRole.PROJECT_MANAGER, ProjectRole.PROCUREMENT_STAFF]


def _missing_critical_fields(material: Material) -> list[str]:
    missing: list[str] = []
    if not material.standards:
        missing.append("standards")
    if not material.specifications:
        missing.append("specifications")
    if not material.source_ref:
        missing.append("source_ref")
    if not material.tests:
        missing.append("material_tests")
    elif not any(t.evidence_document_id is not None for t in material.tests):
        missing.append("test_evidence_document")
    return missing


def _to_catalog_out(material: Material) -> CatalogMaterialOut:
    return CatalogMaterialOut(
        id=material.id,
        name=material.name,
        category=material.category,
        unit=material.unit,
        specifications=material.specifications,
        standards=material.standards,
        trust_label=material.trust_label,
        source_ref=material.source_ref,
        retrieved_at=material.retrieved_at,
        tests=[MaterialTestOut.model_validate(t) for t in material.tests],
        missing_critical_fields=_missing_critical_fields(material),
        created_at=material.created_at,
        updated_at=material.updated_at,
    )


@router.get(
    "/materials/catalog",
    response_model=list[CatalogMaterialOut],
    summary="Search material catalog with standards, tests, and missing critical data",
)
def list_catalog_materials(
    current_user: CurrentUser,
    db: DbSession,
    category: Annotated[str | None, Query()] = None,
    q: Annotated[str | None, Query()] = None,
) -> list[CatalogMaterialOut]:
    """List catalog materials and report missing critical technical evidence."""
    _ = current_user
    stmt = select(Material).options(selectinload(Material.tests)).order_by(Material.name.asc())
    if category:
        stmt = stmt.where(Material.category.ilike(f"%{category.strip()}%"))
    if q:
        stmt = stmt.where(Material.name.ilike(f"%{q.strip()}%"))
    rows = db.scalars(stmt).all()
    return [_to_catalog_out(row) for row in rows]


@router.post(
    "/materials/catalog",
    response_model=CatalogMaterialOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a catalog material entry",
)
def create_catalog_material(
    payload: CatalogMaterialCreateRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> CatalogMaterialOut:
    """Register a material with category, specs, standards, and source reference."""
    _ = current_user
    material = Material(
        name=payload.name.strip(),
        category=payload.category.strip(),
        unit=payload.unit.strip(),
        specifications=payload.specifications,
        standards=payload.standards,
        trust_label=payload.trust_label,
        source_ref=payload.source_ref,
        retrieved_at=datetime.now(UTC),
    )
    db.add(material)
    db.commit()
    loaded = db.scalar(
        select(Material).options(selectinload(Material.tests)).where(Material.id == material.id)
    )
    assert loaded is not None
    return _to_catalog_out(loaded)


@router.get(
    "/materials/catalog/{material_id}",
    response_model=CatalogMaterialOut,
    summary="Get catalog material details and evidence",
)
def get_catalog_material(
    material_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> CatalogMaterialOut:
    """Retrieve a single catalog material with its test records and missing data report."""
    _ = current_user
    material = db.scalar(
        select(Material).options(selectinload(Material.tests)).where(Material.id == material_id)
    )
    if material is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Catalog material not found.",
        )
    return _to_catalog_out(material)


@router.post(
    "/materials/catalog/{material_id}/tests",
    response_model=MaterialTestOut,
    status_code=status.HTTP_201_CREATED,
    summary="Attach a test record and evidence to a catalog material",
)
def add_material_test(
    material_id: uuid.UUID,
    payload: MaterialTestCreateRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> MaterialTestOut:
    """Attach a laboratory/standard test result and optional evidence document."""
    _ = current_user
    material = db.get(Material, material_id)
    if material is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Catalog material not found.",
        )
    if payload.evidence_document_id is not None:
        if db.get(Document, payload.evidence_document_id) is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Referenced evidence document not found.",
            )

    test = MaterialTest(
        material_id=material_id,
        test_name=payload.test_name.strip(),
        standard_code=payload.standard_code,
        result_summary=payload.result_summary,
        passed=payload.passed,
        evidence_document_id=payload.evidence_document_id,
        trust_label=payload.trust_label,
        tested_at=payload.tested_at or datetime.now(UTC),
    )
    db.add(test)
    db.commit()
    db.refresh(test)
    return MaterialTestOut.model_validate(test)


@router.post(
    "/projects/{project_id}/documents",
    response_model=DocumentOut,
    status_code=status.HTTP_201_CREATED,
    summary="Register an evidence document for a project",
)
def register_project_document(
    project_id: uuid.UUID,
    payload: DocumentRegisterRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> DocumentOut:
    """Register document metadata with sha256, source reference, and trust label."""
    require_project_access(project_id, current_user, db, allowed_roles=_WRITE_ROLES)
    doc = Document(
        project_id=project_id,
        uploaded_by=current_user.id,
        file_name=payload.file_name.strip(),
        content_type=payload.content_type.strip(),
        storage_path=payload.storage_path.strip(),
        sha256=payload.sha256.lower(),
        trust_label=payload.trust_label,
        source_ref=payload.source_ref,
        retrieved_at=datetime.now(UTC),
    )
    db.add(doc)
    db.commit()
    db.refresh(doc)
    return DocumentOut.model_validate(doc)


@router.get(
    "/projects/{project_id}/documents",
    response_model=list[DocumentOut],
    summary="List evidence documents in a project",
)
def list_project_documents(
    project_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
) -> list[DocumentOut]:
    """List documents scoped to the project."""
    require_project_access(project_id, current_user, db)
    docs = db.scalars(
        select(Document)
        .where(Document.project_id == project_id)
        .order_by(Document.created_at.desc())
    ).all()
    return [DocumentOut.model_validate(d) for d in docs]
