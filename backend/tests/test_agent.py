import os

os.environ.setdefault("HEALOPS_API_TOKEN", "test-admin-secret")
os.environ.setdefault("HEALOPS_WORKER_TOKEN", "test-worker-secret")
os.environ.setdefault("HEALOPS_DB_URL", "sqlite://")

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db import Base, get_session
from app.main import app
from app.models import Approval, RemediationPlan
from app.redaction import redact
from app.settings import settings

ADMIN = {"Authorization": "Bearer test-admin-secret"}
WORKER = {"Authorization": "Bearer test-worker-secret"}
AGENT = {"Authorization": "Bearer test-agent-secret"}
SECRET_LOGS = (
    "Traceback (most recent call last):\n"
    "RuntimeError: db down\n"
    "SPRING_DATASOURCE_PASSWORD=hunter2hunter2\n"
    "Authorization: Bearer abcdefghijklmnop1234\n"
    "jdbc:mysql://pw3user:s3cretpass@db:3306/pw3\n"
    "leaked test-admin-secret in a log line\n"
    "contact ops@example.com\n"
)


@pytest.fixture
def engine():
    settings.healops_db_url = "sqlite://"
    settings.healops_api_token = "test-admin-secret"
    settings.healops_worker_token = "test-worker-secret"
    settings.healops_agent_token = "test-agent-secret"
    settings.healops_managed_containers = "healops-broken-app,pw3-app"
    settings.healops_auto_restart = False
    settings.healops_auto_approve_names = ""
    settings.healops_restart_limit = 2
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()
    settings.healops_agent_token = ""


@pytest.fixture
def client(engine):
    def session():
        with Session(engine) as db:
            yield db

    app.dependency_overrides[get_session] = session
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def observe(client, health="healthy", logs="", name="healops-broken-app", cid="container-1"):
    response = client.post(
        "/api/worker/observe",
        headers=WORKER,
        json={
            "id": cid,
            "name": name,
            "image": "demo:latest",
            "status": "running",
            "health": health,
            "exit_code": 0,
            "logs": logs,
        },
    )
    assert response.status_code == 200
    return response.json()


def test_agent_api_is_disabled_without_its_own_token(client):
    settings.healops_agent_token = ""
    for headers in ({}, ADMIN, WORKER, {"Authorization": "Bearer "}):
        assert client.get("/api/agent/services", headers=headers).status_code == 401


def test_agent_token_cannot_reach_admin_or_worker_endpoints(client):
    incident_id = observe(client, health="unhealthy", logs=SECRET_LOGS)["incident_id"]
    plan_id = client.get(f"/api/incidents/{incident_id}", headers=ADMIN).json()["plan"]["id"]
    assert client.get("/api/incidents", headers=AGENT).status_code == 401
    assert client.get("/api/containers", headers=AGENT).status_code == 401
    assert (
        client.post(f"/api/plans/{plan_id}/decision?approved=true", headers=AGENT).status_code
        == 401
    )
    assert client.post("/api/worker/claim", headers=AGENT).status_code == 401
    assert client.post(f"/api/worker/plans/{plan_id}/result", headers=AGENT,
                       json={"outcome": "success", "healthy": True}).status_code == 401
    # Admin and worker credentials do not grant agent access either.
    assert client.get("/api/agent/services", headers=ADMIN).status_code == 401
    assert client.get("/api/agent/services", headers=WORKER).status_code == 401


def test_agent_token_must_be_distinct(engine):
    settings.healops_agent_token = "test-admin-secret"
    with pytest.raises(RuntimeError, match="Agent credential"):
        with TestClient(app):
            pass


def test_services_and_health(client):
    observe(client)
    body = client.get("/api/agent/services", headers=AGENT).json()
    by_name = {s["name"]: s for s in body["services"]}
    assert set(by_name) == {"healops-broken-app", "pw3-app"}
    assert by_name["healops-broken-app"]["healthy"] is True
    assert by_name["pw3-app"]["observed"] is False and by_name["pw3-app"]["healthy"] is None
    assert body["monitor_online"] is True
    health = client.get("/api/agent/services/healops-broken-app/health", headers=AGENT).json()
    assert health["status"] == "running" and health["incidents_last_24h"] == 0
    assert any("latency" in limit for limit in health["observation_limits"])
    assert "logs" not in health
    unknown = client.get("/api/agent/services/postgres/health", headers=AGENT)
    assert unknown.status_code == 404


