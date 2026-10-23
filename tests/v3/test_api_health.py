"""验证 v3 的独立 API 健康检查契约。"""

from fastapi.testclient import TestClient

from apps.api_v3.main import app


def test_health_endpoint() -> None:
    with TestClient(app) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
