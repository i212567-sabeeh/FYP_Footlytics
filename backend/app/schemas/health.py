from typing import Literal

from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: Literal["ok"]
    application: Literal["FOOTLYTICS"]


class WorkerReadiness(BaseModel):
    # unknown: Redis could not be reached, so workers cannot be counted.
    status: Literal["available", "busy", "unavailable", "unknown"]
    count: int
    busy: int
    last_heartbeat_seconds_ago: float | None


class ReadinessResponse(BaseModel):
    """Component states only; no hosts, ports, queue names or credentials."""

    status: Literal["ready", "degraded", "unavailable"]
    api: Literal["ok"]
    database: Literal["ok", "unavailable"]
    redis: Literal["ok", "unavailable"]
    worker: WorkerReadiness
