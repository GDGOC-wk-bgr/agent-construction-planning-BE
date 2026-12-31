from datetime import UTC, datetime
from threading import Lock
from typing import Protocol

from app.schemas.common import TrustState
from app.schemas.supplier import SupplierProductOffer, SupplierRecord


class SupplierRepository(Protocol):
    """Storage abstraction so in-memory seed data can be swapped for PostgreSQL."""

    def list_all(self) -> list[SupplierRecord]: ...

    def get(self, supplier_id: str) -> SupplierRecord | None: ...

    def save(self, supplier: SupplierRecord) -> SupplierRecord: ...

    def delete(self, supplier_id: str) -> bool: ...


def _seed_suppliers() -> list[SupplierRecord]:
    base_time = datetime(2026, 12, 28, 8, 0, tzinfo=UTC)
    return [
        SupplierRecord(
            id="sup-bogor-jaya",
            name="TB Bogor Jaya Material",
            tagline="Distributor resmi semen, bata ringan, dan baja ringan area Bogor Raya.",
            service_areas=["Bogor", "Depok"],
            categories=["Semen", "Bata Ringan", "Baja Ringan"],
            trust_status=TrustState.VERIFIED,
            shortlisted=True,
            source_label="Verifikasi dokumen legalitas dan faktur uji internal",
            updated_at=base_time,
            verified_at=base_time,
            is_stale=False,
            contact_person="Budi Santoso",
            phone="0812-8000-1122",
            email="sales@bogorjaya.example",
            address="Jl. Raya Pajajaran No. 45, Bogor",
            delivery_coverage="Bogor Kota, Kabupaten Bogor, dan Depok (H+1)",
            delivery_trust=TrustState.VERIFIED,
            supporting_docs=["NIB Terverifikasi", "Surat Keagenan Resmi"],
            performance_summary="Tercatat 3 pengiriman tepat waktu pada proyek percontohan.",
            products=[
                SupplierProductOffer(
                    id="prod-bj-semen-50kg",
                    name="Semen Portland PCC 50 kg",
                    unit_price=68000,
                    unit="sak",
                    evidence="Faktur penawaran resmi Desember 2026",
                    evidence_trust=TrustState.VERIFIED,
                    source_updated_at=base_time,
                ),
            ],
        ),
        SupplierRecord(
            id="sup-cibinong-prima",
            name="CV Cibinong Prima Coating",
            tagline="Spesialis cat eksterior dan waterproofing untuk iklim hujan tinggi.",
            service_areas=["Bogor", "Cibinong", "Bekasi"],
            categories=["Waterproofing", "Cat Eksterior"],
            trust_status=TrustState.SUPPLIER_CLAIM,
            shortlisted=False,
            source_label="Brosur digital dan klaim harga dari pemasok",
            updated_at=base_time,
            is_stale=False,
            contact_person="Rina Wulandari",
            phone="0813-7744-9900",
            email="order@cibinongprima.example",
            address="Kawasan Niaga Cibinong Blok B-12",
            delivery_coverage="Bogor dan Bekasi (estimasi 2 hari kerja)",
            delivery_trust=TrustState.SUPPLIER_CLAIM,
            supporting_docs=["Katalog Produk 2026 (belum terverifikasi)"],
            performance_summary=None,
            products=[
                SupplierProductOffer(
                    id="prod-cp-wp-20kg",
                    name="Waterproofing Elastomeric 20 kg",
                    unit_price=425000,
                    unit="pail",
                    evidence="Klaim harga WhatsApp pemasok",
                    evidence_trust=TrustState.SUPPLIER_CLAIM,
                    source_updated_at=base_time,
                ),
            ],
        ),
        SupplierRecord(
            id="sup-bandung-metal",
            name="PT Bandung Metal Utama",
            tagline="Pabrikan atap spandek dan rangka baja ringan wilayah Jawa Barat.",
            service_areas=["Bandung", "Cimahi"],
            categories=["Atap", "Baja Ringan"],
            trust_status=TrustState.STALE,
            shortlisted=False,
            source_label="Arsip daftar harga kuartal sebelumnya",
            updated_at=datetime(2026, 9, 15, 9, 30, tzinfo=UTC),
            is_stale=True,
            contact_person=None,
            phone="022-7001-2233",
            email=None,
            address="Jl. Soekarno-Hatta No. 210, Bandung",
            delivery_coverage=None,
            delivery_trust=TrustState.UNKNOWN,
            supporting_docs=[],
            performance_summary=None,
            products=[],
        ),
    ]


class InMemorySupplierRepository:
    """Thread-safe in-memory repository for MVP development and testing."""

    def __init__(self, initial_items: list[SupplierRecord] | None = None) -> None:
        self._lock = Lock()
        seed = initial_items if initial_items is not None else _seed_suppliers()
        self._items: dict[str, SupplierRecord] = {item.id: item.model_copy(deep=True) for item in seed}

    def list_all(self) -> list[SupplierRecord]:
        with self._lock:
            return [item.model_copy(deep=True) for item in self._items.values()]

    def get(self, supplier_id: str) -> SupplierRecord | None:
        with self._lock:
            record = self._items.get(supplier_id)
            return record.model_copy(deep=True) if record is not None else None

    def save(self, supplier: SupplierRecord) -> SupplierRecord:
        with self._lock:
            self._items[supplier.id] = supplier.model_copy(deep=True)
            return supplier.model_copy(deep=True)

    def delete(self, supplier_id: str) -> bool:
        with self._lock:
            return self._items.pop(supplier_id, None) is not None
