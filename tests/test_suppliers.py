import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.fixture
def client():
    config = Settings(_env_file=None, cors_origins=["http://127.0.0.1:3000"])
    with TestClient(create_app(config)) as test_client:
        yield test_client


def test_list_suppliers_and_filter_by_area_category_and_trust(client):
    response = client.get("/api/v1/suppliers")
    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 3
    assert "Bogor" in body["available_areas"]
    assert "Bandung" in body["available_areas"]

    # Only suppliers matching ALL filters should appear (FR-07 acceptance test).
    filtered = client.get(
        "/api/v1/suppliers",
        params={
            "area": "Bogor",
            "category": "Semen",
            "trust_status": "verified",
        },
    )
    assert filtered.status_code == 200
    items = filtered.json()["items"]
    assert len(items) == 1
    assert items[0]["id"] == "sup-bogor-jaya"

    # Supplier outside Bogor must not match Bogor filter.
    outside = client.get("/api/v1/suppliers", params={"area": "Bogor", "category": "Atap"})
    assert outside.status_code == 200
    assert outside.json()["total"] == 0


def test_create_supplier_preserves_unknown_fields_and_user_provided_label(client):
    response = client.post(
        "/api/v1/suppliers",
        json={
            "name": "UD Sinar Karya",
            "service_areas": ["Bogor", "bogor", "Sentul"],
            "categories": ["Waterproofing"],
        },
    )
    assert response.status_code == 201
    created = response.json()
    assert created["trust_status"] == "user_provided"
    assert created["delivery_coverage"] is None
    assert created["delivery_trust"] == "unknown"
    assert created["verified_at"] is None
    assert created["is_stale"] is False
    # Case-insensitive duplicate areas are deduplicated.
    assert created["service_areas"] == ["Bogor", "Sentul"]

    detail = client.get(f"/api/v1/suppliers/{created['id']}")
    assert detail.status_code == 200
    assert detail.json()["name"] == "UD Sinar Karya"


def test_update_verify_shortlist_and_add_product_flow(client):
    created = client.post(
        "/api/v1/suppliers",
        json={
            "name": "CV Mandiri Atap",
            "service_areas": ["Depok"],
            "categories": ["Atap"],
            "delivery_coverage": "Jabodetabek",
        },
    ).json()
    supplier_id = created["id"]
    assert created["delivery_trust"] == "user_provided"

    updated = client.patch(
        f"/api/v1/suppliers/{supplier_id}",
        json={"phone": "0811-2233-4455", "delivery_coverage": "  "},
    )
    assert updated.status_code == 200
    assert updated.json()["phone"] == "0811-2233-4455"
    assert updated.json()["delivery_coverage"] is None
    assert updated.json()["delivery_trust"] == "unknown"

    shortlisted = client.post(
        f"/api/v1/suppliers/{supplier_id}/shortlist",
        json={"shortlisted": True},
    )
    assert shortlisted.status_code == 200
    assert shortlisted.json()["shortlisted"] is True

    verified = client.post(
        f"/api/v1/suppliers/{supplier_id}/verify",
        json={"source_label": "Verifikasi NIB dan surat keagenan"},
    )
    assert verified.status_code == 200
    assert verified.json()["trust_status"] == "verified"
    assert verified.json()["verified_at"] is not None
    assert verified.json()["source_label"] == "Verifikasi NIB dan surat keagenan"

    with_product = client.post(
        f"/api/v1/suppliers/{supplier_id}/products",
        json={
            "name": "Spandek Pasir 0.3mm",
            "unit_price": 75000,
            "unit": "meter",
            "evidence": "Penawaran email 30 Des 2026",
            "evidence_trust": "supplier_claim",
        },
    )
    assert with_product.status_code == 201
    products = with_product.json()["products"]
    assert len(products) == 1
    assert products[0]["evidence_trust"] == "supplier_claim"
    assert products[0]["unit_price"] == 75000


def test_archive_and_delete_supplier(client):
    archived = client.post(
        "/api/v1/suppliers/sup-bandung-metal/archive",
        json={"reason": "Harga sudah kedaluwarsa"},
    )
    assert archived.status_code == 200
    assert archived.json()["archived"] is True
    assert archived.json()["archive_reason"] == "Harga sudah kedaluwarsa"

    active_list = client.get("/api/v1/suppliers").json()
    assert all(item["id"] != "sup-bandung-metal" for item in active_list["items"])

    with_archived = client.get("/api/v1/suppliers", params={"include_archived": True}).json()
    assert any(item["id"] == "sup-bandung-metal" for item in with_archived["items"])

    deleted = client.delete("/api/v1/suppliers/sup-bandung-metal")
    assert deleted.status_code == 204
    assert client.get("/api/v1/suppliers/sup-bandung-metal").status_code == 404


def test_viewer_role_is_read_only(client):
    headers = {"X-User-Role": "viewer"}
    assert client.get("/api/v1/suppliers", headers=headers).status_code == 200

    assert (
        client.post(
            "/api/v1/suppliers",
            headers=headers,
            json={
                "name": "Unauthorized Supplier",
                "service_areas": ["Bogor"],
                "categories": ["Semen"],
            },
        ).status_code
        == 403
    )
    assert (
        client.patch(
            "/api/v1/suppliers/sup-bogor-jaya",
            headers=headers,
            json={"phone": "0800"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/suppliers/sup-bogor-jaya/verify",
            headers=headers,
            json={"source_label": "manual"},
        ).status_code
        == 403
    )
    assert client.delete("/api/v1/suppliers/sup-bogor-jaya", headers=headers).status_code == 403


def test_missing_supplier_returns_404(client):
    assert client.get("/api/v1/suppliers/does-not-exist").status_code == 404