def test_incident_views_are_redacted(client):
    incident_id = observe(client, health="unhealthy", logs=SECRET_LOGS)["incident_id"]
    listing = client.get("/api/agent/incidents?service=healops-broken-app", headers=AGENT).json()
    assert [i["id"] for i in listing["incidents"]] == [incident_id]
    assert client.get("/api/agent/incidents?service=nope", headers=AGENT).status_code == 404
    detail = client.get(f"/api/agent/incidents/{incident_id}", headers=AGENT)
    evidence = client.get(f"/api/agent/incidents/{incident_id}/evidence", headers=AGENT)
    assert detail.status_code == evidence.status_code == 200
    assert "logs" not in detail.json()
    assert [e["kind"] for e in detail.json()["timeline"]] == ["detected", "diagnosed"]
    body = evidence.json()
    assert "RuntimeError: db down" in body["log_excerpt"]
    assert body["redactions"] >= 5
    for raw in (detail.text, evidence.text):
        for secret in ("hunter2", "abcdefghijklmnop1234", "s3cretpass", "test-admin-secret",
                       "ops@example.com"):
            assert secret not in raw
    trimmed = client.get(
        f"/api/agent/incidents/{incident_id}/evidence?max_log_lines=1", headers=AGENT
    ).json()
    assert trimmed["log_excerpt"].count("\n") == 0
    assert client.get("/api/agent/incidents/999", headers=AGENT).status_code == 404


def test_restart_request_never_approves_or_executes(client, engine):
    settings.healops_auto_restart = True  # even with the worker armed
    incident_id = observe(client, health="unhealthy", logs="boom")["incident_id"]
    url = f"/api/agent/incidents/{incident_id}/restart-approval-request"
    assert client.post(url, headers=AGENT, json={"reason": "short"}).status_code == 422
    reason = "Health check failing 3x, token=abc123456"
    first = client.post(url, headers=AGENT, json={"reason": reason})
    assert first.status_code == 200
    assert first.json()["created"] is True and first.json()["restart_executed"] is False
    again = client.post(url, headers=AGENT, json={"reason": "Asking a second time please"})
    assert again.json()["created"] is False
    with Session(engine) as db:
        plan = db.scalar(select(RemediationPlan))
        assert plan.status == "proposed"
        assert db.scalar(select(Approval)) is None
    assert client.post("/api/worker/claim", headers=WORKER).json() == {"plan": None}
    detail = client.get(f"/api/incidents/{incident_id}", headers=ADMIN).json()
    assert detail["status"] == "proposed"
    requested = [e for e in detail["events"] if e["kind"] == "approval_requested"]
    assert len(requested) == 1 and "abc123456" not in requested[0]["detail"]
    # Only the administrator decision makes the plan claimable.
    plan_id = detail["plan"]["id"]
    client.post(f"/api/plans/{plan_id}/decision?approved=true", headers=ADMIN)
    assert client.post("/api/worker/claim", headers=WORKER).json()["plan"]["id"] == plan_id
    late = client.post(url, headers=AGENT, json={"reason": "Too late, already running"})
    assert late.status_code == 409


def test_restart_request_requires_pending_plan(client):
    incident_id = observe(client, health="unhealthy")["incident_id"]
    observe(client)  # recovery cancels the plan
    response = client.post(
        f"/api/agent/incidents/{incident_id}/restart-approval-request",
        headers=AGENT,
        json={"reason": "Service looked unhealthy earlier"},
    )
    assert response.status_code == 409


def test_redaction_patterns():
    samples = {
        "password=pa55word!": "pa55word!",
        '{"api_key": "k-1234567890"}': "k-1234567890",
        "token eyJhbGciOi.eyJzdWIiOiIx.c2lnbmF0dXJl": "eyJzdWIiOiIx",
        "AKIAABCDEFGHIJKLMNOP": "AKIAABCDEFGHIJKLMNOP",
        "ghp_" + "a" * 36: "a" * 36,
        "redis://default:pw@cache:6379": ":pw@",
        "-----BEGIN RSA PRIVATE KEY-----\nMIIabc\n-----END RSA PRIVATE KEY-----": "MIIabc",
    }
    for text, secret in samples.items():
        cleaned, count = redact(text)
        assert secret not in cleaned and count >= 1, text
    assert redact("GET /health 200 in 12ms") == ("GET /health 200 in 12ms", 0)
