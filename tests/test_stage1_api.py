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


def _register_and_headers(
    client: TestClient,
    email: str,
    full_name: str = "Test User",
    persona: str = "HOMEOWNER",
) -> dict[str, str]:
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "full_name": full_name,
            "password": "secret-password",
            "persona": persona,
        },
    )
    assert resp.status_code == 201, resp.text
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_fr01_auth_and_workspace_isolation(client: TestClient):
    u1_email = f"owner-{uuid.uuid4().hex[:8]}@example.com"
    u2_email = f"outsider-{uuid.uuid4().hex[:8]}@example.com"
    h1 = _register_and_headers(client, u1_email, "Contractor Owner", "CONTRACTOR")
    h2 = _register_and_headers(client, u2_email, "Outsider User", "CONTRACTOR")

    # Invalid login rejected
    bad_login = client.post(
        "/api/v1/auth/login",
        json={"email": u1_email, "password": "wrong-password"},
    )
    assert bad_login.status_code == 401

    # Unauthenticated /me rejected
    assert client.get("/api/v1/auth/me").status_code == 401

    # Create workspace
    slug = f"ws-{uuid.uuid4().hex[:8]}"
    ws = client.post(
        "/api/v1/workspaces",
        json={"name": "PT Karya Bangunan", "slug": slug},
        headers=h1,
    )
    assert ws.status_code == 201
    org_id = ws.json()["id"]

    # Outsider cannot view workspace members
    assert client.get(f"/api/v1/workspaces/{org_id}/members", headers=h2).status_code == 403

    # Owner adds outsider as MEMBER
    add_resp = client.post(
        f"/api/v1/workspaces/{org_id}/members",
        json={"email": u2_email, "role": "MEMBER"},
        headers=h1,
    )
    assert add_resp.status_code == 201
    assert len(client.get(f"/api/v1/workspaces/{org_id}/members", headers=h2).json()) == 2


