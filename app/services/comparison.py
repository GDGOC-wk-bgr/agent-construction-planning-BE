from datetime import UTC, datetime

from app.repositories.quotation import QuotationRepository
from app.repositories.supplier import SupplierRepository
from app.schemas.comparison import (
    ComparisonOfferResult,
    SupplierComparisonRequest,
    SupplierComparisonResponse,
)
from app.schemas.quotation import QuotationStatus
from app.services.quotation import normalize_unit


class ComparisonService:
    """Deterministic business logic for FR-11 supplier offer comparison (BR-03)."""

    def __init__(
        self,
        quotation_repository: QuotationRepository,
        supplier_repository: SupplierRepository,
    ) -> None:
        self._quotation_repository = quotation_repository
        self._supplier_repository = supplier_repository

    def compare_suppliers(
        self,
        payload: SupplierComparisonRequest,
    ) -> SupplierComparisonResponse:
        today = payload.as_of_date or datetime.now(UTC).date()
        material_key = payload.material_name.strip().casefold()
        category_key = payload.category.strip().casefold() if payload.category else None
        spec_key = (
            payload.required_specification.strip().casefold()
            if payload.required_specification
            else None
        )
        area_key = payload.delivery_area.strip().casefold() if payload.delivery_area else None
        allowed_quotation_ids = set(payload.quotation_ids) if payload.quotation_ids else None

        req_canonical_unit, req_factor = normalize_unit(payload.required_unit)
        norm_req_qty = (
            round(payload.required_quantity * req_factor, 4) if req_factor is not None else None
        )

        notes: list[str] = [
            "Harga terendah tidak otomatis menjadi pilihan terbaik; "
            "periksa ongkir, biaya tambahan, bukti, garansi, dan masa berlaku."
        ]
        if req_canonical_unit is None:
            notes.append(
                f"Satuan kebutuhan '{payload.required_unit}' belum dikenal; "
                "normalisasi lintas satuan tidak dilakukan."
            )

        eligible: list[ComparisonOfferResult] = []
        ineligible: list[ComparisonOfferResult] = []
        has_non_comparable_units = False

        for quotation in self._quotation_repository.list_all():
            if allowed_quotation_ids is not None and quotation.id not in allowed_quotation_ids:
                continue

            supplier = self._supplier_repository.get(quotation.supplier_id)
            if supplier is None:
                continue

            for item in quotation.items:
                if material_key not in item.material_name.casefold():
                    continue
                if category_key and (item.category or "").casefold() != category_key:
                    continue

                disqualifications: list[str] = []
                unknown_costs: list[str] = []
                assumptions: list[str] = []

                # 1. Validity & expiry hard constraint
                if payload.require_valid_status and quotation.status != QuotationStatus.VALID:
                    disqualifications.append(
                        f"Status penawaran '{quotation.status}' belum valid untuk dibandingkan."
                    )
                if quotation.valid_until is not None and quotation.valid_until < today:
                    disqualifications.append(
                        f"Masa berlaku penawaran sudah berakhir ({quotation.valid_until.isoformat()})."
                    )

                # 2. Supporting document hard constraint
                has_doc = quotation.document is not None or bool(supplier.supporting_docs)
                if payload.require_supporting_doc and not has_doc:
                    disqualifications.append("Dokumen pendukung wajib belum tersedia.")

                # 3. Delivery area hard constraint
                if area_key and not any(a.casefold() == area_key for a in supplier.service_areas):
                    disqualifications.append(
                        f"Pemasok tidak melayani wilayah '{payload.delivery_area}'."
                    )

                # 4. Specification hard constraint
                if spec_key:
                    item_spec = (item.specification or "").casefold()
                    if not item_spec:
                        disqualifications.append("Spesifikasi item belum dicantumkan.")
                    elif spec_key not in item_spec:
                        disqualifications.append(
                            f"Spesifikasi '{item.specification}' tidak sesuai syarat "
                            f"'{payload.required_specification}'."
                        )

                # 5. Unit comparability check (never silently mix incompatible units)
                comparable_unit = (
                    req_canonical_unit is not None
                    and item.normalized_unit is not None
                    and item.normalized_unit == req_canonical_unit
                )
                if not comparable_unit:
                    has_non_comparable_units = True
                    disqualifications.append(
                        f"Satuan tidak setara ({item.original_unit or 'unknown'} vs "
                        f"{payload.required_unit})."
                    )

                # 6. Quantity sufficiency hard constraint (when unit is comparable)
                if comparable_unit and norm_req_qty is not None:
                    if item.normalized_quantity is None:
                        disqualifications.append("Jumlah pada penawaran belum tersedia.")
                    elif item.normalized_quantity < norm_req_qty:
                        disqualifications.append(
                            f"Jumlah penawaran ({item.normalized_quantity} {item.normalized_unit}) "
                            f"kurang dari kebutuhan ({norm_req_qty} {req_canonical_unit})."
                        )

                # 7. Total landed cost calculation (BR-03: unknown costs NEVER treated as 0)
                subtotal: float | None = None
                if (
                    comparable_unit
                    and item.normalized_unit_price is not None
                    and norm_req_qty is not None
                ):
                    subtotal = round(item.normalized_unit_price * norm_req_qty, 2)
                elif item.subtotal is not None:
                    subtotal = item.subtotal
                    assumptions.append(
                        "Subtotal memakai nilai asli penawaran karena satuan belum setara."
                    )

                if subtotal is None:
                    unknown_costs.append("subtotal")

                known_total = 0.0
                if subtotal is not None:
                    known_total += subtotal

                if item.delivery_cost is None:
                    unknown_costs.append("delivery_cost")
                    assumptions.append("Ongkir tidak tersedia dan tidak dianggap gratis (Rp0).")
                else:
                    known_total += item.delivery_cost

                if item.additional_cost is None:
                    unknown_costs.append("additional_cost")
                    assumptions.append(
                        "Biaya tambahan tidak tersedia dan tidak dianggap gratis (Rp0)."
                    )
                else:
                    known_total += item.additional_cost

                total_landed_cost = round(known_total, 2) if subtotal is not None else None

                result = ComparisonOfferResult(
                    quotation_id=quotation.id,
                    item_id=item.id,
                    supplier_id=supplier.id,
                    supplier_name=supplier.name,
                    supplier_trust_status=supplier.trust_status,
                    quotation_status=quotation.status,
                    quotation_trust_label=quotation.trust_label,
                    valid_until=quotation.valid_until,
                    eligible=not disqualifications,
                    disqualification_reasons=disqualifications,
                    comparable_unit=comparable_unit,
                    original_unit=item.original_unit,
                    original_quantity=item.original_quantity,
                    original_unit_price=item.original_unit_price,
                    normalized_unit=item.normalized_unit,
                    normalized_quantity=item.normalized_quantity,
                    normalized_unit_price=item.normalized_unit_price,
                    item_subtotal=item.subtotal,
                    subtotal=subtotal,
                    delivery_cost=item.delivery_cost,
                    additional_cost=item.additional_cost,
                    total_landed_cost=total_landed_cost,
                    has_unknown_costs=bool(unknown_costs),
                    unknown_cost_components=unknown_costs,
                    assumptions=assumptions,
                    delivery_days=quotation.delivery_days,
                    warranty_terms=quotation.warranty_terms,
                    payment_terms=quotation.payment_terms,
                    has_document=has_doc,
                    source_label=quotation.source_label,
                    updated_at=quotation.updated_at,
                    is_lowest_known_cost=False,
                )

                if result.eligible:
                    eligible.append(result)
                else:
                    ineligible.append(result)

        # Sort eligible offers: complete cost first, then ascending total landed cost.
        eligible.sort(
            key=lambda r: (
                r.total_landed_cost is None,
                r.has_unknown_costs,
                r.total_landed_cost if r.total_landed_cost is not None else float("inf"),
            )
        )

        # Flag lowest known total landed cost for transparency (NOT auto-best).
        known_totals = [
            r.total_landed_cost for r in eligible if r.total_landed_cost is not None
        ]
        if known_totals:
            min_total = min(known_totals)
            eligible = [
                r.model_copy(update={"is_lowest_known_cost": r.total_landed_cost == min_total})
                for r in eligible
            ]

        return SupplierComparisonResponse(
            material_name=payload.material_name,
            required_quantity=payload.required_quantity,
            required_unit=payload.required_unit,
            normalized_required_quantity=norm_req_qty,
            normalized_required_unit=req_canonical_unit,
            delivery_area=payload.delivery_area,
            eligible_offers=eligible,
            ineligible_offers=ineligible,
            has_non_comparable_units=has_non_comparable_units,
            lowest_price_is_auto_best=False,
            notes=notes,
        )
