import time

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.fixture
def client():
    config = Settings(_env_file=None, cors_origins=["http://127.0.0.1:3000"])
    with TestClient(create_app(config)) as test_client:
        yield test_client


def test_fr23_external_search_fallback_and_authorized_provider(client):
    # Unauthorized provider falls back to internal data.
    unauth = client.post(
        "/api/v1/integrations/suppliers/search",
        json={
            "query": "Semen",
            "area": "Bogor",
            "provider_id": "unauthorized-scraper",
        },
    )
    assert unauth.status_code == 200
    assert unauth.json()["external_available"] is False
    assert unauth.json()["fallback_used"] is True
    assert len(unauth.json()["results"]) >= 1
    assert all(r["source_type"] == "internal" for r in unauth.json()["results"])

    # Down authorized provider falls back to internal data.
    down = client.post(
        "/api/v1/integrations/suppliers/search",
        json={
            "query": "Semen",
            "area": "Bogor",
            "provider_id": "katalog-bina-konstruksi",
            "simulate_provider_down": True,
        },
    )
    assert down.status_code == 200
    assert down.json()["fallback_used"] is True
    assert len(down.json()["results"]) >= 1

    # Active authorized provider returns both internal and external with reference & timestamp.
    ok = client.post(
        "/api/v1/integrations/suppliers/search",
        json={
            "query": "Semen",
            "area": "Bogor",
            "category": "Semen",
            "provider_id": "katalog-bina-konstruksi",
        },
    )
    assert ok.status_code == 200
    assert ok.json()["external_available"] is True
    assert ok.json()["fallback_used"] is False
    external_hits = [r for r in ok.json()["results"] if r["source_type"] == "external"]
    assert len(external_hits) == 1
    assert external_hits[0]["reference_url"] is not None
    assert external_hits[0]["retrieved_at"] is not None


def test_fr24_rfq_approval_receipt_and_draft_fallback(client):
    base = {
        "project_id": "proj-rfq",
        "supplier_id": "sup-bogor-jaya",
        "recipient_email": "sales@bogorjaya.example",
        "subject": "Permintaan Penawaran Semen",
        "body": "Mohon kirimkan penawaran terbaru untuk 200 sak.",
    }

    # Without approval -> blocked, draft provided, no message ID.
    blocked = client.post("/api/v1/integrations/rfq/send", json={**base, "approved": False})
    assert blocked.status_code == 201
    assert blocked.json()["status"] == "blocked_no_approval"
    assert blocked.json()["provider_message_id"] is None
    assert blocked.json()["downloadable_draft"] is not None

    # Channel disabled -> downloadable draft only.
    draft_only = client.post(
        "/api/v1/integrations/rfq/send",
        json={**base, "approved": True, "approved_by": "Owner", "channel_enabled": False},
    )
    assert draft_only.json()["status"] == "draft_only"
    assert draft_only.json()["downloadable_draft"] is not None

    # Missing provider receipt -> marked SENT_UNCONFIRMED.
    unconfirmed = client.post(
        "/api/v1/integrations/rfq/send",
        json={
            **base,
            "approved": True,
            "approved_by": "Owner",
            "simulate_missing_provider_receipt": True,
        },
    )
    assert unconfirmed.json()["status"] == "sent_unconfirmed"
    assert unconfirmed.json()["provider_message_id"] is None

    # Confirmed send -> provider message ID recorded.
    sent = client.post(
        "/api/v1/integrations/rfq/send",
        json={**base, "approved": True, "approved_by": "Owner"},
    )
    assert sent.json()["status"] == "sent_confirmed"
    assert sent.json()["provider_message_id"] is not None