def test_fr02_project_lifecycle_members_and_viewer_readonly(client: TestClient):
    owner_email = f"proj-owner-{uuid.uuid4().hex[:8]}@example.com"
    viewer_email = f"proj-viewer-{uuid.uuid4().hex[:8]}@example.com"
    h_owner = _register_and_headers(client, owner_email, "Daffa")
    h_viewer = _register_and_headers(client, viewer_email, "Viewer")

    proj_resp = client.post(
        "/api/v1/projects",
        json={
            "name": "Renovasi Rumah Keluarga A",
            "project_type": "Renovasi rumah",
            "total_budget": "200000000.00",
            "location": {
                "address": "Jl. Pajajaran No. 10, Bogor",
                "city": "Bogor",
                "province": "Jawa Barat",
                "latitude": "-6.597100",
                "longitude": "106.806000",
            },
        },
        headers=h_owner,
    )
    assert proj_resp.status_code == 201, proj_resp.text
    project_id = proj_resp.json()["id"]
    assert proj_resp.json()["status"] == "DRAFT"

    # Transition DRAFT -> ACTIVE
    patch_resp = client.patch(
        f"/api/v1/projects/{project_id}",
        json={"status": "ACTIVE"},
        headers=h_owner,
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["status"] == "ACTIVE"

    # Add VIEWER member
    mem_resp = client.post(
        f"/api/v1/projects/{project_id}/members",
        json={"email": viewer_email, "role": "VIEWER"},
        headers=h_owner,
    )
    assert mem_resp.status_code == 201

    # Viewer can read project & summary, but cannot edit
    assert (
        client.get(f"/api/v1/projects/{project_id}/summary", headers=h_viewer).status_code
        == 200
    )
    assert (
        client.patch(
            f"/api/v1/projects/{project_id}",
            json={"name": "Hack"},
            headers=h_viewer,
        ).status_code
        == 403
    )


def test_fr04_fr05_fr12_materials_rab_and_budget_reconciliation(client: TestClient):
    email = f"proc-{uuid.uuid4().hex[:8]}@example.com"
    headers = _register_and_headers(client, email, "Procurement Lead")

    proj_resp = client.post(
        "/api/v1/projects",
        json={"name": "Proyek RAB & Budget", "project_type": "Rumah baru"},
        headers=headers,
    )
    project_id = proj_resp.json()["id"]

    # FR-04: Manual material add with estimated price -> auto-creates budget item
    mat_resp = client.post(
        f"/api/v1/projects/{project_id}/materials",
        json={
            "name": "Semen 50 kg",
            "category": "Semen & Perekat",
            "function_purpose": "Pekerjaan plester & struktur kolom",
            "quantity": "200",
            "unit": "sak",
            "estimated_unit_price": "60000",
            "required_specs": {"sni": "SNI 7064 (PCC)"},
        },
        headers=headers,
    )
    assert mat_resp.status_code == 201, mat_resp.text
    assert mat_resp.json()["total_estimate"] == "12000000.000000"

    # FR-05: Preview RAB with 1 valid row and 1 invalid row
    preview = client.post(
        f"/api/v1/projects/{project_id}/rab/preview",
        json={
            "rows": [
                {
                    "nama": "Besi Beton Ulir D13",
                    "kategori": "Besi & Baja",
                    "jumlah": "120",
                    "satuan": "batang",
                    "harga_satuan": "155000",
                },
                {
                    "nama": "Baja Ringan",
                    "kategori": "Rangka Atap",
                    "jumlah": "-5",
                    "satuan": "",
                },
            ]
        },
        headers=headers,
    )
    assert preview.status_code == 200
    pdata = preview.json()
    assert pdata["valid_count"] == 1
    assert pdata["error_count"] == 2

    # Confirm valid row twice with same batch key -> idempotent, no duplicates
    batch_key = f"rab-{uuid.uuid4().hex[:8]}"
    confirm1 = client.post(
        f"/api/v1/projects/{project_id}/rab/confirm",
        json={"import_batch_key": batch_key, "rows": pdata["valid_rows"]},
        headers=headers,
    )
    assert confirm1.status_code == 201
    assert confirm1.json()["created_count"] == 1
    assert confirm1.json()["skipped_duplicate"] is False

    confirm2 = client.post(
        f"/api/v1/projects/{project_id}/rab/confirm",
        json={"import_batch_key": batch_key, "rows": pdata["valid_rows"]},
        headers=headers,
    )
    assert confirm2.status_code == 201
    assert confirm2.json()["skipped_duplicate"] is True

    # FR-12: Budget & transactional reconciliation without double-counting
    budget = client.get(f"/api/v1/projects/{project_id}/budget", headers=headers).json()
    assert len(budget["items"]) == 2
    semen_item = next(i for i in budget["items"] if i["item_name"] == "Semen 50 kg")
    assert semen_item["baseline_amount"] == "12000000.00"

    # Record COMMITTED 12,000,000
    tx1 = client.post(
        f"/api/v1/projects/{project_id}/transactions",
        json={
            "budget_item_id": semen_item["id"],
            "transaction_type": "COMMITTED",
            "amount": "12000000",
            "idempotency_key": f"tx-comm-{uuid.uuid4().hex[:8]}",
        },
        headers=headers,
    )
    assert tx1.status_code == 201

    # Convert 7,000,000 from committed to actual -> committed becomes 5M, actual becomes 7M
    idem_actual = f"tx-act-{uuid.uuid4().hex[:8]}"
    tx2 = client.post(
        f"/api/v1/projects/{project_id}/transactions",
        json={
            "budget_item_id": semen_item["id"],
            "transaction_type": "ACTUAL",
            "amount": "7000000",
            "convert_from_committed": True,
            "idempotency_key": idem_actual,
        },
        headers=headers,
    )
    assert tx2.status_code == 201

    # Retry same idempotency_key -> does not double-count
    tx2_retry = client.post(
        f"/api/v1/projects/{project_id}/transactions",
        json={
            "budget_item_id": semen_item["id"],
            "transaction_type": "ACTUAL",
            "amount": "7000000",
            "convert_from_committed": True,
            "idempotency_key": idem_actual,
        },
        headers=headers,
    )
    assert tx2_retry.status_code == 201
    assert tx2_retry.json()["id"] == tx2.json()["id"]

    updated_budget = client.get(f"/api/v1/projects/{project_id}/budget", headers=headers).json()
    updated_semen = next(i for i in updated_budget["items"] if i["item_name"] == "Semen 50 kg")
    assert updated_semen["committed_amount"] == "5000000.00"
    assert updated_semen["actual_amount"] == "7000000.00"
    assert updated_semen["remaining_amount"] == "0.00"


def test_indonesian_validation_error_and_coordinate_pair(client: TestClient):
    headers = _register_and_headers(client, f"val-{uuid.uuid4().hex[:8]}@example.com")

    # Short name & negative budget -> Indonesian 422 with field errors
    bad_proj = client.post(
        "/api/v1/projects",
        json={"name": "A", "project_type": "Renovasi", "total_budget": "-1000"},
        headers=headers,
    )
    assert bad_proj.status_code == 422
    body = bad_proj.json()
    assert "minimal 2 karakter" in body["detail"]
    assert any(e["field"] == "name" for e in body["errors"])
    assert any(e["field"] == "total_budget" for e in body["errors"])

    # Partial coordinates (latitude without longitude) -> rejected
    partial_geo = client.post(
        "/api/v1/projects",
        json={
            "name": "Proyek Uji Koordinat",
            "project_type": "Renovasi",
            "location": {"address": "Jl. Merdeka, Bogor", "latitude": "-6.9"},
        },
        headers=headers,
    )
    assert partial_geo.status_code == 422
    assert "berpasangan" in partial_geo.json()["detail"]


def test_personal_settings(client: TestClient):
    email = f"settings-{uuid.uuid4().hex}@example.test"
    owner = _register_and_headers(client, email)
    other = _register_and_headers(client, f"other-{email}", "Fajar")
    path = "/api/v1/auth/me"
    password = path + "/password"
    assert client.patch(path, json={"full_name": "Fajar"}).status_code == 401
    assert client.post(password, json={}).status_code == 401
    for invalid in [
        {"full_name": "  "},
        {"full_name": "x" * 256},
        {"full_name": "Daffa", "is_active": False},
        {"full_name": "Daffa", "email": "other@example.test"},
    ]:
        assert client.patch(path, headers=owner, json=invalid).status_code == 422
    profile = client.patch(path, headers=owner, json={"full_name": "  Daffa  "})
    assert profile.status_code == 200
    assert profile.json()["full_name"] == "Daffa"
    assert "password_hash" not in profile.json()
    assert client.get(path, headers=other).json()["user"]["full_name"] == "Fajar"

    old, new = "secret-password", "new test phrase 42"
    for current, replacement, code in [
        ("wrong", new, 400),
        (old, old, 400),
        (old, "        ", 400),
        (old, "short", 422),
        (old, "x" * 129, 422),
        (old, new, 200),
    ]:
        response = client.post(
            password,
            headers=owner,
            json={"current_password": current, "new_password": replacement},
        )
        assert response.status_code == code
    fresh = {"Authorization": "Bearer " + response.json()["access_token"]}
    assert client.get(path, headers=owner).status_code == 401
    assert client.get(path, headers=fresh).json()["user"]["full_name"] == "Daffa"
    assert client.get(path, headers=other).status_code == 200
    login = "/api/v1/auth/login"
    assert client.post(login, json={"email": email, "password": old}).status_code == 401
    signed_in = client.post(login, json={"email": email, "password": new})
    assert signed_in.status_code == 200
    again = {"Authorization": "Bearer " + signed_in.json()["access_token"]}
    assert client.get(path, headers=again).json()["user"]["full_name"] == "Daffa"
