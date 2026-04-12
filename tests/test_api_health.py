from fastapi.testclient import TestClient

from ui.api import app


def test_health_endpoint_returns_json():
    client = TestClient(app)
    r = client.get("/health")
    assert r.status_code == 200
    data = r.json()
    assert data.get("status") == "ok"


def test_metrics_live_returns_snapshot_shape():
    client = TestClient(app)
    r = client.get("/metrics/live")
    assert r.status_code == 200
    data = r.json()
    assert "snapshot" in data
    assert "disclaimer_card_level" in data
    assert "dedicated_demo_gpu_index" in data