def test_uji05_resilience_schedule_triggers_dedupe_stale_and_retry(client):
    client.post(
        "/api/v1/monitoring/schedules",
        json={"project_id": "proj-res", "project_status": "active", "max_retries": 3},
    )
    for idx, ev in enumerate(["PRICE_UPDATED", "DELIVERY_STATUS_CHANGED", "QUOTATION_EXPIRING"]):
        resp = client.post(
            "/api/v1/monitoring/events",
            json={
                "event_id": f"evt-res-{idx}",
                "event_type": ev,
                "project_id": "proj-res",
                "occurred_at": "2026-12-31T08:00:00Z",
                "freshness_minutes": 2000,  # stale (> 1440m)
            },
        )
        assert resp.status_code == 200
        assert resp.json()["duplicate"] is False

    # Stale warning recorded on alerts.
    alerts = client.get("/api/v1/monitoring/alerts", params={"project_id": "proj-res"}).json()
    assert any("STALE" in ev for a in alerts for ev in a["evidence"])

    # Duplicate event ignored.
    dup = client.post(
        "/api/v1/monitoring/events",
        json={
            "event_id": "evt-res-0",
            "event_type": "PRICE_UPDATED",
            "project_id": "proj-res",
            "occurred_at": "2026-12-31T08:05:00Z",
        },
    )
    assert dup.json()["duplicate"] is True

    # Failed scheduled run schedules retry with backoff.
    fail_run = client.post(
        "/api/v1/monitoring/schedules/proj-res/run",
        json={"simulate_failure": True},
    )
    assert fail_run.json()["status"] == "failed"
    assert fail_run.json()["next_retry_at"] is not None


def test_uji06_flow_b_end_to_end_price_increase_800k(client):
    evt = client.post(
        "/api/v1/monitoring/events",
        json={
            "event_id": "evt-flowb-1",
            "event_type": "PRICE_UPDATED",
            "project_id": "proj-b",
            "occurred_at": "2026-12-31T09:00:00Z",
            "affected_item": "semen-pcc",
        },
    ).json()
    alert_id = evt["triggered_alert_id"]

    plan = client.post(
        "/api/v1/agent/investigate",
        json={
            "project_id": "proj-b",
            "alert_id": alert_id,
            "material_name": "Semen PCC 50kg",
            "quantity": 200,
            "old_unit_price": 66000,
            "new_unit_price": 70000,
            "budget_baseline": 16000000,
        },
    ).json()
    assert plan["total_cost_impact"] == 800000
    assert plan["auto_executed"] is False
    assert plan["status"] == "waiting_approval"

    # Non-binding draft created; automatic purchase blocked.
    assert (
        client.post(
            "/api/v1/agent/tools/execute",
            json={
                "tool_name": "issue_purchase_order",
                "project_id": "proj-b",
                "idempotency_key": "idem-b-po",
            },
        ).status_code
        == 403
    )
    draft = client.post(
        "/api/v1/agent/tools/execute",
        json={
            "tool_name": "create_draft_rfq",
            "project_id": "proj-b",
            "alert_id": alert_id,
            "idempotency_key": "idem-b-rfq",
        },
    ).json()
    assert draft["binding"] is False

    ver = client.post(
        f"/api/v1/agent/actions/{draft['id']}/verify",
        json={
            "expected_outcome": "draft_rfq_created",
            "observed_outcome": "draft_rfq_created",
            "observed_evidence": "Draft RFQ #B-001 tersimpan",
        },
    ).json()
    assert ver["verification_status"] == "verified"
    assert ver["risk_resolved"] is True
    assert ver["monitoring_resumed"] is True


def test_uji07_and_uji08_flow_c_delivery_and_latency_tracking(client):
    start = time.perf_counter()
    evt = client.post(
        "/api/v1/monitoring/events",
        json={
            "event_id": "evt-flowc-1",
            "event_type": "DELIVERY_STATUS_CHANGED",
            "project_id": "proj-c",
            "occurred_at": "2026-12-31T09:10:00Z",
            "affected_item": "waterproofing",
            "payload": {"required_date": "2027-01-05", "estimated_delivery": "2027-01-09"},
        },
    )
    elapsed_ms = (time.perf_counter() - start) * 1000
    assert evt.status_code == 200
    assert evt.json()["matched_rule"] == "rule.delivery_delay_check"
    assert elapsed_ms < 2000  # UJI-04 / NFR-05 pilot non-LLM latency target <= 2s

    rfq = client.post(
        "/api/v1/integrations/rfq/send",
        json={
            "project_id": "proj-c",
            "supplier_id": "sup-cibinong-prima",
            "recipient_email": "order@cibinongprima.example",
            "subject": "Konfirmasi Jadwal Kirim Waterproofing",
            "body": "Mohon alternatif pengiriman sebelum 2027-01-05.",
            "approved": True,
            "approved_by": "PM",
        },
    ).json()
    assert rfq["status"] == "sent_confirmed"
    assert rfq["provider_message_id"] is not None

    logs = client.get("/api/v1/integrations/rfq/logs", params={"project_id": "proj-c"}).json()
    assert len(logs) == 1
