import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.fixture
def client():
    config = Settings(_env_file=None, cors_origins=["http://127.0.0.1:3000"])
    with TestClient(create_app(config)) as test_client:
        yield test_client


def test_health(client):
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_openapi(client):
    assert "/api/v1/health" in client.get("/openapi.json").json()["paths"]
    assert client.get("/docs").status_code == 200


def test_frontend_preflight(client):
    origin = "http://127.0.0.1:3000"
    response = client.options(
        "/api/v1/health",
        headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == origin


def test_unlisted_origin(client):
    response = client.get("/api/v1/health", headers={"Origin": "https://other.example"})
    assert "access-control-allow-origin" not in response.headers
