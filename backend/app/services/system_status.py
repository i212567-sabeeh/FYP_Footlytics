"""Processing availability from Redis/RQ, cached briefly and free of connection details.

RQ workers keep a heartbeat key that expires about seven minutes after a worker
dies without cleanup, so "no worker" is reliable within that window; a worker
stopped normally deregisters immediately.
"""

import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import Depends, Request
from redis import Redis
from redis.exceptions import RedisError
from rq.serializers import JSONSerializer
from rq.worker import Worker, WorkerStatus

from app.core.config import Settings
from app.workers.queue import rq_queue

CACHE_SECONDS = 5.0


@dataclass(frozen=True)
class WorkerAvailability:
    redis: Literal["ok", "unavailable"]
    workers: int = 0
    busy: int = 0
    last_heartbeat_age_seconds: float | None = None

    @property
    def idle(self) -> int:
        return self.workers - self.busy

    @property
    def status(self) -> Literal["available", "busy", "unavailable", "unknown"]:
        if self.redis != "ok":
            return "unknown"
        if not self.workers:
            return "unavailable"
        return "busy" if not self.idle else "available"


def probe_workers(settings: Settings) -> WorkerAvailability:
    """Workers registered on this application's queue, from a short-timeout client."""
    timeout = min(settings.redis_connect_timeout_seconds, 1.0)
    connection = Redis.from_url(
        settings.redis_url, socket_connect_timeout=timeout, socket_timeout=timeout
    )
    try:
        queue = rq_queue(settings, connection)
        workers = Worker.all(
            connection=connection, queue=queue, serializer=JSONSerializer
        )
        now = datetime.now(UTC)
        ages = [
            (now - worker.last_heartbeat).total_seconds()
            for worker in workers
            if worker.last_heartbeat is not None
        ]
        busy = sum(worker.get_state() == WorkerStatus.BUSY for worker in workers)
        return WorkerAvailability(
            redis="ok",
            workers=len(workers),
            busy=busy,
            last_heartbeat_age_seconds=max(0.0, min(ages)) if ages else None,
        )
    except RedisError:
        return WorkerAvailability(redis="unavailable")
    finally:
        connection.close()


class WorkerStatusCache:
    """One probe per CACHE_SECONDS per process, shared by all requests."""

    def __init__(self, settings: Settings, probe=probe_workers):
        self.settings, self.probe = settings, probe
        self.lock = threading.Lock()
        self.value: WorkerAvailability | None = None
        self.checked = 0.0

    def __call__(self) -> WorkerAvailability:
        with self.lock:
            if self.value is None or time.monotonic() - self.checked >= CACHE_SECONDS:
                self.value = self.probe(self.settings)
                self.checked = time.monotonic()
            return self.value


async def get_worker_status(request: Request) -> WorkerStatusCache:
    if not hasattr(request.app.state, "worker_status"):
        request.app.state.worker_status = WorkerStatusCache(request.app.state.settings)
    return request.app.state.worker_status


WorkerStatusDependency = Annotated[WorkerStatusCache, Depends(get_worker_status)]
