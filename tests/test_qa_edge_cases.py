import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.session import engine, get_db
from app.main import create_app
from app.models.agent import Approval
from app.models.identity import User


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


def _register(
    client: TestClient,
    email: str,
    full_name: str = "QA User",
    persona: str = "CONTRACTOR",
) -> tuple[dict[str, str], dict]:
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "full_name": full_name,
            "password": "Password123!",
            "persona": persona,
        },
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    return {"Authorization": f"Bearer {data['access_token']}"}, data["user"]


def test_qa_auth_and_workspace_edge_cases(client: TestClient, db_session: Session):
    email1 = f"qa1-{uuid.uuid4().hex[:8]}@example.com"
    email2 = f"qa2-{uuid.uuid4().hex[:8]}@example.com"
    h1, u1 = _register(client, email1, "User One")
    h2, _ = _register(client, email2, "User Two")

    # Duplicate email -> 409
    dup = client.post(
        "/api/v1/auth/register",
        json={"email": email1, "full_name": "Dup", "password": "Password123!"},
    )
    assert dup.status_code == 409

    # Invalid JWT -> 401
    assert (
        client.get(
            "/api/v1/auth/me", headers={"Authorization": "Bearer bad.token.here"}
        ).status_code
        == 401
    )

    # Inactive user -> 403 on login, 401 on protected endpoint
    user_row = db_session.get(User, uuid.UUID(u1["id"]))
    assert user_row is not None
    user_row.is_active = False
    db_session.flush()

    assert (
        client.post(
            "/api/v1/auth/login", json={"email": email1, "password": "Password123!"}
        ).status_code
        == 403
    )
    assert client.get("/api/v1/auth/me", headers=h1).status_code == 401

    # Re-activate user1
    user_row.is_active = True
    db_session.flush()

    # Workspace duplicate slug & member role enforcement
    slug = f"qa-ws-{uuid.uuid4().hex[:6]}"
    ws = client.post("/api/v1/workspaces", json={"name": "PT QA", "slug": slug}, headers=h1)
    assert ws.status_code == 201
    org_id = ws.json()["id"]

    assert (
        client.post(
            "/api/v1/workspaces", json={"name": "PT QA 2", "slug": slug}, headers=h1
        ).status_code
        == 409
    )

    # Add user2 as MEMBER, then user2 cannot add someone else (403)
    assert (
        client.post(
            f"/api/v1/workspaces/{org_id}/members",
            json={"email": email2, "role": "MEMBER"},
            headers=h1,
        ).status_code
        == 201
    )
    assert (
        client.post(
            f"/api/v1/workspaces/{org_id}/members",
            json={"email": email1, "role": "MEMBER"},
            headers=h2,
        ).status_code
        == 403
    )


def test_qa_project_whitespace_status_and_viewer_rbac(client: TestClient):
    e_owner = f"own-{uuid.uuid4().hex[:8]}@example.com"
    e_viewer = f"view-{uuid.uuid4().hex[:8]}@example.com"
    e_outsider = f"out-{uuid.uuid4().hex[:8]}@example.com"
    h_owner, u_owner = _register(client, e_owner, "Owner")
    h_viewer, _ = _register(client, e_viewer, "Viewer")
    h_outsider, _ = _register(client, e_outsider, "Outsider")

    # Whitespace-only project name must be rejected (422)
    ws_name = client.post(
        "/api/v1/projects",
        json={"name": "   ", "project_type": "Renovasi"},
        headers=h_owner,
    )
    assert ws_name.status_code == 422

    # Date inversion rejected (422)
    bad_dates = client.post(
        "/api/v1/projects",
        json={
            "name": "Proyek Tanggal Salah",
            "project_type": "Renovasi",
            "start_date": "2027-05-10",
            "target_end_date": "2027-05-01",
        },
        headers=h_owner,
    )
    assert bad_dates.status_code == 422

    # Create valid project
    proj = client.post(
        "/api/v1/projects",
        json={"name": "Proyek QA Lengkap", "project_type": "Rumah baru"},
        headers=h_owner,
    ).json()
    pid = proj["id"]

    # Invalid status transition DRAFT -> COMPLETED (409)
    assert (
        client.patch(
            f"/api/v1/projects/{pid}", json={"status": "COMPLETED"}, headers=h_owner
        ).status_code
        == 409
    )

    # Cannot downgrade or remove owner
    assert (
        client.post(
            f"/api/v1/projects/{pid}/members",
            json={"email": e_owner, "role": "VIEWER"},
            headers=h_owner,
        ).status_code
        == 409
    )
    assert (
        client.delete(
            f"/api/v1/projects/{pid}/members/{u_owner['id']}", headers=h_owner
        ).status_code
        == 409
    )

    # Add viewer & verify outsider gets 403
    assert (
        client.post(
            f"/api/v1/projects/{pid}/members",
            json={"email": e_viewer, "role": "VIEWER"},
            headers=h_owner,
        ).status_code
        == 201
    )
    assert client.get(f"/api/v1/projects/{pid}", headers=h_outsider).status_code == 403

    # Viewer blocked on all write endpoints
    assert (
        client.post(
            f"/api/v1/projects/{pid}/materials",
            json={"name": "Semen", "category": "Semen", "quantity": "1", "unit": "sak"},
            headers=h_viewer,
        ).status_code
        == 403
    )
    assert (
        client.put(
            f"/api/v1/projects/{pid}/geo/location",
            json={"address": "Bogor, Jawa Barat"},
            headers=h_viewer,
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/projects/{pid}/budget/items",
            json={"category": "Cat", "item_name": "Cat", "baseline_amount": "1000"},
            headers=h_viewer,
        ).status_code
        == 403
    )


