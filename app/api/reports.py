import csv
import io
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from fastapi.responses import PlainTextResponse
from sqlalchemy import select

from app.core.deps import CurrentUser, DbSession, require_project_access
from app.models.agent import Approval, AuditLog
from app.models.evaluation import Recommendation
from app.models.material import MaterialRequirement
from app.models.procurement import Budget, BudgetItem
from app.models.project import GeographicProfile, ProjectLocation

router = APIRouter(prefix="/projects/{project_id}/reports", tags=["Reports (FR-22)"])


@router.get(
    "/export",
    summary="Export permitted project report with sources, timestamps, and evidence refs",
)
def export_project_report(
    project_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
    export_format: Annotated[
        Literal["json", "csv", "markdown"], Query(alias="format")
    ] = "json",
):
    """Export project procurement report in JSON, CSV, or Markdown with provenance."""
    project, _ = require_project_access(project_id, current_user, db)
    exported_at = datetime.now(UTC)

    location = db.scalar(
        select(ProjectLocation).where(ProjectLocation.project_id == project_id)
    )
    geo_profile = db.scalar(
        select(GeographicProfile)
        .where(GeographicProfile.project_id == project_id)
        .order_by(GeographicProfile.created_at.desc())
        .limit(1)
    )
    requirements = db.scalars(
        select(MaterialRequirement)
        .where(MaterialRequirement.project_id == project_id)
        .order_by(MaterialRequirement.created_at.asc())
    ).all()
    budget = db.scalar(select(Budget).where(Budget.project_id == project_id))
    budget_items = (
        db.scalars(select(BudgetItem).where(BudgetItem.budget_id == budget.id)).all()
        if budget
        else []
    )
    recommendations = db.scalars(
        select(Recommendation)
        .where(Recommendation.project_id == project_id)
        .order_by(Recommendation.created_at.desc())
    ).all()
    approvals = db.scalars(
        select(Approval)
        .where(Approval.project_id == project_id)
        .order_by(Approval.created_at.desc())
    ).all()

    total_baseline = sum((i.baseline_amount for i in budget_items), Decimal("0"))
    total_committed = sum((i.committed_amount for i in budget_items), Decimal("0"))
    total_actual = sum((i.actual_amount for i in budget_items), Decimal("0"))

    db.add(
        AuditLog(
            project_id=project_id,
            actor_id=current_user.id,
            actor_type="USER",
            trigger="REPORT_EXPORT",
            entity_type="report",
            entity_id=str(project_id),
            action="REPORT_EXPORTED",
            outcome="SUCCEEDED",
            details={"format": export_format},
        )
    )
    db.commit()

    if export_format == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "project_name",
                "exported_at",
                "material_name",
                "category",
                "quantity",
                "unit",
                "estimated_unit_price",
                "trust_label",
                "evidence_notes",
                "updated_at",
            ]
        )
        for req in requirements:
            writer.writerow(
                [
                    project.name,
                    exported_at.isoformat(),
                    req.name,
                    req.category,
                    str(req.quantity),
                    req.unit,
                    str(req.estimated_unit_price or ""),
                    req.trust_label.value,
                    req.evidence_notes or "",
                    req.updated_at.isoformat(),
                ]
            )
        return PlainTextResponse(
            content=buf.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="report-{project_id}.csv"'},
        )

    if export_format == "markdown":
        lines = [
            f"# TenderMate Project Report — {project.name}",
            f"- Exported at: {exported_at.isoformat()}",
            f"- Status: {project.status.value}",
            f"- Currency: {project.currency}",
            f"- Baseline: {total_baseline} | Committed: {total_committed} "
            f"| Actual: {total_actual}",
            "",
            "## Geo Profile",
            (
                f"- Source: {geo_profile.provider} ({geo_profile.trust_label.value}), "
                f"Retrieved: {geo_profile.retrieved_at.isoformat()}"
                if geo_profile and geo_profile.retrieved_at
                else (
                    f"- Source: {geo_profile.provider} ({geo_profile.trust_label.value})"
                    if geo_profile
                    else "- Not available"
                )
            ),
            "",
            "## Material Requirements",
        ]
        for req in requirements:
            lines.append(
                f"- **{req.name}** ({req.category}): {req.quantity} {req.unit} "
                f"[{req.trust_label.value}, updated {req.updated_at.isoformat()}]"
            )
        return PlainTextResponse(content="\n".join(lines), media_type="text/markdown")

    return {
        "exported_at": exported_at.isoformat(),
        "project": {
            "id": str(project.id),
            "name": project.name,
            "project_type": project.project_type,
            "status": project.status.value,
            "currency": project.currency,
            "updated_at": project.updated_at.isoformat(),
        },
        "location": (
            {
                "address": location.address,
                "city": location.city,
                "province": location.province,
                "source": location.source,
                "captured_at": location.captured_at.isoformat()
                if location.captured_at
                else None,
            }
            if location
            else None
        ),
        "geo_profile": (
            {
                "provider": geo_profile.provider,
                "trust_label": geo_profile.trust_label.value,
                "retrieved_at": (
                    geo_profile.retrieved_at.isoformat() if geo_profile.retrieved_at else None
                ),
                "attributes": geo_profile.attributes,
            }
            if geo_profile
            else None
        ),
        "budget_summary": {
            "total_baseline": str(total_baseline),
            "total_committed": str(total_committed),
            "total_actual": str(total_actual),
            "remaining_budget": str(total_baseline - (total_committed + total_actual)),
        },
        "material_requirements": [
            {
                "id": str(r.id),
                "name": r.name,
                "category": r.category,
                "quantity": str(r.quantity),
                "unit": r.unit,
                "trust_label": r.trust_label.value,
                "evidence_notes": r.evidence_notes,
                "updated_at": r.updated_at.isoformat(),
            }
            for r in requirements
        ],
        "recommendations": [
            {
                "id": str(rec.id),
                "status": rec.status.value,
                "rationale": rec.rationale,
                "evidence_refs": rec.evidence_refs,
                "data_version": rec.data_version,
                "created_at": rec.created_at.isoformat(),
            }
            for rec in recommendations
        ],
        "approvals": [
            {
                "id": str(a.id),
                "status": a.status.value,
                "data_version": a.data_version,
                "decided_at": a.decided_at.isoformat() if a.decided_at else None,
            }
            for a in approvals
        ],
    }
