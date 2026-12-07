"""Incident -> code patch job wiring.

The API only *queues* and *records* patch jobs. A separate host process (``healops-patcher``)
holding its own token claims a job and runs ``app.patches.propose_patch``: isolated Codex
container, exact file allowlist, networkless tests, branch push and pull request. Nothing here
merges, pushes to a default branch or deploys. Gates, all required:

- ``HEALOPS_AUTO_PATCH=true`` for automatic queueing (an admin may also queue manually);
- the service is registered in ``HEALOPS_PATCH_SERVICES`` (and the monitor allowlist);
- the incident has actionable evidence: an exception/stack trace in its logs. Health-check-only
  faults never trigger a code change;
- no active or open-PR job for the same error signature, and the per-service daily limit.
"""

import hashlib
import re
from datetime import timedelta

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.common import event, require
from app.db import get_session
from app.models import Diagnosis, Incident, PatchJob, utcnow
from app.redaction import redact
from app.settings import settings

ACTIVE = {"queued", "running"}
DEDUP = ACTIVE | {"pr_opened", "validated"}
EVIDENCE_CHARS = 2500
_TRACE = re.compile(
    r"Traceback \(most recent call last\)"
    r"|Exception in thread"
    r"|^\s+at [\w.$<>]+\([^)]*\)"
    r"|\b[\w$]+(?:\.[\w$]+)*(?:Exception|Error):"  # RuntimeError: x / java.io.IOException: x
    # Qualified class name, e.g. java.lang.NullPointerException
    r"|\b[\w$]+(?:\.[\w$]+)+(?:Exception|Error)\b",
    re.M,
)
_VOLATILE = re.compile(r"0x[0-9a-fA-F]+|\d+|'[^']*'|\"[^\"]*\"")


def actionable(logs: str) -> bool:
    """True only for logs that contain an exception or stack trace a patch can target."""
    return bool(logs) and _TRACE.search(logs) is not None


def signature(service: str, logs: str) -> str:
    """Stable fingerprint of the last exception line, ignoring numbers, ids and quoted values."""
    lines = [line for line in logs.splitlines() if _TRACE.search(line)]
    anchor = _VOLATILE.sub("#", (lines[-1] if lines else logs[-200:]).strip())
    return hashlib.sha256(f"{service}\n{anchor}".encode()).hexdigest()[:32]


def serialize_patch(job: PatchJob | None, include_diff: bool = True) -> dict | None:
    if job is None:
        return None
    data = {
        "id": job.id,
        "status": job.status,
        "trigger": job.trigger,
        "branch": job.branch,
        "pr_url": job.pr_url,
        "files": job.files or [],
        "error": job.error,
        "created_at": job.created_at,
        "updated_at": job.updated_at,
    }
    if include_diff:
        data.update(diff=job.diff, test_output=job.test_output)
    return data


def patch_for(db: Session, incident_id: int) -> PatchJob | None:
    return db.scalar(select(PatchJob).where(PatchJob.incident_id == incident_id))


def queue_patch(db: Session, incident: Incident, trigger: str) -> tuple[PatchJob | None, str]:
    """Queue a patch job if every gate passes. Returns (job, reason) and never raises."""
    if incident.container_name not in settings.patch_services:
        return None, "service is not registered for code patches"
    existing = patch_for(db, incident.id)
    if existing is not None:
        return existing, "incident already has a patch job"
    if not actionable(incident.logs or ""):
        return None, "no exception or stack trace in captured logs"
    sig = signature(incident.container_name, incident.logs)
    duplicate = db.scalar(
        select(PatchJob).where(
            PatchJob.service == incident.container_name,
            PatchJob.signature == sig,
            PatchJob.status.in_(DEDUP),
            PatchJob.created_at >= utcnow() - timedelta(days=7),
        )
    )
    if duplicate is not None:
        return None, f"same error already handled by patch job #{duplicate.id}"
    today = db.scalar(
        select(func.count())
        .select_from(PatchJob)
        .where(
            PatchJob.service == incident.container_name,
            PatchJob.created_at >= utcnow() - timedelta(days=1),
        )
    )
    if today >= settings.healops_patch_daily_limit:
        return None, "daily patch limit reached"
    job = PatchJob(
        incident_id=incident.id,
        service=incident.container_name,
        signature=sig,
        trigger=trigger,
        files=[],
    )
    db.add(job)
    db.flush()
    event(db, incident, "patch_queued", f"job #{job.id} ({trigger})")
    return job, "queued"


def maybe_auto_patch(db: Session, incident: Incident) -> None:
    if not settings.healops_auto_patch or incident.container_name not in settings.patch_services:
        return
    job, reason = queue_patch(db, incident, "auto")
    if job is None:
        event(db, incident, "patch_skipped", reason)


def admin_dep(authorization: str = Header(default="")):
    require(authorization, settings.healops_api_token)


def patcher_dep(authorization: str = Header(default="")):
    require(authorization, settings.healops_patcher_token)


