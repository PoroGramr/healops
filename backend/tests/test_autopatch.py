import os

os.environ.setdefault("HEALOPS_API_TOKEN", "test-admin-secret")
os.environ.setdefault("HEALOPS_WORKER_TOKEN", "test-worker-secret")
os.environ.setdefault("HEALOPS_DB_URL", "sqlite://")

import json
import subprocess
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import patcher, patches
from app.autopatch import actionable, signature
from app.db import Base, get_session
from app.main import app
from app.models import Approval, PatchJob, RemediationPlan, utcnow
from app.settings import settings

ADMIN = {"Authorization": "Bearer test-admin-secret"}
WORKER = {"Authorization": "Bearer test-worker-secret"}
AGENT = {"Authorization": "Bearer test-agent-secret"}
PATCHER = {"Authorization": "Bearer test-patcher-secret"}
TRACE = (
    "Traceback (most recent call last):\n"
    '  File "/app/main.py", line 42, in handler\n'
    "ZeroDivisionError: division by zero\n"
    "DB_PASSWORD=hunter2hunter2\n"
)


@pytest.fixture
def engine():
    settings.healops_api_token = "test-admin-secret"
    settings.healops_worker_token = "test-worker-secret"
    settings.healops_agent_token = "test-agent-secret"
    settings.healops_patcher_token = "test-patcher-secret"
    settings.healops_managed_containers = "healops-broken-app,other-app"
    settings.healops_auto_restart = False
    settings.healops_auto_approve_names = ""
    settings.healops_auto_patch = True
    settings.healops_patch_services = "healops-broken-app"
    settings.healops_patch_daily_limit = 3
    settings.healops_patch_lease_minutes = 60
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()
    settings.healops_agent_token = ""
    settings.healops_patcher_token = ""
    settings.healops_auto_patch = False
    settings.healops_patch_services = ""


@pytest.fixture
def client(engine):
    def session():
        with Session(engine) as db:
            yield db

    app.dependency_overrides[get_session] = session
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def fault(client, logs=TRACE, name="healops-broken-app", cid="c1"):
    r = client.post("/api/worker/observe", headers=WORKER, json={
        "id": cid, "name": name, "image": "demo:1", "status": "running",
        "health": "unhealthy", "exit_code": 0, "logs": logs,
    })
    assert r.status_code == 200
    return r.json()["incident_id"]


def recover(client, name="healops-broken-app", cid="c1"):
    client.post("/api/worker/observe", headers=WORKER, json={
        "id": cid, "name": name, "image": "demo:1", "status": "running", "health": "healthy",
    })


def incident(client, incident_id):
    return client.get(f"/api/incidents/{incident_id}", headers=ADMIN).json()


def kinds(client, incident_id):
    return [e["kind"] for e in incident(client, incident_id)["events"]]


def test_evidence_classification():
    assert actionable(TRACE)
    assert actionable('Exception in thread "main" java.lang.NullPointerException')
    assert actionable("java.io.IOException: closed\n\tat com.pw3.Svc.run(Svc.java:10)")
    assert not actionable("")
    assert not actionable("GET /break 500 Internal Server Error")
    assert not actionable("health check failed: connection refused")
    a = signature("svc", "KeyError: 'user-17'\nline 99")
    assert a == signature("svc", "KeyError: 'user-23'\nline 12")
    assert a != signature("svc", "ValueError: bad input")
    assert a != signature("other", "KeyError: 'user-17'")


def test_actionable_incident_is_queued_automatically(client):
    incident_id = fault(client)
    detail = incident(client, incident_id)
    assert detail["patch"]["status"] == "queued" and detail["patch"]["trigger"] == "auto"
    assert "patch_queued" in kinds(client, incident_id)
    # Queueing a code fix changes neither incident status nor the restart plan.
    assert detail["status"] == "proposed" and detail["plan"]["status"] == "proposed"


@pytest.mark.parametrize("change", ["disabled", "not_registered", "health_only"])
def test_gates_prevent_queueing(client, change):
    logs, name = TRACE, "healops-broken-app"
    if change == "disabled":
        settings.healops_auto_patch = False
    elif change == "not_registered":
        name = "other-app"
    else:
        logs = ""
    incident_id = fault(client, logs=logs, name=name)
    assert incident(client, incident_id)["patch"] is None
    if change == "health_only":
        events = incident(client, incident_id)["events"]
        assert {"kind": "patch_skipped"}.items() <= events[-1].items()
        assert "stack trace" in events[-1]["detail"]


