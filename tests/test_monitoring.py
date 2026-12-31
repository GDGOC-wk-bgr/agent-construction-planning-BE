import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.fixture
def client():
    config = Settings(_env_file=None, cors_origins=["http://127.0.0.1:3000"])
    with TestClient(create_app(config)) as test_client:
        yield test_client


def test_scheduled_monitoring_runs_only_active_and_records_retry(client):
    # Active project
    client.post(
        "/api/v1/monitoring/schedules",
        json={
            "project_id": "proj-active",
            "project_status": "active",
            "cadence_minutes": 60,
        },
    )
    # Inactive (on_hold) project
    client.post(
        "/api/v1/monitoring/schedules",
        json={
            "project_id": "proj-hold",
            "project_status": "on_hold",
            "cadence_minutes": 60,
        },
    )

    skipped = client.post("/api/v1/monitoring/schedules/proj-hold/run", json={})
    assert skipped.status_code == 200
    assert skipped.json()["status"] == "skipped"

    ok = client.post("/api/v1/monitoring/schedules/proj-active/run", json={})
    assert ok.status_code == 200
    assert ok.json()["status"] == "completed"
    assert ok.json()["next_run_at"] is not None

    # Simulated failure schedules bounded exponential backoff retry.
    failed = client.post(
        "/api/v1/monitoring/schedules/proj-active/run",
        json={"simulate_failure": True, "error_detail": "Timeout penyedia"},
    )
    assert failed.status_code == 200
    assert failed.json()["status"] == "failed"
    assert failed.json()["attempt"] == 1
    assert failed.json()["next_retry_at"] is not None

    failed_2 = client.post(
        "/api/v1/monitoring/schedules/proj-active/run",
        json={"simulate_failure": True},
    )
    assert failed_2.json()["attempt"] == 2
    assert failed_2.json()["next_retry_at"] is not None


def test_all_eight_events_route_and_duplicate_id_is_ignored(client):
    all_events = [
        "QUOTATION_RECEIVED",
        "PRICE_UPDATED",
        "PURCHASE_RECORDED",
        "REQUIREMENT_CHANGED",
        "DELIVERY_STATUS_CHANGED",
        "BUDGET_THRESHOLD_REACHED",
        "GEO_PROFILE_UPDATED",
        "QUOTATION_EXPIRING",
    ]
    for idx, event_type in enumerate(all_events, start=1):
        resp = client.post(
            "/api/v1/monitoring/events",
            json={
                "event_id": f"evt-{idx:02d}",
                "event_type": event_type,
                "project_id": "proj-demo",
                "occurred_at": "2026-12-31T09:00:00Z",
                "affected_item": f"item-{idx}",
                "payload": {"budget_used_pct": 85.0}
                if event_type == "BUDGET_THRESHOLD_REACHED"
                else {},
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["duplicate"] is False
        assert body["matched_rule"].startswith("rule.")

    alerts_before = client.get("/api/v1/monitoring/alerts", params={"project_id": "proj-demo"}).json()

    # Duplicate event ID must NOT trigger a second alert/action (BR-08).
    dup = client.post(
        "/api/v1/monitoring/events",
        json={
            "event_id": "evt-06",
            "event_type": "BUDGET_THRESHOLD_REACHED",
            "project_id": "proj-demo",
            "occurred_at": "2026-12-31T09:01:00Z",
            "affected_item": "item-6",
            "payload": {"budget_used_pct": 85.0},
        },
    )
    assert dup.status_code == 200
    assert dup.json()["duplicate"] is True
    assert dup.json()["triggered_alert_id"] is None

    alerts_after = client.get("/api/v1/monitoring/alerts", params={"project_id": "proj-demo"}).json()
    assert len(alerts_after) == len(alerts_before)


def test_budget_thresholds_80_and_100_grouping_escalation_and_dismiss(client):
    # First event at 80% warning threshold (default config).
    client.post(
        "/api/v1/monitoring/events",
        json={
            "event_id": "evt-b-80",
            "event_type": "BUDGET_THRESHOLD_REACHED",
            "project_id": "proj-budget",
            "occurred_at": "2026-12-31T09:00:00Z",
            "affected_item": "semen",
            "payload": {"budget_used_pct": 80.0},
        },
    )
    alerts = client.get("/api/v1/monitoring/alerts", params={"project_id": "proj-budget"}).json()
    assert len(alerts) == 1
    assert alerts[0]["severity"] == "high"
    assert alerts[0]["is_default_threshold"] is True
    assert alerts[0]["escalated"] is False
    assert alerts[0]["occurrence_count"] == 1

    # Second event at 100% critical threshold groups into the same open alert and escalates.
    client.post(
        "/api/v1/monitoring/events",
        json={
            "event_id": "evt-b-100",
            "event_type": "BUDGET_THRESHOLD_REACHED",
            "project_id": "proj-budget",
            "occurred_at": "2026-12-31T09:05:00Z",
            "affected_item": "semen",
            "payload": {"budget_used_pct": 102.0},
        },
    )
    alerts = client.get("/api/v1/monitoring/alerts", params={"project_id": "proj-budget"}).json()
    assert len(alerts) == 1
    assert alerts[0]["severity"] == "critical"
    assert alerts[0]["escalated"] is True
    assert alerts[0]["occurrence_count"] == 2

    alert_id = alerts[0]["id"]
    # Dismissing without reason is rejected.
    bad_dismiss = client.post(
        f"/api/v1/monitoring/alerts/{alert_id}/dismiss",
        json={"reason": "   "},
    )
    assert bad_dismiss.status_code == 422

    # Valid acknowledge and dismiss flow.
    ack = client.post(f"/api/v1/monitoring/alerts/{alert_id}/acknowledge")
    assert ack.status_code == 200
    assert ack.json()["status"] == "acknowledged"

    dismissed = client.post(
        f"/api/v1/monitoring/alerts/{alert_id}/dismiss",
        json={"reason": "Sudah disesuaikan melalui addendum anggaran"},
    )
    assert dismissed.status_code == 200
    assert dismissed.json()["status"] == "dismissed"
    assert dismissed.json()["dismiss_reason"] == "Sudah disesuaikan melalui addendum anggaran"


def test_viewer_cannot_mutate_monitoring(client):
    headers = {"X-User-Role": "viewer"}
    assert client.get("/api/v1/monitoring/alerts", headers=headers).status_code == 200
    assert (
        client.post(
            "/api/v1/monitoring/schedules",
            headers=headers,
            json={"project_id": "proj-v", "project_status": "active"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/monitoring/events",
            headers=headers,
            json={
                "event_id": "evt-v",
                "event_type": "PRICE_UPDATED",
                "project_id": "proj-v",
                "occurred_at": "2026-12-31T09:00:00Z",
            },
        ).status_code
        == 403
    )
