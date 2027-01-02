import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.deps import CurrentUser, DbSession, require_project_access
from app.models.agent import AuditLog
from app.models.enums import ProjectRole, RecommendationStatus, TrustLabel
from app.models.evaluation import Evaluation, Recommendation
from app.models.material import Material, MaterialRequirement
from app.models.project import GeographicProfile
from app.models.supplier import QuotationItem
from app.schemas.evaluations import (
    CandidateInput,
    EvaluateMaterialRequest,
    EvaluateMaterialResponse,
    EvaluationOut,
    RecommendationDecisionRequest,
    RecommendationOut,
)

router = APIRouter(
    prefix="/projects/{project_id}",
    tags=["Eligibility & Recommendations (FR-09, FR-10)"],
)

_WRITE_ROLES = [ProjectRole.OWNER, ProjectRole.PROJECT_MANAGER, ProjectRole.PROCUREMENT_STAFF]


def _check_eligibility(
    req: MaterialRequirement,
    material: Material | None,
    geo_profile: GeographicProfile | None,
    candidate: CandidateInput,
    quote_item: QuotationItem | None,
) -> tuple[bool, list[str], list[str], list[str]]:
    """Run hard technical eligibility gates before any scoring (FR-09)."""
    failures: list[str] = []
    unknowns: list[str] = []
    evidence_refs: list[str] = []

    if material is None:
        failures.append("No catalog material linked for technical verification.")
        return False, failures, ["material_catalog"], evidence_refs

    if material.source_ref:
        evidence_refs.append(material.source_ref)

    # Check required standards
    req_standards: list[str] = []
    if isinstance(req.required_specs.get("required_standards"), list):
        req_standards = [str(s) for s in req.required_specs["required_standards"]]
    elif req.required_specs.get("sni"):
        req_standards = [str(req.required_specs["sni"])]

    material_standards = {str(s).upper() for s in (material.standards or [])}
    for std in req_standards:
        if not any(std.upper() in m_std for m_std in material_standards):
            failures.append(f"Missing required standard: {std}")

    # Check test records
    if not material.tests:
        unknowns.append("material_tests")
    else:
        failed_tests = [t for t in material.tests if t.passed is False]
        if failed_tests:
            failures.append(
                "Failed technical test(s): " + ", ".join(t.test_name for t in failed_tests)
            )
        if not any(t.evidence_document_id is not None for t in material.tests):
            unknowns.append("test_evidence_document")

    # Check unit & quantity compatibility
    if quote_item is not None and quote_item.unit.lower() != req.unit.lower():
        failures.append(
            f"Satuan tidak cocok: kebutuhan '{req.unit}', penawaran '{quote_item.unit}'."
        )
    offered_qty = (
        candidate.offered_quantity
        if candidate.offered_quantity is not None
        else (quote_item.quantity if quote_item is not None else None)
    )
    if offered_qty is not None and offered_qty < req.quantity:
        failures.append(
            f"Jumlah penawaran ({offered_qty} {req.unit}) kurang dari "
            f"kebutuhan ({req.quantity} {req.unit})."
        )

    # Check geo profile unknowns
    if geo_profile is None:
        unknowns.append("geographic_profile")
    elif geo_profile.attributes.get("soil_condition") is None:
        unknowns.append("soil_condition")

    if candidate.unit_price is None and (quote_item is None):
        unknowns.append("unit_price")

    return len(failures) == 0, failures, unknowns, evidence_refs


def _compute_scores(
    req: MaterialRequirement,
    material: Material,
    geo_profile: GeographicProfile | None,
    candidate: CandidateInput,
    quote_item: QuotationItem | None,
) -> tuple[Decimal, Decimal, Decimal, Decimal, Decimal]:
    """Compute 0-100 component scores for an eligible candidate."""
    # Quality score based on verified tests and trust label
    has_verified_test = any(
        t.passed is True and t.trust_label == TrustLabel.VERIFIED for t in material.tests
    )
    if has_verified_test:
        score_quality = Decimal("92.00")
    elif any(t.passed is True for t in material.tests):
        score_quality = Decimal("84.00")
    else:
        score_quality = Decimal("70.00")

    # Geo score
    if candidate.geo_fit_score is not None:
        score_geo = candidate.geo_fit_score
    elif geo_profile is not None:
        score_geo = Decimal("88.00")
    else:
        score_geo = Decimal("70.00")

    # Cost score relative to estimated_unit_price
    unit_price = candidate.unit_price or (quote_item.unit_price if quote_item else None)
    if unit_price is not None and req.estimated_unit_price and req.estimated_unit_price > 0:
        ratio = unit_price / req.estimated_unit_price
        raw_cost = max(Decimal("40"), min(Decimal("100"), Decimal("100") - (ratio - 1) * 50))
        score_cost = raw_cost.quantize(Decimal("0.01"))
    else:
        score_cost = Decimal("75.00")

    # Availability score
    delivery_days = candidate.delivery_days or (
        quote_item.delivery_days if quote_item else None
    )
    if delivery_days is not None:
        score_availability = Decimal("90.00") if delivery_days <= 7 else Decimal("78.00")
    else:
        score_availability = Decimal("75.00")

    # Warranty score
    warranty_months = candidate.warranty_months or (
        quote_item.warranty_months if quote_item else None
    )
    if warranty_months is not None:
        score_warranty = Decimal("90.00") if warranty_months >= 12 else Decimal("75.00")
    else:
        score_warranty = Decimal("70.00")

    return score_quality, score_geo, score_cost, score_availability, score_warranty


