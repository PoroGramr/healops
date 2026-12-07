import hmac
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models import Container, Incident, IncidentEvent, IncidentStatus, utcnow

OPEN = {
    s.value for s in IncidentStatus if s not in (IncidentStatus.RESOLVED, IncidentStatus.FAILED)
}
STALE_AFTER = timedelta(seconds=20)


def require(token: str, expected: str) -> None:
    if not expected or not hmac.compare_digest(token, f"Bearer {expected}"):
        raise HTTPException(401, "Invalid credentials")


def event(db: Session, incident: Incident, kind: str, detail: str = ""):
    db.add(IncidentEvent(incident_id=incident.id, kind=kind, detail=detail))


def stale(container: Container) -> bool:
    # SQLite returns naive UTC timestamps; normalize both sides before comparing.
    return utcnow().replace(tzinfo=None) - container.last_seen.replace(tzinfo=None) > STALE_AFTER
