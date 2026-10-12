import logging

from fastapi import APIRouter, Response
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.database.dependencies import DatabaseSession
from app.schemas.health import HealthResponse, ReadinessResponse, WorkerReadiness
from app.services.system_status import WorkerStatusDependency

router = APIRouter(tags=["health"])
logger = logging.getLogger(__name__)


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    """Report API liveness without requiring Redis, a database or CV models."""
    return HealthResponse(status="ok", application="FOOTLYTICS")


@router.get("/health/ready", response_model=ReadinessResponse)
def readiness(
    response: Response, session: DatabaseSession, workers: WorkerStatusDependency
) -> ReadinessResponse:
    """Can the system process work? 503 only when the database is unreachable;
    a Redis or worker outage is reported as degraded (reads still work)."""
    try:
        session.execute(text("SELECT 1"))
        database = "ok"
    except SQLAlchemyError:
        logger.warning("Readiness check: database unavailable", exc_info=True)
        database = "unavailable"
    availability = workers()
    worker = WorkerReadiness(
        status=availability.status,
        count=availability.workers,
        busy=availability.busy,
        last_heartbeat_seconds_ago=None
        if availability.last_heartbeat_age_seconds is None
        else round(availability.last_heartbeat_age_seconds, 1),
    )
    if database != "ok":
        status = "unavailable"
        response.status_code = 503
    elif availability.redis != "ok" or worker.status == "unavailable":
        status = "degraded"
    else:
        status = "ready"
    return ReadinessResponse(
        status=status,
        api="ok",
        database=database,
        redis=availability.redis,
        worker=worker,
    )
