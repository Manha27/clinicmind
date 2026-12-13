"""Regression checks for the separate Vercel staff workspace.

The local app.main test suite does not cover api/index.py.
"""
import importlib

from fastapi.testclient import TestClient


def test_hosted_workspace_rejects_missing_or_malformed_sessions(monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "test-only-session-secret-with-more-than-32-characters")
    hosted = importlib.import_module("api.index")
    client = TestClient(hosted.app)
    for cookie in (None, "bad", "not-a-uuid.9999999999.invalid-signature", "123.invalid.abc"):
        cookies = {} if cookie is None else {"cm": cookie}
        response = client.get("/api/patients", cookies=cookies)
        assert response.status_code == 401
        assert response.json()["detail"] == "Please sign in"


def test_hosted_workspace_serves_current_ui(monkeypatch):
    monkeypatch.setenv("SESSION_SECRET", "test-only-session-secret-with-more-than-32-characters")
    hosted = importlib.import_module("api.index")
    response = TestClient(hosted.app).get("/")
    assert response.status_code == 200
    assert "ClinicMind" in response.text
    assert 'data-view="conversations"' in response.text
    assert 'data-view="activity"' in response.text
    assert 'data-view="evaluation"' not in response.text
    assert 'id="seedDemo"' not in response.text
