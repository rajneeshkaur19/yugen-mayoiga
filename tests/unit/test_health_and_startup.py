from contextlib import contextmanager
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app.main import app


def test_health_endpoint_returns_healthy_when_database_reachable() -> None:
    @contextmanager
    def _ok_connect():
        class _Conn:
            def execute(self, _stmt):
                return 1

        yield _Conn()

    with patch("backend.app.main.engine.connect", _ok_connect):
        client = TestClient(app)
        res = client.get("/health")

    assert res.status_code == 200
    assert res.json() == {"status": "healthy", "database": "connected"}


def test_health_endpoint_returns_503_without_leaking_credentials_on_db_failure() -> None:
    def _failing_connect():
        raise RuntimeError("FATAL: password authentication failed for postgresql://user:secret@host/db")

    with patch("backend.app.main.engine.connect", _failing_connect):
        client = TestClient(app)
        res = client.get("/health")

    assert res.status_code == 503
    body = res.json()
    assert body == {"status": "unhealthy", "database": "unavailable"}
    assert "secret" not in res.text
    assert "postgresql://" not in res.text
