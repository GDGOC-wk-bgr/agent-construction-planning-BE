import csv
import hashlib
import io
import json
from datetime import UTC, date, datetime
from uuid import uuid4

from app.repositories.quotation import QuotationRepository
from app.repositories.supplier import SupplierRepository
from app.schemas.common import TrustState, UserRole, can_manage_suppliers
from app.schemas.quotation import (
    QuotationConfirmRequest,
    QuotationCreate,
    QuotationDocument,
    QuotationItemInput,
    QuotationItemRecord,
    QuotationListResponse,
    QuotationRecord,
    QuotationStatus,
)

CONFIDENCE_REVIEW_THRESHOLD = 0.8

# Deterministic unit normalization table: alias -> (canonical_unit, multiplier_to_canonical)
# Example: 2 ton -> 2000 kg (factor=1000), Rp1.500.000/ton -> Rp1.500/kg.
UNIT_NORMALIZATION_MAP: dict[str, tuple[str, float]] = {
    "kg": ("kg", 1.0),
    "kilogram": ("kg", 1.0),
    "g": ("kg", 0.001),
    "gr": ("kg", 0.001),
    "gram": ("kg", 0.001),
    "ton": ("kg", 1000.0),
    "kwintal": ("kg", 100.0),
    "kw": ("kg", 100.0),
    "m": ("m", 1.0),
    "meter": ("m", 1.0),
    "cm": ("m", 0.01),
    "mm": ("m", 0.001),
    "m2": ("m2", 1.0),
    "m²": ("m2", 1.0),
    "sqm": ("m2", 1.0),
    "m3": ("m3", 1.0),
    "m³": ("m3", 1.0),
    "l": ("l", 1.0),
    "liter": ("l", 1.0),
    "ltr": ("l", 1.0),
    "ml": ("l", 0.001),
    "sak": ("sak", 1.0),
    "zak": ("sak", 1.0),
    "pail": ("pail", 1.0),
    "kaleng": ("kaleng", 1.0),
    "pcs": ("pcs", 1.0),
    "buah": ("pcs", 1.0),
    "bh": ("pcs", 1.0),
    "unit": ("unit", 1.0),
    "lembar": ("lembar", 1.0),
    "lbr": ("lembar", 1.0),
    "batang": ("batang", 1.0),
    "btg": ("batang", 1.0),
    "roll": ("roll", 1.0),
    "box": ("box", 1.0),
    "dus": ("box", 1.0),
}


class QuotationNotFoundError(LookupError):
    """Raised when a quotation ID does not exist."""


class QuotationPermissionError(PermissionError):
    """Raised when a read-only role attempts to mutate quotation records."""


