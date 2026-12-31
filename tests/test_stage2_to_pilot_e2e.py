import time
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.session import engine, get_db
from app.main import create_app


@pytest.fixture
def db_session():
    connection = engine.connect()
    outer_tx = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        outer_tx.rollback()
        connection.close()


@pytest.fixture
def client(db_session: Session):
    config = Settings(_env_file=None, cors_origins=["http://127.0.0.1:3000"])
    app = create_app(config)
    app.dependency_overrides[get_db] = lambda: db_session
    with TestClient(app) as test_client:
        yield test_client


def _auth_headers(client: TestClient, email: str) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "full_name": "E2E Tester",
            "password": "secret-password",
            "persona": "HOMEOWNER",
        },
    )
    assert resp.status_code == 201
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


def test_e2e_geo_catalog_evaluation_approval_audit_and_export(client: TestClient):
    headers = _auth_headers(client, f"e2e-{uuid.uuid4().hex[:8]}@example.com")

    # 1. Create project
    proj = client.post(
        "/api/v1/projects",
        json={
            "name": "Renovasi Rumah Keluarga A",
            "project_type": "Renovasi rumah",
            "total_budget": "200000000",
        },
        headers=headers,
    ).json()
    project_id = proj["id"]

    # 2. FR-03 Geo location & profile (leave soil_condition empty -> reported as missing)
    loc_resp = client.put(
        f"/api/v1/projects/{project_id}/geo/location",
        json={
            "address": "Bogor, Jawa Barat",
            "city": "Bogor",
            "province": "Jawa Barat",
            "latitude": "-6.597100",
            "longitude": "106.806000",
            "source": "USER_PROVIDED",
        },
        headers=headers,
    )
    assert loc_resp.status_code == 200

    geo_resp = client.post(
        f"/api/v1/projects/{project_id}/geo/profile",
        json={
            "attributes": {
                "elevation_mdpl": 265,
                "climate_zone": "Tropis Basah",
                "annual_rainfall_mm": 3800,
                "relative_humidity_pct": 82,
                "avg_temperature_c": "24-31",
                "salinity_risk": "Rendah",
                "flood_risk": "Sedang",
            },
            "provider": "Dataset Iklim Regional",
            "trust_label": "ESTIMATED",
            "confidence": "0.85",
        },
        headers=headers,
    )
    assert geo_resp.status_code == 201
    assert "soil_condition" in geo_resp.json()["missing_attributes"]

    # 3. FR-06 Document, Catalog Materials, and Tests
    doc = client.post(
        f"/api/v1/projects/{project_id}/documents",
        json={
            "file_name": "sertifikat-sni-7064.pdf",
            "content_type": "application/pdf",
            "storage_path": "docs/sertifikat-sni-7064.pdf",
            "sha256": "a" * 64,
            "trust_label": "VERIFIED",
            "source_ref": "SNI-7064-CERT",
        },
        headers=headers,
    ).json()

    mat_ok = client.post(
        "/api/v1/materials/catalog",
        json={
            "name": "Semen Tiga Roda PCC 50 kg",
            "category": "Semen & Perekat",
            "unit": "sak",
            "specifications": {"type": "PCC", "weight_kg": 50},
            "standards": ["SNI 7064"],
            "trust_label": "VERIFIED",
            "source_ref": "Katalog Resmi",
        },
        headers=headers,
    ).json()

    test_resp = client.post(
        f"/api/v1/materials/catalog/{mat_ok['id']}/tests",
        json={
            "test_name": "Kuat Tekan 28 Hari",
            "standard_code": "SNI 7064",
            "result_summary": "Lulus",
            "passed": True,
            "evidence_document_id": doc["id"],
            "trust_label": "VERIFIED",
        },
        headers=headers,
    )
    assert test_resp.status_code == 201

    mat_fail = client.post(
        "/api/v1/materials/catalog",
        json={
            "name": "Semen Mortar Non-Struktural",
            "category": "Semen & Perekat",
            "unit": "sak",
            "specifications": {"type": "Non-structural"},
            "standards": [],
            "trust_label": "SUPPLIER_CLAIM",
        },
        headers=headers,
    ).json()
    assert "standards" in mat_fail["missing_critical_fields"]

    # 4. FR-04 Material Requirement
    req = client.post(
        f"/api/v1/projects/{project_id}/materials",
        json={
            "material_id": mat_ok["id"],
            "name": "Semen 50 kg",
            "category": "Semen & Perekat",
            "quantity": "200",
            "unit": "sak",
            "estimated_unit_price": "60000",
            "required_specs": {"sni": "SNI 7064"},
        },
        headers=headers,
    ).json()

    # 5. FR-09 & FR-10 Eligibility Gate + Weighted Scoring (35/25/20/10/10)
    t0 = time.perf_counter()
    eval_resp = client.post(
        f"/api/v1/projects/{project_id}/evaluations/run",
        json={
            "material_requirement_id": req["id"],
            "candidates": [
                {"material_id": mat_ok["id"], "unit_price": "59500", "delivery_days": 3},
                {"material_id": mat_fail["id"], "unit_price": "45000"},
            ],
        },
        headers=headers,
    )
    elapsed_sec = time.perf_counter() - t0
    assert eval_resp.status_code == 201, eval_resp.text
    assert elapsed_sec < 2.0  # UJI-04 pilot target <= 2s

    evals = eval_resp.json()["evaluations"]
    ok_eval = next(e for e in evals if e["material_id"] == mat_ok["id"])
    fail_eval = next(e for e in evals if e["material_id"] == mat_fail["id"])
    assert ok_eval["is_eligible"] is True
    assert float(ok_eval["total_score"]) > 80.0
    assert "soil_condition" in ok_eval["unknown_fields"]
    assert fail_eval["is_eligible"] is False
    assert fail_eval["total_score"] is None

    # 6. FR-18 Approvals: block FINANCIAL_EXECUTION, stale data_version, and double execution
    blocked_fin = client.post(
        f"/api/v1/projects/{project_id}/approvals/requests",
        json={
            "action_type": "BANK_TRANSFER",
            "action_class": "FINANCIAL_EXECUTION",
            "reason": "Pay supplier",
            "idempotency_key": f"fin-{uuid.uuid4().hex[:8]}",
        },
        headers=headers,
    )
    assert blocked_fin.status_code == 403

    apr = client.post(
        f"/api/v1/projects/{project_id}/approvals/requests",
        json={
            "action_type": "ISSUE_DRAFT_PO",
            "action_class": "EXTERNAL_COMMITMENT",
            "required_role": "OWNER",
            "payload": {"supplier": "PT Karya Bangunan", "total": 12400000},
            "data_version": 1,
            "cost_impact": "12400000",
            "reason": "Draft PO semen 200 sak",
            "idempotency_key": f"apr-{uuid.uuid4().hex[:8]}",
        },
        headers=headers,
    ).json()

    # Approve with matching data_version -> succeeds once
    dec1 = client.post(
        f"/api/v1/projects/{project_id}/approvals/{apr['id']}/decision",
        json={"decision": "APPROVED", "current_data_version": 1, "note": "OK"},
        headers=headers,
    )
    assert dec1.status_code == 200
    assert dec1.json()["status"] == "APPROVED"
    assert dec1.json()["action_status"] == "VERIFIED"

    # Re-deciding same approval -> 409 conflict (no double execution)
    dec2 = client.post(
        f"/api/v1/projects/{project_id}/approvals/{apr['id']}/decision",
        json={"decision": "APPROVED", "current_data_version": 1},
        headers=headers,
    )
    assert dec2.status_code == 409

    # 7. FR-20 Audit Logs
    logs = client.get(f"/api/v1/projects/{project_id}/audit-logs", headers=headers).json()
    assert len(logs) >= 4

    # 8. FR-22 Report Export (JSON, CSV, Markdown)
    rep_json = client.get(
        f"/api/v1/projects/{project_id}/reports/export?format=json",
        headers=headers,
    )
    assert rep_json.status_code == 200
    assert rep_json.json()["project"]["name"] == "Renovasi Rumah Keluarga A"

    rep_csv = client.get(
        f"/api/v1/projects/{project_id}/reports/export?format=csv",
        headers=headers,
    )
    assert rep_csv.status_code == 200
    assert "Semen 50 kg" in rep_csv.text

    rep_md = client.get(
        f"/api/v1/projects/{project_id}/reports/export?format=markdown",
        headers=headers,
    )
    assert rep_md.status_code == 200
    assert "TenderMate Project Report" in rep_md.text