@router.post(
    "/evaluations/run",
    response_model=EvaluateMaterialResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Run technical eligibility gates and weighted material scoring",
)
def run_material_evaluation(
    project_id: uuid.UUID,
    payload: EvaluateMaterialRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> EvaluateMaterialResponse:
    """Evaluate candidates: enforce technical eligibility first, then score eligible ones."""
    require_project_access(project_id, current_user, db, allowed_roles=_WRITE_ROLES)

    weight_sum = (
        payload.weights.quality
        + payload.weights.geo
        + payload.weights.cost
        + payload.weights.availability
        + payload.weights.warranty
    )
    if abs(weight_sum - Decimal("1.00")) > Decimal("0.001"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Scoring weights must sum to 1.00.",
        )

    req = db.scalar(
        select(MaterialRequirement).where(
            MaterialRequirement.id == payload.material_requirement_id,
            MaterialRequirement.project_id == project_id,
        )
    )
    if req is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Material requirement not found.",
        )

    geo_profile = db.scalar(
        select(GeographicProfile)
        .where(GeographicProfile.project_id == project_id)
        .order_by(GeographicProfile.created_at.desc())
        .limit(1)
    )

    # Supersede previous undecided recommendations for this requirement
    old_recs = db.scalars(
        select(Recommendation).where(
            Recommendation.project_id == project_id,
            Recommendation.material_requirement_id == req.id,
            Recommendation.status.in_(
                [RecommendationStatus.GENERATED, RecommendationStatus.NEEDS_REVIEW]
            ),
        )
    ).all()
    for old_rec in old_recs:
        old_rec.status = RecommendationStatus.SUPERSEDED

    weights_dict = {
        "quality": str(payload.weights.quality),
        "geo": str(payload.weights.geo),
        "cost": str(payload.weights.cost),
        "availability": str(payload.weights.availability),
        "warranty": str(payload.weights.warranty),
    }

    created_evals: list[Evaluation] = []
    created_recs: list[Recommendation] = []

    for candidate in payload.candidates:
        material = (
            db.scalar(
                select(Material)
                .options(selectinload(Material.tests))
                .where(Material.id == candidate.material_id)
            )
            if candidate.material_id
            else None
        )
        quote_item = (
            db.get(QuotationItem, candidate.quotation_item_id)
            if candidate.quotation_item_id
            else None
        )

        is_eligible, failures, unknowns, evidence_refs = _check_eligibility(
            req, material, geo_profile, candidate, quote_item
        )

        sq = sg = sc = sa_score = sw = total = None
        if is_eligible and material is not None:
            sq, sg, sc, sa_score, sw = _compute_scores(
                req, material, geo_profile, candidate, quote_item
            )
            total = (
                sq * payload.weights.quality
                + sg * payload.weights.geo
                + sc * payload.weights.cost
                + sa_score * payload.weights.availability
                + sw * payload.weights.warranty
            ).quantize(Decimal("0.01"))

        evaluation = Evaluation(
            project_id=project_id,
            material_requirement_id=req.id,
            material_id=candidate.material_id,
            quotation_item_id=candidate.quotation_item_id,
            is_eligible=is_eligible,
            eligibility_failures=failures,
            unknown_fields=unknowns,
            score_quality=sq,
            score_geo=sg,
            score_cost=sc,
            score_availability=sa_score,
            score_warranty=sw,
            total_score=total,
            weights_used=weights_dict,
            data_version=req.data_version,
        )
        db.add(evaluation)
        db.flush()
        created_evals.append(evaluation)

        if is_eligible:
            rec_status = (
                RecommendationStatus.NEEDS_REVIEW
                if unknowns
                else RecommendationStatus.GENERATED
            )
            rationale = (
                f"{material.name if material else 'Candidate'} passed technical eligibility "
                f"with weighted score {total}/100."
            )
            risks = [f"Missing/unverified data: {u}" for u in unknowns]
        else:
            rec_status = RecommendationStatus.REJECTED
            rationale = "Blocked by technical eligibility gate: " + "; ".join(failures)
            risks = failures

        rec = Recommendation(
            project_id=project_id,
            material_requirement_id=req.id,
            evaluation_id=evaluation.id,
            status=rec_status,
            rationale=rationale,
            risks=risks,
            evidence_refs=evidence_refs,
            data_version=req.data_version,
        )
        db.add(rec)
        db.flush()
        created_recs.append(rec)

    db.add(
        AuditLog(
            project_id=project_id,
            actor_id=current_user.id,
            actor_type="USER",
            trigger="USER_ACTION",
            entity_type="evaluation",
            entity_id=str(req.id),
            action="MATERIAL_EVALUATION_RUN",
            input_version=req.data_version,
            outcome="SUCCEEDED",
            details={"candidate_count": len(created_evals)},
        )
    )
    db.commit()

    eval_map = {e.id: EvaluationOut.model_validate(e) for e in created_evals}
    rec_outs = [
        RecommendationOut(
            id=r.id,
            project_id=r.project_id,
            material_requirement_id=r.material_requirement_id,
            evaluation_id=r.evaluation_id,
            status=r.status,
            rationale=r.rationale,
            risks=r.risks,
            evidence_refs=r.evidence_refs,
            data_version=r.data_version,
            decided_by=r.decided_by,
            decided_at=r.decided_at,
            created_at=r.created_at,
            evaluation=eval_map.get(r.evaluation_id),
        )
        for r in created_recs
    ]

    return EvaluateMaterialResponse(
        material_requirement_id=req.id,
        data_version=req.data_version,
        evaluations=list(eval_map.values()),
        recommendations=rec_outs,
    )


