from threading import Lock
from typing import Protocol

from app.schemas.quotation import QuotationRecord


class QuotationRepository(Protocol):
    """Storage abstraction for quotations and original document bytes."""

    def list_all(self) -> list[QuotationRecord]: ...

    def get(self, quotation_id: str) -> QuotationRecord | None: ...

    def save(
        self,
        quotation: QuotationRecord,
        document_bytes: bytes | None = None,
    ) -> QuotationRecord: ...

    def get_document_bytes(self, quotation_id: str) -> bytes | None: ...


class InMemoryQuotationRepository:
    """Thread-safe in-memory quotation store with immutable original file bytes."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._items: dict[str, QuotationRecord] = {}
        self._documents: dict[str, bytes] = {}

    def list_all(self) -> list[QuotationRecord]:
        with self._lock:
            return [item.model_copy(deep=True) for item in self._items.values()]

    def get(self, quotation_id: str) -> QuotationRecord | None:
        with self._lock:
            record = self._items.get(quotation_id)
            return record.model_copy(deep=True) if record is not None else None

    def save(
        self,
        quotation: QuotationRecord,
        document_bytes: bytes | None = None,
    ) -> QuotationRecord:
        with self._lock:
            self._items[quotation.id] = quotation.model_copy(deep=True)
            if document_bytes is not None:
                self._documents[quotation.id] = bytes(document_bytes)
            return quotation.model_copy(deep=True)

    def get_document_bytes(self, quotation_id: str) -> bytes | None:
        with self._lock:
            raw = self._documents.get(quotation_id)
            return bytes(raw) if raw is not None else None