def test_qa_geo_rab_csv_budget_eval_and_approvals_edge_cases(
    client: TestClient, db_session: Session
):
    e_owner = f"qa-e2e-{uuid.uuid4().hex[:8]}@example.com"
    e_staff = f"qa-staff-{uuid.uuid4().hex[:8]}@example.com"
    h_owner, _ = _register(client, e_owner, "Owner")
    h_staff, _ = _register(client, e_staff, "Staff")

    p1 = client.post(
        "/api/v1/projects",
        json={"name": "Proyek Utama QA", "project_type": "Renovasi"},
        headers=h_owner,
    ).json()["id"]
    p2 = client.post(
        "/api/v1/projects",
        json={"name": "Proyek Kedua QA", "project_type": "Renovasi"},
        headers=h_owner,
    ).json()["id"]

    client.post(
        f"/api/v1/projects/{p1}/members",
        json={"email": e_staff, "role": "PROCUREMENT_STAFF"},
        headers=h_owner,
    )

    # Geo: latitude 91 rejected, partial longitude rejected, valid pair accepted
    assert (
        client.put(
            f"/api/v1/projects/{p1}/geo/location",
            json={"address": "Bogor, Jawa Barat", "latitude": "91", "longitude": "106.8"},
            headers=h_owner,
        ).status_code
        == 422
    )
    assert (
        client.put(
            f"/api/v1/projects/{p1}/geo/location",
            json={"address": "Bogor, Jawa Barat", "longitude": "106.8"},
            headers=h_owner,
        ).status_code
        == 422
    )
    assert (
        client.put(
            f"/api/v1/projects/{p1}/geo/location",
            json={
                "address": "Bogor, Jawa Barat",
                "latitude": "-6.5971",
                "longitude": "106.8060",
            },
            headers=h_owner,
        ).status_code
        == 200
    )

    # RAB CSV: empty CSV -> 422 Indonesian message; valid + invalid row CSV -> per-row errors
    empty_csv = client.post(
        f"/api/v1/projects/{p1}/rab/preview-csv",
        files={
            "file": ("template.csv", b"nama,kategori,jumlah,satuan,harga_satuan\n", "text/csv")
        },
        headers=h_owner,
    )
    assert empty_csv.status_code == 422
    assert "tidak memiliki baris data" in empty_csv.json()["detail"]

    mixed_csv = client.post(
        f"/api/v1/projects/{p1}/rab/preview-csv",
        files={
            "file": (
                "rab.csv",
                b"nama,kategori,jumlah,satuan,harga_satuan\n"
                b"Semen 50kg,Semen,10,sak,60000\n"
                b",Semen,-2,\n",
                "text/csv",
            )
        },
        headers=h_owner,
    )
    assert mixed_csv.status_code == 200
    assert mixed_csv.json()["valid_count"] == 1
    assert mixed_csv.json()["error_count"] >= 3

    # Material negative quantity & whitespace name rejected
    assert (
        client.post(
            f"/api/v1/projects/{p1}/materials",
            json={"name": "   ", "category": "Semen", "quantity": "-5", "unit": "sak"},
            headers=h_owner,
        ).status_code
        == 422
    )

    # Cross-project budget_item_id rejected (404)
    b1 = client.get(f"/api/v1/projects/{p1}/budget", headers=h_owner).json()
    assert len(b1["items"]) == 0
    item_p2 = client.post(
        f"/api/v1/projects/{p2}/budget/items",
        json={"category": "Semen", "item_name": "Semen P2", "baseline_amount": "100000"},
        headers=h_owner,
    ).json()
    cross_tx = client.post(
        f"/api/v1/projects/{p1}/transactions",
        json={
            "budget_item_id": item_p2["id"],
            "transaction_type": "COMMITTED",
            "amount": "50000",
            "idempotency_key": f"cross-{uuid.uuid4().hex[:8]}",
        },
        headers=h_owner,
    )
    assert cross_tx.status_code == 404

    # Evaluation: offered_quantity < required_quantity -> blocked & cannot be accepted
    mat = client.post(
        "/api/v1/materials/catalog",
        json={
            "name": f"Semen QA {uuid.uuid4().hex[:6]}",
            "category": "Semen",
            "unit": "sak",
            "standards": ["SNI 7064"],
        },
        headers=h_owner,
    ).json()
    req = client.post(
        f"/api/v1/projects/{p1}/materials",
        json={
            "material_id": mat["id"],
            "name": "QA Semen",
            "category": "Semen",
            "quantity": "200",
            "unit": "sak",
            "estimated_unit_price": "60000",
            "required_specs": {"sni": "SNI 7064"},
        },
        headers=h_owner,
    ).json()

    eval_short = client.post(
        f"/api/v1/projects/{p1}/evaluations/run",
        json={
            "material_requirement_id": req["id"],
            "candidates": [
                {"material_id": mat["id"], "unit_price": "10000", "offered_quantity": "3.5"}
            ],
        },
        headers=h_owner,
    )
    assert eval_short.status_code == 201
    ev = eval_short.json()["evaluations"][0]
    rec = eval_short.json()["recommendations"][0]
    assert ev["is_eligible"] is False
    assert ev["total_score"] is None
    assert rec["status"] == "REJECTED"

    # Cannot accept rejected/ineligible recommendation -> 409
    assert (
        client.post(
            f"/api/v1/projects/{p1}/recommendations/{rec['id']}/decision",
            json={"status": "ACCEPTED"},
            headers=h_owner,
        ).status_code
        == 409
    )

    # Approval: unauthorized role (403), stale data_version (409), expired (409)
    apr = client.post(
        f"/api/v1/projects/{p1}/approvals/requests",
        json={
            "action_type": "ISSUE_DRAFT_PO",
            "required_role": "OWNER",
            "data_version": 1,
            "reason": "Butuh approval owner",
            "idempotency_key": f"qa-apr-{uuid.uuid4().hex[:8]}",
        },
        headers=h_owner,
    ).json()

    # Staff cannot approve OWNER-required approval -> 403
    assert (
        client.post(
            f"/api/v1/projects/{p1}/approvals/{apr['id']}/decision",
            json={"decision": "APPROVED", "current_data_version": 1},
            headers=h_staff,
        ).status_code
        == 403
    )

    # Stale data_version -> 409 & cancels approval
    assert (
        client.post(
            f"/api/v1/projects/{p1}/approvals/{apr['id']}/decision",
            json={"decision": "APPROVED", "current_data_version": 2},
            headers=h_owner,
        ).status_code
        == 409
    )

    # Expired approval -> 409
    apr2 = client.post(
        f"/api/v1/projects/{p1}/approvals/requests",
        json={
            "action_type": "ISSUE_DRAFT_PO",
            "required_role": "OWNER",
            "data_version": 1,
            "reason": "Uji expired",
            "idempotency_key": f"qa-apr-exp-{uuid.uuid4().hex[:8]}",
        },
        headers=h_owner,
    ).json()
    apr2_row = db_session.get(Approval, uuid.UUID(apr2["id"]))
    assert apr2_row is not None
    apr2_row.expires_at = datetime.now(UTC) - timedelta(minutes=5)
    db_session.flush()
    assert (
        client.post(
            f"/api/v1/projects/{p1}/approvals/{apr2['id']}/decision",
            json={"decision": "APPROVED", "current_data_version": 1},
            headers=h_owner,
        ).status_code
        == 409
    )

    # Audit logs are append-only (DELETE/PATCH/PUT not allowed -> 405)
    assert (
        client.delete(f"/api/v1/projects/{p1}/audit-logs", headers=h_owner).status_code == 405
    )