@router.get(
    "/recommendations",
    response_model=list[RecommendationOut],
    summary="List material recommendations and evaluation history",
)
def list_recommendations(
    project_id: uuid.UUID,
    current_user: CurrentUser,
    db: DbSession,
    material_requirement_id: Annotated[uuid.UUID | None, Query()] = None,
) -> list[RecommendationOut]:
    """Return recommendations (including SUPERSEDED history) with evaluation breakdown."""
    require_project_access(project_id, current_user, db)
    stmt = (
        select(Recommendation)
        .where(Recommendation.project_id == project_id)
        .order_by(Recommendation.created_at.desc())
    )
    if material_requirement_id is not None:
        stmt = stmt.where(Recommendation.material_requirement_id == material_requirement_id)

    recs = db.scalars(stmt).all()
    eval_ids = [r.evaluation_id for r in recs]
    evals = (
        db.scalars(select(Evaluation).where(Evaluation.id.in_(eval_ids))).all()
        if eval_ids
        else []
    )
    eval_map = {e.id: EvaluationOut.model_validate(e) for e in evals}

    return [
        RecommendationOut(
            id=r.id,
            project_id=r.project_id,
            material_requirement_id=r.material_requirement_id,
            evaluation_id=r.evaluation_id,
            status=r.status,
            rationale=r.rationale,
            risks=r.risks,
            evidence_refs=r.evidence_refs,
            data_version=r.data_version,
            decided_by=r.decided_by,
            decided_at=r.decided_at,
            created_at=r.created_at,
            evaluation=eval_map.get(r.evaluation_id),
        )
        for r in recs
    ]


@router.post(
    "/recommendations/{recommendation_id}/decision",
    response_model=RecommendationOut,
    summary="Accept or reject a material recommendation",
)
def decide_recommendation(
    project_id: uuid.UUID,
    recommendation_id: uuid.UUID,
    payload: RecommendationDecisionRequest,
    current_user: CurrentUser,
    db: DbSession,
) -> RecommendationOut:
    """Record human acceptance or rejection of a recommendation."""
    require_project_access(
        project_id,
        current_user,
        db,
        allowed_roles=[ProjectRole.OWNER, ProjectRole.PROJECT_MANAGER],
    )
    if payload.status not in (RecommendationStatus.ACCEPTED, RecommendationStatus.REJECTED):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Decision status must be ACCEPTED or REJECTED.",
        )

    rec = db.scalar(
        select(Recommendation).where(
            Recommendation.id == recommendation_id,
            Recommendation.project_id == project_id,
        )
    )
    if rec is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Recommendation not found.",
        )

    evaluation = db.get(Evaluation, rec.evaluation_id)
    if (
        payload.status == RecommendationStatus.ACCEPTED
        and evaluation is not None
        and not evaluation.is_eligible
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot accept a recommendation that failed technical eligibility.",
        )

    rec.status = payload.status
    rec.decided_by = current_user.id
    rec.decided_at = datetime.now(UTC)

    db.add(
        AuditLog(
            project_id=project_id,
            actor_id=current_user.id,
            actor_type="USER",
            trigger="USER_ACTION",
            entity_type="recommendation",
            entity_id=str(rec.id),
            action=f"RECOMMENDATION_{payload.status}",
            input_version=rec.data_version,
            outcome="SUCCEEDED",
            details={"note": payload.note},
        )
    )
    db.commit()
    db.refresh(rec)

    return RecommendationOut(
        id=rec.id,
        project_id=rec.project_id,
        material_requirement_id=rec.material_requirement_id,
        evaluation_id=rec.evaluation_id,
        status=rec.status,
        rationale=rec.rationale,
        risks=rec.risks,
        evidence_refs=rec.evidence_refs,
        data_version=rec.data_version,
        decided_by=rec.decided_by,
        decided_at=rec.decided_at,
        created_at=rec.created_at,
        evaluation=EvaluationOut.model_validate(evaluation) if evaluation else None,
    )
