import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.fixture
def client():
    config = Settings(_env_file=None, cors_origins=["http://127.0.0.1:3000"])
    with TestClient(create_app(config)) as test_client:
        yield test_client


def test_agent_investigation_calculates_200_x_4000_on_server(client):
    # Testing BE FR-16 / UJI-06: 200 sak * Rp4.000 = Rp800.000
    response = client.post(
        "/api/v1/agent/investigate",
        json={
            "project_id": "proj-demo",
            "material_name": "Semen PCC 50kg",
            "quantity": 200,
            "old_unit_price": 66000,
            "new_unit_price": 70000,
            "budget_baseline": 16000000,
            "source_reference": "Quotation Q-2026-12",
        },
    )
    assert response.status_code == 201
    body = response.json()
    assert body["price_delta_per_unit"] == 4000
    assert body["total_cost_impact"] == 800000
    assert body["budget_impact_pct"] == 5.0
    assert body["status"] == "waiting_approval"
    assert body["auto_executed"] is False
    assert len(body["evidence_references"]) >= 1
    assert len(body["assumptions"]) >= 1
    assert len(body["uncertainties"]) >= 1
    assert any(a["requires_approval"] is True for a in body["proposed_actions"])


def test_tool_allowlist_and_non_binding_draft_with_idempotency(client):
    # Tool outside allowlist MUST be rejected (FR-17).
    rejected = client.post(
        "/api/v1/agent/tools/execute",
        json={
            "tool_name": "execute_bank_transfer",
            "project_id": "proj-demo",
            "idempotency_key": "idem-bad-1",
            "payload": {"amount": 800000},
        },
    )
    assert rejected.status_code == 403

    # Draft RFQ tool is allowed, non-binding, and idempotent.
    draft_1 = client.post(
        "/api/v1/agent/tools/execute",
        json={
            "tool_name": "create_draft_rfq",
            "project_id": "proj-demo",
            "idempotency_key": "idem-rfq-001",
            "payload": {"material": "Semen PCC", "qty": 200},
        },
    )
    assert draft_1.status_code == 201
    assert draft_1.json()["action_status"] == "draft"
    assert draft_1.json()["binding"] is False

    # Re-sending same idempotency_key returns the same record (no duplicate).
    draft_2 = client.post(
        "/api/v1/agent/tools/execute",
        json={
            "tool_name": "create_draft_rfq",
            "project_id": "proj-demo",
            "idempotency_key": "idem-rfq-001",
            "payload": {"material": "Semen PCC", "qty": 200},
        },
    )
    assert draft_2.status_code == 201
    assert draft_2.json()["id"] == draft_1.json()["id"]


def test_action_verification_no_evidence_mismatch_and_match(client):
    # Create a risk alert first so we can confirm only matching evidence resolves it.
    evt = client.post(
        "/api/v1/monitoring/events",
        json={
            "event_id": "evt-verify-1",
            "event_type": "PRICE_UPDATED",
            "project_id": "proj-verify",
            "occurred_at": "2026-12-31T09:15:00Z",
            "affected_item": "semen",
        },
    ).json()
    alert_id = evt["triggered_alert_id"]
    assert alert_id is not None

    action = client.post(
        "/api/v1/agent/tools/execute",
        json={
            "tool_name": "create_draft_rfq",
            "project_id": "proj-verify",
            "alert_id": alert_id,
            "idempotency_key": "idem-ver-1",
        },
    ).json()
    action_id = action["id"]

    # 1. No evidence -> stays pending_verification (NOT verified).
    no_ev = client.post(
        f"/api/v1/agent/actions/{action_id}/verify",
        json={"expected_outcome": "draft_rfq_created"},
    ).json()
    assert no_ev["verification_status"] == "pending_verification"
    assert no_ev["risk_resolved"] is False
    assert no_ev["monitoring_resumed"] is False

    # 2. Mismatched evidence -> mismatch / failed, risk NOT resolved.
    mismatch = client.post(
        f"/api/v1/agent/actions/{action_id}/verify",
        json={
            "expected_outcome": "draft_rfq_created",
            "observed_outcome": "email_bounced",
            "observed_evidence": "SMTP 550",
        },
    ).json()
    assert mismatch["verification_status"] == "mismatch"
    assert mismatch["action_status"] == "failed"
    assert mismatch["risk_resolved"] is False

    # 3. Matching evidence -> verified, risk resolved, monitoring resumed.
    matched = client.post(
        f"/api/v1/agent/actions/{action_id}/verify",
        json={
            "expected_outcome": "draft_rfq_created",
            "observed_outcome": "draft_rfq_created",
            "observed_evidence": "Draft record ID #RFQ-2026-01 rendered",
        },
    ).json()
    assert matched["verification_status"] == "verified"
    assert matched["action_status"] == "verified"
    assert matched["risk_resolved"] is True
    assert matched["monitoring_resumed"] is True

    alerts = client.get("/api/v1/monitoring/alerts", params={"project_id": "proj-verify"}).json()
    assert alerts[0]["status"] == "resolved"


def test_notifications_authorization_failure_and_retry(client):
    response = client.post(
        "/api/v1/notifications/dispatch",
        json={
            "project_id": "proj-a",
            "title": "Peringatan Anggaran",
            "message": "Pemakaian anggaran mencapai 85%.",
            "severity": "high",
            "recipients": [
                {"user_id": "user-ok", "role": "project_manager", "project_ids": ["proj-a"]},
                {"user_id": "user-other", "role": "viewer", "project_ids": ["proj-b"]},
                {"user_id": "user-flaky", "role": "procurement_staff", "project_ids": ["proj-a"]},
            ],
            "simulate_failure_for_user_ids": ["user-flaky"],
        },
    )
    assert response.status_code == 201
    records = {r["recipient_user_id"]: r for r in response.json()}

    assert records["user-ok"]["status"] == "sent"
    assert records["user-other"]["status"] == "blocked_unauthorized"
    assert records["user-flaky"]["status"] == "failed"

    # Retrying failed delivery succeeds.
    retried = client.post(f"/api/v1/notifications/{records['user-flaky']['id']}/retry")
    assert retried.status_code == 200
    assert retried.json()["status"] == "sent"
    assert retried.json()["attempt"] == 2

    # Retrying unauthorized recipient stays blocked (403).
    blocked = client.post(f"/api/v1/notifications/{records['user-other']['id']}/retry")
    assert blocked.status_code == 403