admin_router = APIRouter(prefix="/api", dependencies=[Depends(admin_dep)], tags=["patches"])
patcher_router = APIRouter(
    prefix="/api/patcher", dependencies=[Depends(patcher_dep)], tags=["patcher"]
)


@admin_router.get("/patches")
def list_patches(db: Session = Depends(get_session)):
    jobs = db.scalars(select(PatchJob).order_by(PatchJob.id.desc()).limit(50)).all()
    return [{**serialize_patch(j, include_diff=False), "incident_id": j.incident_id,
             "service": j.service} for j in jobs]


@admin_router.post("/incidents/{incident_id}/patch")
def request_patch(incident_id: int, db: Session = Depends(get_session)):
    incident = db.get(Incident, incident_id)
    if incident is None:
        raise HTTPException(404)
    job, reason = queue_patch(db, incident, "admin")
    if job is None or reason != "queued":
        raise HTTPException(409, f"Patch not queued: {reason}")
    db.commit()
    return serialize_patch(job)


@admin_router.post("/patches/{job_id}/cancel")
def cancel_patch(job_id: int, db: Session = Depends(get_session)):
    job = db.get(PatchJob, job_id)
    if job is None or job.status != "queued":
        raise HTTPException(409, "Only queued patch jobs can be cancelled")
    job.status = "cancelled"
    event(db, db.get(Incident, job.incident_id), "patch_cancelled", f"job #{job.id}")
    db.commit()
    return serialize_patch(job)


def _expire_leases(db: Session) -> None:
    cutoff = utcnow() - timedelta(minutes=settings.healops_patch_lease_minutes)
    for job in db.scalars(
        select(PatchJob).where(PatchJob.status == "running", PatchJob.updated_at < cutoff)
    ).all():
        job.status = "failed"
        job.error = "Patcher lease expired without a result; not retried automatically"
        incident = db.get(Incident, job.incident_id)
        event(db, incident, "patch_failed", f"job #{job.id}: lease expired")


@patcher_router.post("/claim")
def claim_patch(db: Session = Depends(get_session)):
    _expire_leases(db)
    db.commit()
    job = db.scalar(
        select(PatchJob)
        .where(PatchJob.status == "queued", PatchJob.service.in_(settings.patch_services))
        .order_by(PatchJob.id)
    )
    if job is None:
        return {"job": None}
    claimed = db.execute(
        update(PatchJob)
        .where(PatchJob.id == job.id, PatchJob.status == "queued")
        .values(status="running", updated_at=utcnow())
    ).rowcount
    if not claimed:
        db.rollback()
        return {"job": None}
    incident = db.get(Incident, job.incident_id)
    diagnosis = db.scalar(
        select(Diagnosis).where(Diagnosis.incident_id == incident.id).order_by(Diagnosis.id.desc())
    )
    event(db, incident, "patch_started", f"job #{job.id}")
    db.commit()
    # Only redacted, bounded context leaves the API; it is untrusted data for the model.
    logs = redact(incident.logs or "")[0][-EVIDENCE_CHARS:]
    evidence = [logs[i:i + 500] for i in range(0, len(logs), 500)][:5]
    return {
        "job": {
            "id": job.id,
            "incident_id": incident.id,
            "service": job.service,
            "cause": redact(diagnosis.cause if diagnosis else "Application exception")[0][:1000],
            "evidence": evidence,
        }
    }


class PatchResult(BaseModel):
    outcome: str = Field(pattern="^(pr_opened|validated|failed)$")
    branch: str = Field(default="", max_length=200)
    pr_url: str = Field(default="", max_length=500)
    files: list[str] = Field(default_factory=list, max_length=50)
    diff: str = Field(default="", max_length=20000)
    test_output: str = Field(default="", max_length=4000)
    error: str = Field(default="", max_length=2000)


@patcher_router.post("/jobs/{job_id}/result")
def record_patch_result(job_id: int, result: PatchResult, db: Session = Depends(get_session)):
    job = db.get(PatchJob, job_id)
    if job is None or job.status != "running":
        raise HTTPException(409, "Patch job is not running")
    if result.outcome == "pr_opened" and not re.fullmatch(
        r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+", result.pr_url
    ):
        raise HTTPException(422, "pr_opened requires a GitHub pull request URL")
    job.status = result.outcome
    job.branch = result.branch
    job.pr_url = result.pr_url if result.outcome == "pr_opened" else ""
    job.files = result.files
    job.diff = redact(result.diff)[0]
    job.test_output = redact(result.test_output)[0]
    job.error = redact(result.error)[0]
    incident = db.get(Incident, job.incident_id)
    detail = {
        "pr_opened": f"job #{job.id}: {job.pr_url}",
        "validated": f"job #{job.id}: tests passed, publishing disabled",
        "failed": f"job #{job.id}: {job.error[:300]}",
    }[result.outcome]
    event(db, incident, f"patch_{result.outcome}", detail)
    db.commit()
    return serialize_patch(job)
