from datetime import UTC, datetime
from threading import Lock
from uuid import uuid4

from app.repositories.supplier import SupplierRepository
from app.schemas.common import TrustState, UserRole, can_manage_suppliers
from app.schemas.integrations import (
    ExternalSearchHit,
    ExternalSearchRequest,
    ExternalSearchResponse,
    RfqDeliveryStatus,
    RfqSendRecord,
    RfqSendRequest,
)

# Only explicitly authorized external providers may be queried (FR-23).
AUTHORIZED_EXTERNAL_PROVIDERS: dict[str, dict[str, str]] = {
    "katalog-bina-konstruksi": {
        "name": "Katalog Bina Konstruksi (Simulasi Berizin)",
        "url": "https://directory.tendermate.example/bina-konstruksi",
    }
}


class IntegrationPermissionError(PermissionError):
    """Raised when a read-only role attempts to send outbound RFQs."""


def _utcnow() -> datetime:
    return datetime.now(UTC)


class IntegrationService:
    """Optional external discovery (FR-23) and outbound RFQ delivery (FR-24)."""

    def __init__(self, supplier_repository: SupplierRepository) -> None:
        self._lock = Lock()
        self._supplier_repository = supplier_repository
        self._rfq_logs: dict[str, RfqSendRecord] = {}

    def search_suppliers_with_external(
        self,
        payload: ExternalSearchRequest,
    ) -> ExternalSearchResponse:
        now = _utcnow()
        query_key = payload.query.strip().casefold()
        area_key = payload.area.strip().casefold() if payload.area else None
        category_key = payload.category.strip().casefold() if payload.category else None

        # Always collect matching internal supplier records as fallback baseline.
        internal_hits: list[ExternalSearchHit] = []
        for sup in self._supplier_repository.list_all():
            if sup.archived:
                continue
            if area_key and not any(a.casefold() == area_key for a in sup.service_areas):
                continue
            if category_key and not any(c.casefold() == category_key for c in sup.categories):
                continue
            haystack = " ".join(
                [sup.name, sup.tagline, *sup.service_areas, *sup.categories]
            ).casefold()
            if query_key not in haystack:
                continue
            internal_hits.append(
                ExternalSearchHit(
                    name=sup.name,
                    area=", ".join(sup.service_areas),
                    category=", ".join(sup.categories),
                    source_type="internal",
                    source_name=sup.source_label,
                    reference_url=None,
                    trust_label=sup.trust_status,
                    retrieved_at=now,
                )
            )

        provider_id = payload.provider_id
        if not provider_id:
            return ExternalSearchResponse(
                query=payload.query,
                provider_used=None,
                external_available=False,
                fallback_used=True,
                warning="Konektor eksternal tidak dipilih; menampilkan data internal.",
                results=internal_hits,
                retrieved_at=now,
            )

        provider = AUTHORIZED_EXTERNAL_PROVIDERS.get(provider_id)
        if provider is None:
            return ExternalSearchResponse(
                query=payload.query,
                provider_used=provider_id,
                external_available=False,
                fallback_used=True,
                warning=(
                    f"Penyedia eksternal '{provider_id}' tidak memiliki izin akses; "
                    "mengembalikan hasil internal."
                ),
                results=internal_hits,
                retrieved_at=now,
            )

        if payload.simulate_provider_down:
            return ExternalSearchResponse(
                query=payload.query,
                provider_used=provider_id,
                external_available=False,
                fallback_used=True,
                warning=(
                    f"Penyedia eksternal '{provider['name']}' sedang tidak tersedia; "
                    "mengembalikan hasil internal."
                ),
                results=internal_hits,
                retrieved_at=now,
            )

        external_hit = ExternalSearchHit(
            name=f"[Eksternal] Mitra {payload.category or 'Konstruksi'} {payload.area or 'Nasional'}",
            area=payload.area,
            category=payload.category,
            source_type="external",
            source_name=provider["name"],
            reference_url=f"{provider['url']}?q={payload.query}",
            trust_label=TrustState.SUPPLIER_CLAIM,
            retrieved_at=now,
        )
        return ExternalSearchResponse(
            query=payload.query,
            provider_used=provider_id,
            external_available=True,
            fallback_used=False,
            warning=None,
            results=[*internal_hits, external_hit],
            retrieved_at=now,
        )

    def send_rfq(self, payload: RfqSendRequest, *, role: UserRole) -> RfqSendRecord:
        if not can_manage_suppliers(role):
            raise IntegrationPermissionError("Viewer role cannot send outbound RFQs.")
        now = _utcnow()
        draft_text = (
            f"TO: {payload.recipient_email}\n"
            f"SUBJECT: {payload.subject}\n"
            f"PROJECT: {payload.project_id}\n\n"
            f"{payload.body}"
        )

        # FR-24 & BR-10: no approval -> never send externally.
        if not payload.approved:
            record = RfqSendRecord(
                id=f"rfq-{uuid4().hex[:10]}",
                project_id=payload.project_id,
                supplier_id=payload.supplier_id,
                recipient_email=payload.recipient_email,
                channel=payload.channel,
                subject=payload.subject,
                status=RfqDeliveryStatus.BLOCKED_NO_APPROVAL,
                provider_message_id=None,
                downloadable_draft=draft_text,
                approved=False,
                approved_by=None,
                error_message="Pengiriman RFQ memerlukan persetujuan manusia terlebih dahulu.",
                created_at=now,
            )
        elif not payload.channel_enabled:
            record = RfqSendRecord(
                id=f"rfq-{uuid4().hex[:10]}",
                project_id=payload.project_id,
                supplier_id=payload.supplier_id,
                recipient_email=payload.recipient_email,
                channel=payload.channel,
                subject=payload.subject,
                status=RfqDeliveryStatus.DRAFT_ONLY,
                provider_message_id=None,
                downloadable_draft=draft_text,
                approved=True,
                approved_by=payload.approved_by,
                error_message="Kanal pengiriman belum aktif; draf siap diunduh disediakan.",
                created_at=now,
            )
        elif payload.simulate_failure:
            record = RfqSendRecord(
                id=f"rfq-{uuid4().hex[:10]}",
                project_id=payload.project_id,
                supplier_id=payload.supplier_id,
                recipient_email=payload.recipient_email,
                channel=payload.channel,
                subject=payload.subject,
                status=RfqDeliveryStatus.FAILED,
                provider_message_id=None,
                downloadable_draft=draft_text,
                approved=True,
                approved_by=payload.approved_by,
                error_message="Pengiriman gagal pada penyedia kanal (simulasi).",
                created_at=now,
            )
        elif payload.simulate_missing_provider_receipt:
            # PRD §4.8: accepted without delivery confirmation -> SENT_UNCONFIRMED.
            record = RfqSendRecord(
                id=f"rfq-{uuid4().hex[:10]}",
                project_id=payload.project_id,
                supplier_id=payload.supplier_id,
                recipient_email=payload.recipient_email,
                channel=payload.channel,
                subject=payload.subject,
                status=RfqDeliveryStatus.SENT_UNCONFIRMED,
                provider_message_id=None,
                downloadable_draft=draft_text,
                approved=True,
                approved_by=payload.approved_by,
                error_message="Penyedia tidak mengembalikan ID bukti kirim.",
                created_at=now,
            )
        else:
            record = RfqSendRecord(
                id=f"rfq-{uuid4().hex[:10]}",
                project_id=payload.project_id,
                supplier_id=payload.supplier_id,
                recipient_email=payload.recipient_email,
                channel=payload.channel,
                subject=payload.subject,
                status=RfqDeliveryStatus.SENT_CONFIRMED,
                provider_message_id=f"msg-{uuid4().hex[:12]}",
                downloadable_draft=None,
                approved=True,
                approved_by=payload.approved_by,
                error_message=None,
                created_at=now,
            )

        with self._lock:
            self._rfq_logs[record.id] = record.model_copy(deep=True)
        return record

    def list_rfq_logs(self, *, project_id: str | None = None) -> list[RfqSendRecord]:
        with self._lock:
            return [
                r.model_copy(deep=True)
                for r in self._rfq_logs.values()
                if project_id is None or r.project_id == project_id
            ]
