"""GET /api/health (T25.S2): for the Docker healthcheck and CI. The app answers while LM Studio is down (comments then
go to review), and the answer names no internal address."""
from moderator import config, db, policy


def test_public_health_says_only_whether_the_app_runs(client, monkeypatch):
    """Unauthenticated: no model name, policy or gate setting, and no call to LM Studio."""
    from moderator import api

    def no_call(*args, **kwargs):
        raise AssertionError("the public health check called LM Studio")
    monkeypatch.setattr(api.httpx, "get", no_call)
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json() == {"status": "ok", "database": {"ok": True}}


def test_health_reports_the_database_the_model_and_the_policy(client, admin_headers):
    r = client.get("/api/health", headers=admin_headers)
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok" and body["database"] == {"ok": True}
    assert body["llm"] == {"reachable": True, "model": config.MODEL_NAME, "model_listed": True}
    assert body["policy"] == policy.active().version_label
    assert body["decision_gate"] is False                # off in the test settings
    assert "127.0.0.1" not in r.text and "http" not in r.text


def test_health_stays_up_without_the_model(client, monkeypatch, admin_headers):
    monkeypatch.setattr(config, "LLM_BASE_URL", "http://127.0.0.1:9/v1")
    body = client.get("/api/health", headers=admin_headers).json()
    assert body["status"] == "ok" and body["llm"]["reachable"] is False


def test_health_is_503_when_the_database_cannot_be_read(client, monkeypatch):
    def broken():
        raise db.sqlite3.OperationalError("disk I/O error")
    monkeypatch.setattr(db, "ping", broken)
    r = client.get("/api/health")
    assert r.status_code == 503 and r.json()["database"] == {"ok": False}
    assert "disk" not in r.text
