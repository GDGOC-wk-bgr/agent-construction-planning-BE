import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.fixture
def client():
    config = Settings(_env_file=None, cors_origins=["http://127.0.0.1:3000"])
    with TestClient(create_app(config)) as test_client:
        yield test_client


def _create_and_confirm(client: TestClient, payload: dict) -> dict:
    created = client.post("/api/v1/quotations", json=payload)
    assert created.status_code == 201
    q_id = created.json()["id"]
    confirmed = client.post(
        f"/api/v1/quotations/{q_id}/confirm",
        json={"confirmed_by": "Fajar Kusuma"},
    )
    assert confirmed.status_code == 200
    return confirmed.json()


def test_total_landed_cost_exact_calculation_and_unknown_delivery(client):
    # Testing BE FR-11: subtotal 100,000 + delivery 15,000 + additional 5,000 = 120,000.
    _create_and_confirm(
        client,
        {
            "supplier_id": "sup-bogor-jaya",
            "valid_until": "2027-02-01",
            "delivery_days": 1,
            "warranty_terms": "Garansi pabrik 1 tahun",
            "items": [
                {
                    "material_name": "Semen PCC",
                    "category": "Semen",
                    "specification": "SNI 7064",
                    "quantity": 10,
                    "unit": "sak",
                    "unit_price": 10000,
                    "delivery_cost": 15000,
                    "additional_cost": 5000,
                }
            ],
        },
    )

    # Missing delivery_cost MUST NOT be treated as free (0).
    _create_and_confirm(
        client,
        {
            "supplier_id": "sup-cibinong-prima",
            "valid_until": "2027-02-01",
            "items": [
                {
                    "material_name": "Semen PCC",
                    "category": "Semen",
                    "specification": "SNI 7064",
                    "quantity": 10,
                    "unit": "zak",  # alias -> sak (comparable!)
                    "unit_price": 9500,
                    "delivery_cost": None,
                    "additional_cost": 0,
                }
            ],
        },
    )

    response = client.post(
        "/api/v1/comparisons/suppliers",
        json={
            "material_name": "Semen PCC",
            "category": "Semen",
            "required_specification": "SNI 7064",
            "required_quantity": 10,
            "required_unit": "sak",
            "delivery_area": "Bogor",
            "require_valid_status": True,
            "as_of_date": "2026-12-31",
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["lowest_price_is_auto_best"] is False
    assert body["has_non_comparable_units"] is False
    assert len(body["eligible_offers"]) == 2
    assert len(body["ineligible_offers"]) == 0

    complete = next(
        o for o in body["eligible_offers"] if o["supplier_id"] == "sup-bogor-jaya"
    )
    assert complete["subtotal"] == 100000
    assert complete["delivery_cost"] == 15000
    assert complete["additional_cost"] == 5000
    assert complete["total_landed_cost"] == 120000
    assert complete["has_unknown_costs"] is False
    assert complete["unknown_cost_components"] == []

    incomplete = next(
        o for o in body["eligible_offers"] if o["supplier_id"] == "sup-cibinong-prima"
    )
    assert incomplete["subtotal"] == 95000
    assert incomplete["delivery_cost"] is None
    assert incomplete["has_unknown_costs"] is True
    assert "delivery_cost" in incomplete["unknown_cost_components"]
    assert any("tidak dianggap gratis" in a for a in incomplete["assumptions"])
    # Complete-cost offer appears first despite higher subtotal.
    assert body["eligible_offers"][0]["supplier_id"] == "sup-bogor-jaya"


def test_hard_constraints_and_non_comparable_units_flagged(client):
    # Outside Bogor service area (Bandung supplier).
    _create_and_confirm(
        client,
        {
            "supplier_id": "sup-bandung-metal",
            "valid_until": "2027-02-01",
            "items": [
                {
                    "material_name": "Waterproofing",
                    "specification": "Elastomeric",
                    "quantity": 5,
                    "unit": "pail",
                    "unit_price": 300000,
                    "delivery_cost": 50000,
                    "additional_cost": 0,
                }
            ],
        },
    )

    # Non-comparable unit (kg vs pail) inside Bogor.
    _create_and_confirm(
        client,
        {
            "supplier_id": "sup-bogor-jaya",
            "valid_until": "2027-02-01",
            "items": [
                {
                    "material_name": "Waterproofing",
                    "specification": "Elastomeric",
                    "quantity": 20,
                    "unit": "kg",
                    "unit_price": 25000,
                    "delivery_cost": 10000,
                    "additional_cost": 0,
                }
            ],
        },
    )

    # Expired offer inside Bogor with matching unit.
    client.post(
        "/api/v1/quotations",
        json={
            "supplier_id": "sup-cibinong-prima",
            "valid_until": "2026-01-01",
            "items": [
                {
                    "material_name": "Waterproofing",
                    "specification": "Elastomeric",
                    "quantity": 5,
                    "unit": "pail",
                    "unit_price": 350000,
                    "delivery_cost": 10000,
                    "additional_cost": 0,
                }
            ],
        },
    )

    response = client.post(
        "/api/v1/comparisons/suppliers",
        json={
            "material_name": "Waterproofing",
            "required_specification": "Elastomeric",
            "required_quantity": 5,
            "required_unit": "pail",
            "delivery_area": "Bogor",
            "require_valid_status": True,
            "require_supporting_doc": True,
            "as_of_date": "2026-12-31",
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert body["has_non_comparable_units"] is True
    assert len(body["eligible_offers"]) == 0
    assert len(body["ineligible_offers"]) == 3

    by_supplier = {o["supplier_id"]: o for o in body["ineligible_offers"]}
    assert any("wilayah" in r for r in by_supplier["sup-bandung-metal"]["disqualification_reasons"])
    assert any(
        "Dokumen" in r for r in by_supplier["sup-bandung-metal"]["disqualification_reasons"]
    )
    assert by_supplier["sup-bogor-jaya"]["comparable_unit"] is False
    assert any(
        "Satuan tidak setara" in r for r in by_supplier["sup-bogor-jaya"]["disqualification_reasons"]
    )
    assert any(
        "berakhir" in r for r in by_supplier["sup-cibinong-prima"]["disqualification_reasons"]
    )