def test_qa_merged_supplier_quotation_and_comparison_scenario(client: TestClient):
    """Verify QA-QUOTE-001 scenario (3.5 x 10,000 vs 200 sak need) on merged develop API."""
    email = f"qa-quote-{uuid.uuid4().hex[:8]}@example.com"
    headers, _ = _register(client, email, "QA Quote Tester")

    pid = client.post(
        "/api/v1/projects",
        json={"name": "QA - Uji TenderMate 2027", "project_type": "Renovasi"},
        headers=headers,
    ).json()["id"]

    sup = client.post(
        "/api/v1/suppliers",
        json={
            "name": "QA Supplier Uji",
            "coverage_areas": ["Jakarta"],
            "categories": ["Semen"],
        },
        headers=headers,
    )
    assert sup.status_code == 201
    sup_id = sup.json()["id"]
    assert sup.json()["categories"] == ["Semen"]

    # Search supplier by category keyword (?q=Semen and ?category=Semen)
    found_q = client.get("/api/v1/suppliers?q=Semen", headers=headers).json()
    assert any(s["id"] == sup_id for s in found_q)
    found_cat = client.get("/api/v1/suppliers?category=Semen", headers=headers).json()
    assert any(s["id"] == sup_id for s in found_cat)

    # Negative unit_price and delivery_cost in quotation rejected (422 Indonesian)
    neg_q = client.post(
        f"/api/v1/projects/{pid}/quotations",
        json={
            "supplier_id": sup_id,
            "items": [
                {
                    "description": "QA Semen",
                    "quantity": "3.5",
                    "unit": "sak",
                    "unit_price": "-10000",
                    "delivery_cost": "-5000",
                }
            ],
        },
        headers=headers,
    )
    assert neg_q.status_code == 422
    assert "Harga satuan" in neg_q.json()["detail"]
    assert "Ongkos kirim" in neg_q.json()["detail"]

    # Quotation with PPN 11% calculation: 10 x 59,500 + 10,000 = 605,000 + 66,550 = 671,550
    q_tax = client.post(
        f"/api/v1/projects/{pid}/quotations",
        json={
            "supplier_id": sup_id,
            "tax_included": False,
            "tax_rate_pct": "11",
            "tax_note": "PPN 11%",
            "items": [
                {
                    "description": "Uji Pajak PPN",
                    "quantity": "10",
                    "unit": "sak",
                    "unit_price": "59500",
                    "delivery_cost": "10000",
                }
            ],
        },
        headers=headers,
    )
    assert q_tax.status_code == 201
    assert Decimal(q_tax.json()["total_amount"]) == Decimal("671550.00")
    assert Decimal(q_tax.json()["terms"]["tax_summary"]["tax_amount"]) == Decimal("66550.00")

    # Valid quotation: 3.5 x 10,000 = 35,000 with explicit tax warning
    q = client.post(
        f"/api/v1/projects/{pid}/quotations",
        json={
            "supplier_id": sup_id,
            "tax_included": False,
            "tax_note": "Belum termasuk PPN 11%",
            "items": [
                {
                    "description": "QA Semen",
                    "quantity": "3.5",
                    "unit": "sak",
                    "unit_price": "10000",
                    "delivery_cost": "0",
                }
            ],
        },
        headers=headers,
    )
    assert q.status_code == 201
    qid = q.json()["id"]
    assert q.json()["total_amount"] == "35000.00"
    assert "Belum termasuk PPN 11%" in q.json()["terms"]["tax_summary"]["warning"]

    # Confirm quotation so status becomes VALID
    assert (
        client.post(
            f"/api/v1/projects/{pid}/quotations/{qid}/confirm", headers=headers
        ).status_code
        == 200
    )

    # Compare against 200 sak requirement -> must be in ineligible_offers, subtotal 35000.00
    comp = client.post(
        f"/api/v1/projects/{pid}/comparisons/suppliers",
        json={
            "description_query": "QA Semen",
            "required_quantity": "200",
            "required_unit": "sak",
            "require_document": False,
        },
        headers=headers,
    )
    assert comp.status_code == 200
    cdata = comp.json()
    assert len(cdata["eligible_offers"]) == 0
    assert len(cdata["ineligible_offers"]) == 1
    offer = cdata["ineligible_offers"][0]
    assert offer["eligible"] is False
    assert Decimal(offer["offered_quantity"]) == Decimal("3.5")
    assert Decimal(offer["unit_price"]) == Decimal("10000.00")
    assert Decimal(offer["subtotal"]) == Decimal("35000.00")
    assert any("kurang dari kebutuhan" in r for r in offer["disqualification_reasons"])
