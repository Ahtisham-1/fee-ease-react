from fastapi.testclient import TestClient

from app.database import get_session
from app.main import app


def test_health_check_reports_database_ready():
    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["database"] == "ok"
    assert body["service"] == "FeeEase API"
    assert "checked_at" in body


def test_health_check_returns_503_when_database_fails():
    class FailingSession:
        def execute(self, _statement):
            raise RuntimeError("DB down")

    def override_session():
        yield FailingSession()

    app.dependency_overrides[get_session] = override_session
    try:
        with TestClient(app) as client:
            response = client.get("/health")
    finally:
        app.dependency_overrides.pop(get_session, None)

    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "error"
    assert body["database"] == "unavailable"
