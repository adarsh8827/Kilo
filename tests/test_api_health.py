from fastapi.testclient import TestClient

from ui.api import app


def test_health_endpoint_returns_json():
    client = TestClient(app)
    r = client.get("/health")
    assert r.status_code == 200
    data = r.json()
    assert data.get("status") == "ok"