def test_duplicate_error_and_daily_limit(client):
    first = fault(client, cid="c1")
    recover(client, cid="c1")
    second = fault(client, logs=TRACE.replace("42", "77"), cid="c2")
    assert incident(client, second)["patch"] is None
    assert "same error" in incident(client, second)["events"][-1]["detail"]
    settings.healops_patch_daily_limit = 2
    recover(client, cid="c2")
    third = fault(client, logs="Traceback (most recent call last):\nKeyError: 'x'", cid="c3")
    recover(client, cid="c3")
    fourth = fault(client, logs="Traceback (most recent call last):\nTypeError: y", cid="c4")
    assert incident(client, first)["patch"] and incident(client, third)["patch"]
    assert incident(client, fourth)["patch"] is None
    assert "daily patch limit" in incident(client, fourth)["events"][-1]["detail"]


def test_token_scopes(client, engine):
    fault(client)
    assert client.post("/api/patcher/claim", headers=ADMIN).status_code == 401
    assert client.post("/api/patcher/claim", headers=WORKER).status_code == 401
    assert client.post("/api/patcher/claim", headers=AGENT).status_code == 401
    assert client.get("/api/incidents", headers=PATCHER).status_code == 401
    assert client.post("/api/worker/claim", headers=PATCHER).status_code == 401
    assert client.get("/api/agent/services", headers=PATCHER).status_code == 401
    assert client.post("/api/plans/1/decision?approved=true", headers=PATCHER).status_code == 401
    settings.healops_patcher_token = "test-worker-secret"
    with pytest.raises(RuntimeError, match="must all differ"):
        with TestClient(app):
            pass


def test_claim_hands_out_redacted_context_once(client):
    incident_id = fault(client)
    job = client.post("/api/patcher/claim", headers=PATCHER).json()["job"]
    assert job["incident_id"] == incident_id and job["service"] == "healops-broken-app"
    blob = json.dumps(job)
    assert "ZeroDivisionError" in blob and "hunter2" not in blob
    assert len(job["evidence"]) <= 5 and all(len(e) <= 500 for e in job["evidence"])
    assert client.post("/api/patcher/claim", headers=PATCHER).json() == {"job": None}
    assert incident(client, incident_id)["patch"]["status"] == "running"


def test_results_are_validated_and_recorded(client, engine):
    incident_id = fault(client)
    job_id = client.post("/api/patcher/claim", headers=PATCHER).json()["job"]["id"]
    url = f"/api/patcher/jobs/{job_id}/result"
    bad = client.post(url, headers=PATCHER, json={"outcome": "pr_opened", "pr_url": "http://evil"})
    assert bad.status_code == 422
    merged = client.post(url, headers=PATCHER, json={"outcome": "merged"})
    assert merged.status_code == 422
    ok = client.post(url, headers=PATCHER, json={
        "outcome": "pr_opened", "pr_url": "https://github.com/o/r/pull/5",
        "branch": "healops/incident-1", "files": ["app.py"],
        "diff": "-x\n+y token=abcdefgh123", "test_output": "1 passed",
    })
    assert ok.status_code == 200
    patch = incident(client, incident_id)["patch"]
    assert patch["status"] == "pr_opened" and patch["pr_url"].endswith("/pull/5")
    assert "abcdefgh123" not in patch["diff"]
    assert "patch_pr_opened" in kinds(client, incident_id)
    assert client.post(url, headers=PATCHER, json={"outcome": "failed"}).status_code == 409
    with Session(engine) as db:  # a PR never approves or runs a restart
        assert db.scalar(select(Approval)) is None
        assert db.scalar(select(RemediationPlan)).status == "proposed"
    agent = client.get(f"/api/agent/incidents/{incident_id}", headers=AGENT).json()
    assert agent["code_patch"]["status"] == "pr_opened"


def test_lease_expiry_fails_closed(client, engine):
    incident_id = fault(client)
    client.post("/api/patcher/claim", headers=PATCHER)
    with Session(engine) as db:
        job = db.scalar(select(PatchJob))
        job.updated_at = utcnow() - timedelta(hours=2)
        db.commit()
    assert client.post("/api/patcher/claim", headers=PATCHER).json() == {"job": None}
    patch = incident(client, incident_id)["patch"]
    assert patch["status"] == "failed" and "lease expired" in patch["error"]


def test_admin_manual_queue_and_cancel(client):
    settings.healops_auto_patch = False
    health_only = fault(client, logs="", cid="c1")
    r = client.post(f"/api/incidents/{health_only}/patch", headers=ADMIN)
    assert r.status_code == 409 and "stack trace" in r.json()["detail"]
    recover(client, cid="c1")
    incident_id = fault(client, cid="c2")
    assert client.post(f"/api/incidents/{incident_id}/patch", headers=AGENT).status_code == 401
    job = client.post(f"/api/incidents/{incident_id}/patch", headers=ADMIN).json()
    assert job["trigger"] == "admin" and job["status"] == "queued"
    assert client.post(f"/api/incidents/{incident_id}/patch", headers=ADMIN).status_code == 409
    assert client.post(f"/api/patches/{job['id']}/cancel", headers=ADMIN).json()["status"] == (
        "cancelled"
    )
    assert client.post("/api/patcher/claim", headers=PATCHER).json() == {"job": None}
    assert client.get("/api/patches", headers=ADMIN).json()[0]["status"] == "cancelled"