class QuotationValidationError(ValueError):
    """Raised when quotation payload or referenced supplier is invalid."""


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _clean_text(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def normalize_unit(unit: str | None) -> tuple[str | None, float | None]:
    """Return (canonical_unit, factor) for known units, or (None, None) if unknown."""
    if not unit:
        return None, None
    key = unit.strip().casefold()
    return UNIT_NORMALIZATION_MAP.get(key, (None, None))


def _build_item_record(
    item: QuotationItemInput,
    *,
    trust_label: TrustState,
    item_id: str | None = None,
) -> QuotationItemRecord:
    reasons: list[str] = []
    unit_raw = _clean_text(item.unit)
    canonical_unit, factor = normalize_unit(unit_raw)

    if item.quantity is None:
        reasons.append("Jumlah item belum tersedia.")
    if item.unit_price is None:
        reasons.append("Harga satuan belum tersedia.")
    if unit_raw is None:
        reasons.append("Satuan item belum tersedia.")
    elif canonical_unit is None:
        reasons.append(f"Satuan '{unit_raw}' belum dikenal dan perlu ditinjau.")
    if item.confidence < CONFIDENCE_REVIEW_THRESHOLD:
        reasons.append(
            f"Tingkat keyakinan ekstraksi rendah ({item.confidence:.2f} < "
            f"{CONFIDENCE_REVIEW_THRESHOLD:.2f})."
        )

    normalized_quantity: float | None = None
    normalized_unit_price: float | None = None
    subtotal: float | None = None

    if item.quantity is not None and item.unit_price is not None:
        subtotal = round(item.quantity * item.unit_price, 2)

    if factor is not None:
        if item.quantity is not None:
            normalized_quantity = round(item.quantity * factor, 4)
        if item.unit_price is not None:
            normalized_unit_price = round(item.unit_price / factor, 4)

    return QuotationItemRecord(
        id=item_id or f"qi-{uuid4().hex[:8]}",
        material_name=item.material_name,
        category=_clean_text(item.category),
        specification=_clean_text(item.specification),
        original_quantity=item.quantity,
        original_unit=unit_raw,
        original_unit_price=item.unit_price,
        currency=item.currency,
        normalized_quantity=normalized_quantity,
        normalized_unit=canonical_unit,
        normalized_unit_price=normalized_unit_price,
        normalization_factor=factor,
        subtotal=subtotal,
        delivery_cost=item.delivery_cost,
        additional_cost=item.additional_cost,
        confidence=item.confidence,
        trust_label=trust_label,
        needs_review=bool(reasons),
        review_reasons=reasons,
        confirmed=False,
        source_note=_clean_text(item.source_note),
    )


def _parse_float_optional(raw: str | None) -> float | None:
    if raw is None:
        return None
    cleaned = raw.strip().replace(",", "")
    if not cleaned:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def _extract_items_from_bytes(
    filename: str,
    content_type: str,
    data: bytes,
) -> tuple[list[QuotationItemInput], list[str]]:
    """Deterministically extract items from CSV/JSON files; flag others for manual review."""
    lower_name = filename.casefold()
    warnings: list[str] = []

    if lower_name.endswith(".csv") or content_type == "text/csv":
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            return [], ["Berkas CSV tidak menggunakan encoding UTF-8."]
        reader = csv.DictReader(io.StringIO(text))
        items: list[QuotationItemInput] = []
        for idx, row in enumerate(reader, start=1):
            name = (row.get("material_name") or row.get("material") or row.get("nama") or "").strip()
            if not name:
                warnings.append(f"Baris {idx}: nama material kosong.")
                continue
            qty = _parse_float_optional(row.get("quantity") or row.get("jumlah"))
            price = _parse_float_optional(row.get("unit_price") or row.get("harga_satuan"))
            delivery = _parse_float_optional(row.get("delivery_cost") or row.get("ongkir"))
            extra = _parse_float_optional(row.get("additional_cost") or row.get("biaya_lain"))
            conf_raw = _parse_float_optional(row.get("confidence"))
            confidence = conf_raw if conf_raw is not None and 0.0 <= conf_raw <= 1.0 else 0.9
            items.append(
                QuotationItemInput(
                    material_name=name,
                    category=row.get("category") or row.get("kategori"),
                    specification=row.get("specification") or row.get("spesifikasi"),
                    quantity=qty if qty is not None and qty > 0 else None,
                    unit=row.get("unit") or row.get("satuan"),
                    unit_price=price if price is not None and price >= 0 else None,
                    delivery_cost=delivery if delivery is not None and delivery >= 0 else None,
                    additional_cost=extra if extra is not None and extra >= 0 else None,
                    currency=row.get("currency") or "IDR",
                    confidence=confidence,
                    source_note=f"Ekstraksi CSV baris {idx} dari {filename}",
                )
            )
        if not items:
            warnings.append("Tidak ada baris item yang berhasil diekstraksi dari berkas CSV.")
        return items, warnings

    if lower_name.endswith(".json") or content_type == "application/json":
        try:
            parsed = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            return [], ["Berkas JSON tidak valid atau gagal dibaca."]
        raw_items = parsed.get("items") if isinstance(parsed, dict) else parsed
        if not isinstance(raw_items, list):
            return [], ["Format JSON harus berupa list item atau objek dengan kunci 'items'."]
        items = []
        for idx, entry in enumerate(raw_items, start=1):
            try:
                items.append(QuotationItemInput.model_validate(entry))
            except Exception as exc:
                warnings.append(f"Item JSON #{idx} tidak valid: {exc}")
        return items, warnings

    warnings.append(
        f"Berkas '{filename}' tersimpan utuh; ekstraksi otomatis format ini belum aktif "
        "dan membutuhkan tinjauan manual."
    )
    return [], warnings


class QuotationService:
    """Deterministic business logic for FR-08 quotation intake & normalization."""

    def __init__(
        self,
        repository: QuotationRepository,
        supplier_repository: SupplierRepository,
    ) -> None:
        self._repository = repository
        self._supplier_repository = supplier_repository

    def _require_write_access(self, role: UserRole) -> None:
        if not can_manage_suppliers(role):
            raise QuotationPermissionError("Viewer role has read-only access to quotations.")

    def _require_supplier_exists(self, supplier_id: str) -> None:
        if self._supplier_repository.get(supplier_id) is None:
            raise QuotationValidationError(f"Supplier '{supplier_id}' not found.")

    def _get_or_raise(self, quotation_id: str) -> QuotationRecord:
        record = self._repository.get(quotation_id)
        if record is None:
            raise QuotationNotFoundError(f"Quotation '{quotation_id}' not found.")
        return record

    def list_quotations(
        self,
        *,
        supplier_id: str | None = None,
        status: QuotationStatus | None = None,
        category: str | None = None,
        needs_review: bool | None = None,
    ) -> QuotationListResponse:
        category_key = category.strip().casefold() if category else None
        filtered: list[QuotationRecord] = []
        for record in self._repository.list_all():
            if supplier_id and record.supplier_id != supplier_id:
                continue
            if status is not None and record.status != status:
                continue
            if needs_review is not None and record.needs_review != needs_review:
                continue
            if category_key and not any(
                (item.category or "").casefold() == category_key for item in record.items
            ):
                continue
            filtered.append(record)

        filtered.sort(key=lambda r: r.updated_at, reverse=True)
        return QuotationListResponse(items=filtered, total=len(filtered))

    def get_quotation(self, quotation_id: str) -> QuotationRecord:
        return self._get_or_raise(quotation_id)

    def get_quotation_document(self, quotation_id: str) -> tuple[QuotationDocument, bytes]:
        record = self._get_or_raise(quotation_id)
        raw = self._repository.get_document_bytes(quotation_id)
        if record.document is None or raw is None:
            raise QuotationNotFoundError(f"Quotation '{quotation_id}' has no attached document.")
        return record.document, raw

    def create_quotation(self, payload: QuotationCreate, *, role: UserRole) -> QuotationRecord:
        self._require_write_access(role)
        self._require_supplier_exists(payload.supplier_id)
        now = _utcnow()
        items = [_build_item_record(item, trust_label=payload.trust_label) for item in payload.items]
        review_reasons = [
            f"{item.material_name}: {reason}"
            for item in items
            for reason in item.review_reasons
        ]
        needs_review = bool(review_reasons)

        if payload.valid_until is not None and payload.valid_until < now.date():
            status = QuotationStatus.EXPIRED
        elif needs_review:
            status = QuotationStatus.NEEDS_REVIEW
        else:
            status = QuotationStatus.RECEIVED

        record = QuotationRecord(
            id=f"quo-{uuid4().hex[:10]}",
            supplier_id=payload.supplier_id,
            reference_number=_clean_text(payload.reference_number),
            status=status,
            trust_label=payload.trust_label,
            source_label=_clean_text(payload.source_label) or "Input manual penawaran",
            valid_until=payload.valid_until,
            delivery_days=payload.delivery_days,
            warranty_terms=_clean_text(payload.warranty_terms),
            payment_terms=_clean_text(payload.payment_terms),
            notes=_clean_text(payload.notes),
            document=None,
            items=items,
            needs_review=needs_review,
            review_reasons=review_reasons,
            created_at=now,
            updated_at=now,
        )
        return self._repository.save(record)

    def upload_quotation(
        self,
        *,
        supplier_id: str,
        filename: str,
        content_type: str,
        file_bytes: bytes,
        reference_number: str | None = None,
        valid_until: date | None = None,
        delivery_days: int | None = None,
        warranty_terms: str | None = None,
        payment_terms: str | None = None,
        role: UserRole,
    ) -> QuotationRecord:
        self._require_write_access(role)
        self._require_supplier_exists(supplier_id)
        if not file_bytes:
            raise QuotationValidationError("Uploaded quotation file cannot be empty.")

        now = _utcnow()
        sha256 = hashlib.sha256(file_bytes).hexdigest()
        document = QuotationDocument(
            filename=filename,
            content_type=content_type or "application/octet-stream",
            size_bytes=len(file_bytes),
            sha256=sha256,
            uploaded_at=now,
        )

        extracted_inputs, extraction_warnings = _extract_items_from_bytes(
            filename,
            document.content_type,
            file_bytes,
        )
        items = [
            _build_item_record(item, trust_label=TrustState.SUPPLIER_CLAIM)
            for item in extracted_inputs
        ]
        review_reasons = [
            *extraction_warnings,
            *[
                f"{item.material_name}: {reason}"
                for item in items
                for reason in item.review_reasons
            ],
        ]
        needs_review = bool(review_reasons) or not items
        if valid_until is not None and valid_until < now.date():
            status = QuotationStatus.EXPIRED
        elif needs_review:
            status = QuotationStatus.NEEDS_REVIEW
        else:
            status = QuotationStatus.RECEIVED

        record = QuotationRecord(
            id=f"quo-{uuid4().hex[:10]}",
            supplier_id=supplier_id,
            reference_number=_clean_text(reference_number),
            status=status,
            trust_label=TrustState.SUPPLIER_CLAIM,
            source_label=f"Dokumen penawaran: {filename}",
            valid_until=valid_until,
            delivery_days=delivery_days,
            warranty_terms=_clean_text(warranty_terms),
            payment_terms=_clean_text(payment_terms),
            document=document,
            items=items,
            needs_review=needs_review,
            review_reasons=review_reasons,
            created_at=now,
            updated_at=now,
        )
        return self._repository.save(record, document_bytes=file_bytes)

    def confirm_quotation(
        self,
        quotation_id: str,
        payload: QuotationConfirmRequest,
        *,
        role: UserRole,
    ) -> QuotationRecord:
        self._require_write_access(role)
        current = self._get_or_raise(quotation_id)
        if current.status == QuotationStatus.REJECTED:
            raise QuotationValidationError("Rejected quotation cannot be confirmed.")

        correction_map = {corr.item_id: corr for corr in payload.corrections}
        updated_items: list[QuotationItemRecord] = []
        remaining_reasons: list[str] = []

        for item in current.items:
            corr = correction_map.get(item.id)
            if corr is not None:
                rebuilt = _build_item_record(
                    QuotationItemInput(
                        material_name=item.material_name,
                        category=item.category,
                        specification=item.specification,
                        quantity=corr.quantity if corr.quantity is not None else item.original_quantity,
                        unit=corr.unit if corr.unit is not None else item.original_unit,
                        unit_price=(
                            corr.unit_price if corr.unit_price is not None else item.original_unit_price
                        ),
                        delivery_cost=(
                            corr.delivery_cost if corr.delivery_cost is not None else item.delivery_cost
                        ),
                        additional_cost=(
                            corr.additional_cost
                            if corr.additional_cost is not None
                            else item.additional_cost
                        ),
                        currency=item.currency,
                        confidence=1.0,
                        source_note=item.source_note,
                    ),
                    trust_label=TrustState.USER_PROVIDED,
                    item_id=item.id,
                )
                # Preserve original document values for audit even after correction.
                rebuilt = rebuilt.model_copy(
                    update={
                        "original_quantity": item.original_quantity,
                        "original_unit": item.original_unit,
                        "original_unit_price": item.original_unit_price,
                        "confirmed": True,
                    }
                )
                updated_items.append(rebuilt)
                if rebuilt.review_reasons:
                    remaining_reasons.extend(
                        f"{rebuilt.material_name}: {reason}" for reason in rebuilt.review_reasons
                    )
            else:
                confirmed_item = item.model_copy(update={"confirmed": True})
                updated_items.append(confirmed_item)
                if item.original_quantity is None or item.original_unit_price is None:
                    remaining_reasons.append(
                        f"{item.material_name}: jumlah dan harga wajib diisi sebelum valid."
                    )

        if not updated_items:
            raise QuotationValidationError("Quotation has no line items to confirm.")
        if remaining_reasons:
            raise QuotationValidationError(
                "Quotation still has unresolved fields: " + "; ".join(remaining_reasons)
            )

        now = _utcnow()
        status = (
            QuotationStatus.EXPIRED
            if current.valid_until is not None and current.valid_until < now.date()
            else QuotationStatus.VALID
        )
        updated = current.model_copy(
            update={
                "items": updated_items,
                "status": status,
                "needs_review": False,
                "review_reasons": [],
                "confirmed_by": payload.confirmed_by.strip(),
                "confirmed_at": now,
                "notes": _clean_text(payload.note) or current.notes,
                "updated_at": now,
            }
        )
        return self._repository.save(updated)

    def reject_quotation(
        self,
        quotation_id: str,
        *,
        reason: str,
        role: UserRole,
    ) -> QuotationRecord:
        self._require_write_access(role)
        current = self._get_or_raise(quotation_id)
        updated = current.model_copy(
            update={
                "status": QuotationStatus.REJECTED,
                "needs_review": False,
                "rejection_reason": reason.strip(),
                "updated_at": _utcnow(),
            }
        )
        return self._repository.save(updated)
