import hashlib

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.fixture
def client():
    config = Settings(_env_file=None, cors_origins=["http://127.0.0.1:3000"])
    with TestClient(create_app(config)) as test_client:
        yield test_client


def test_normalize_equivalent_units_consistently(client):
    # Compare two equivalent weight units: ton vs kg (FR-08 Testing BE criterion).
    q_ton = client.post(
        "/api/v1/quotations",
        json={
            "supplier_id": "sup-bogor-jaya",
            "reference_number": "Q-TON-01",
            "valid_until": "2027-01-31",
            "items": [
                {
                    "material_name": "Pasir Cor",
                    "category": "Agregat",
                    "quantity": 2,
                    "unit": "ton",
                    "unit_price": 1500000,
                }
            ],
        },
    )
    assert q_ton.status_code == 201
    item_ton = q_ton.json()["items"][0]
    assert item_ton["original_quantity"] == 2
    assert item_ton["original_unit"] == "ton"
    assert item_ton["original_unit_price"] == 1500000
    assert item_ton["normalized_quantity"] == 2000
    assert item_ton["normalized_unit"] == "kg"
    assert item_ton["normalized_unit_price"] == 1500
    assert item_ton["subtotal"] == 3000000
    assert q_ton.json()["status"] == "received"
    assert q_ton.json()["needs_review"] is False

    q_kg = client.post(
        "/api/v1/quotations",
        json={
            "supplier_id": "sup-cibinong-prima",
            "reference_number": "Q-KG-01",
            "valid_until": "2027-01-31",
            "items": [
                {
                    "material_name": "Pasir Cor",
                    "category": "Agregat",
                    "quantity": 500,
                    "unit": "kg",
                    "unit_price": 1400,
                }
            ],
        },
    )
    assert q_kg.status_code == 201
    item_kg = q_kg.json()["items"][0]
    assert item_kg["normalized_unit"] == item_ton["normalized_unit"] == "kg"
    assert item_kg["normalized_unit_price"] == 1400


def test_ambiguous_unit_and_low_confidence_held_for_review(client):
    response = client.post(
        "/api/v1/quotations",
        json={
            "supplier_id": "sup-bogor-jaya",
            "valid_until": "2027-02-01",
            "items": [
                {
                    "material_name": "Batu Kali",
                    "quantity": 3,
                    "unit": "gerobak",
                    "unit_price": 250000,
                    "confidence": 0.55,
                }
            ],
        },
    )
    assert response.status_code == 201
    body = response.json()
    assert body["status"] == "needs_review"
    assert body["needs_review"] is True
    assert len(body["review_reasons"]) >= 2

    # Confirming with a correction resolves review while preserving original values.
    item_id = body["items"][0]["id"]
    confirmed = client.post(
        f"/api/v1/quotations/{body['id']}/confirm",
        json={
            "confirmed_by": "Fajar Kusuma",
            "corrections": [{"item_id": item_id, "unit": "m3", "quantity": 1.5}],
        },
    )
    assert confirmed.status_code == 200
    conf_body = confirmed.json()
    assert conf_body["status"] == "valid"
    assert conf_body["needs_review"] is False
    assert conf_body["confirmed_by"] == "Fajar Kusuma"
    conf_item = conf_body["items"][0]
    assert conf_item["original_unit"] == "gerobak"
    assert conf_item["original_quantity"] == 3
    assert conf_item["normalized_unit"] == "m3"
    assert conf_item["normalized_quantity"] == 1.5
    assert conf_item["confirmed"] is True


def test_upload_csv_preserves_original_file_and_extracts_items(client):
    csv_content = (
        "material_name,category,quantity,unit,unit_price,delivery_cost\n"
        "Semen PCC 50kg,Semen,100,zak,67000,150000\n"
        "Cat Eksterior,Cat Eksterior,2,pail,,\n"
    ).encode("utf-8")
    expected_sha = hashlib.sha256(csv_content).hexdigest()

    upload = client.post(
        "/api/v1/quotations/upload",
        data={
            "supplier_id": "sup-bogor-jaya",
            "reference_number": "CSV-001",
            "valid_until": "2027-01-31",
        },
        files={"file": ("penawaran_des2026.csv", csv_content, "text/csv")},
    )
    assert upload.status_code == 201
    body = upload.json()
    assert body["document"]["filename"] == "penawaran_des2026.csv"
    assert body["document"]["sha256"] == expected_sha
    assert body["status"] == "needs_review"  # second item misses unit_price
    assert body["items"][0]["normalized_unit"] == "sak"  # zak alias -> sak
    assert body["items"][0]["delivery_cost"] == 150000
    assert body["items"][1]["delivery_cost"] is None  # unknown, not 0

    download = client.get(f"/api/v1/quotations/{body['id']}/document")
    assert download.status_code == 200
    assert download.content == csv_content
    assert download.headers["x-document-sha256"] == expected_sha


def test_viewer_cannot_create_or_confirm_quotation(client):
    headers = {"X-User-Role": "viewer"}
    assert client.get("/api/v1/quotations", headers=headers).status_code == 200

    denied = client.post(
        "/api/v1/quotations",
        headers=headers,
        json={
            "supplier_id": "sup-bogor-jaya",
            "items": [{"material_name": "Semen", "quantity": 1, "unit": "sak", "unit_price": 70000}],
        },
    )
    assert denied.status_code == 403


def test_unknown_supplier_and_reject_flow(client):
    missing_supplier = client.post(
        "/api/v1/quotations",
        json={
            "supplier_id": "sup-nonexistent",
            "items": [{"material_name": "Semen", "quantity": 1, "unit": "sak", "unit_price": 70000}],
        },
    )
    assert missing_supplier.status_code == 422

    created = client.post(
        "/api/v1/quotations",
        json={
            "supplier_id": "sup-bogor-jaya",
            "items": [{"material_name": "Semen", "quantity": 10, "unit": "sak", "unit_price": 70000}],
        },
    ).json()
    rejected = client.post(
        f"/api/v1/quotations/{created['id']}/reject",
        json={"reason": "Harga melewati anggaran"},
    )
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"
    assert rejected.json()["rejection_reason"] == "Harga melewati anggaran"