def git(repo: Path, *args):
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def test_incident_to_pull_request_end_to_end(client, tmp_path, monkeypatch):
    """Observe a crash -> auto-queue -> patcher claims -> real worktree patch flow -> PR."""
    repo, remote = tmp_path / "source", tmp_path / "remote.git"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.name", "HealOps Test")
    git(repo, "config", "user.email", "test@example.invalid")
    (repo / "app.py").write_text("def ratio(a, b):\n    return a / b\n")
    git(repo, "add", "app.py")
    git(repo, "commit", "-m", "baseline")
    subprocess.run(["git", "init", "--bare", str(remote)], check=True, capture_output=True)
    git(repo, "remote", "add", "origin", str(remote))
    (tmp_path / "auth.json").write_text("test-only")
    policy = patches.PatchPolicy(
        repo, "example/project", frozenset({"app.py"}), "sha256:" + "a" * 64,
        ("python", "-m", "pytest"), "sha256:" + "b" * 64, tmp_path / "auth.json",
    )
    seen = {}
    real = patches.command

    def external(argv, cwd, timeout, input_text=None):
        if argv[:2] == ["docker", "image"]:
            return "sha256:" + "a" * 64
        if argv[:2] == ["docker", "run"] and "--dangerously-bypass-approvals-and-sandbox" in argv:
            seen["prompt"] = input_text
            (cwd / "app.py").write_text(
                "def ratio(a, b):\n    return a / b if b else 0.0\n"
            )
            return "patched"
        if argv[:2] == ["docker", "run"]:
            assert "--network" in argv and "none" in argv
            return "3 passed"
        if argv[:3] == ["gh", "pr", "create"]:
            seen["body"] = argv[argv.index("--body") + 1]
            return "https://github.com/example/project/pull/12"
        return real(argv, cwd, timeout, input_text)

    monkeypatch.setattr(patches, "command", external)
    incident_id = fault(client)
    patcher_client = TestClient(app, headers=PATCHER)
    result = patcher.run_once(patcher_client, {"healops-broken-app": (policy, True)})
    assert result["outcome"] == "pr_opened"
    assert "ZeroDivisionError" in seen["prompt"] and "hunter2" not in seen["prompt"]
    assert f"incident #{incident_id}" in seen["body"] and "3 passed" in seen["body"]
    patch = incident(client, incident_id)["patch"]
    assert patch["status"] == "pr_opened"
    assert patch["pr_url"] == "https://github.com/example/project/pull/12"
    assert patch["files"] == ["app.py"] and "if b else 0.0" in patch["diff"]
    branch = subprocess.run(
        ["git", "--git-dir", str(remote), "show-ref", "--verify",
         f"refs/heads/healops/incident-{incident_id}"], capture_output=True,
    )
    assert branch.returncode == 0
    main_ref = subprocess.run(
        ["git", "--git-dir", str(remote), "show-ref", "--verify", "refs/heads/main"],
        capture_output=True,
    )
    assert main_ref.returncode != 0  # nothing was pushed to the default branch
    assert (repo / "app.py").read_text().endswith("return a / b\n")
    assert patcher.run_once(patcher_client, {"healops-broken-app": (policy, True)}) is None


def test_patcher_reports_failures_and_missing_policy(client):
    fault(client, cid="c1")
    patcher_client = TestClient(app, headers=PATCHER)
    missing = patcher.run_once(patcher_client, {})
    assert missing["outcome"] == "failed" and "No local patch policy" in missing["error"]
    recover(client, cid="c1")
    incident_id = fault(client, logs="Traceback (most recent call last):\nKeyError: 'k'", cid="c2")

    def broken(*args, **kwargs):
        raise RuntimeError("Patch touched unregistered paths or changed nothing")

    result = patcher.run_once(patcher_client, {"healops-broken-app": (None, True)}, broken)
    assert result["outcome"] == "failed"
    assert "unregistered" in incident(client, incident_id)["patch"]["error"]


def test_patcher_config_guards(tmp_path):
    assert patcher.check_api_url("http://127.0.0.1:8088/") == "http://127.0.0.1:8088"
    assert patcher.check_api_url("https://healops.example") == "https://healops.example"
    with pytest.raises(ValueError):
        patcher.check_api_url("http://10.1.2.3:8088")
    bad = tmp_path / "policy.json"
    bad.write_text(json.dumps({"svc": {
        "repository": str(tmp_path), "github_repo": "o/r", "allowed_files": ["../.env"],
        "test_image": "sha256:" + "a" * 64, "test_command": ["true"],
        "codex_image": "sha256:" + "b" * 64, "codex_auth": str(bad),
    }}))
    with pytest.raises(ValueError):
        patcher.load_policies(bad)
