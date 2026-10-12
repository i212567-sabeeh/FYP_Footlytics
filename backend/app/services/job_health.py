"""Is an active job plausibly progressing? Pure rules over its last state change.

A queued job waits for a worker; it becomes stale only after the queued threshold
*and* evidence that nothing will claim it (no worker, an idle worker that did not
take it, or an unreachable queue). Behind a busy worker it is merely delayed. A
running job becomes stale when its last progress report is older than the running
threshold; workers report every few seconds, so total runtime is never used.

Queued jobs may always be cancelled (nothing has started). Running jobs may be
marked abandoned only once stale, since a healthy worker may still finish them.
"""

from collections.abc import Callable
from datetime import datetime

from app.core.config import Settings
from app.core.jobs import JobStatus
from app.schemas.media import JobHealthRead, ProcessingJobRead
from app.services.system_status import WorkerAvailability


def assess_job(
    status: str,
    last_change: datetime,
    now: datetime,
    settings: Settings,
    availability: Callable[[], WorkerAvailability],
) -> JobHealthRead | None:
    """``availability`` is called only when the answer depends on it."""
    waited = (now - last_change).total_seconds()
    if status == JobStatus.QUEUED:
        threshold = settings.job_queued_stale_seconds
        state, reason = "ok", None
        if waited >= threshold:
            workers = availability()
            if workers.redis != "ok":
                state, reason = "stale", "queue_unreachable"
            elif not workers.workers:
                state, reason = "stale", "no_worker"
            elif workers.idle:
                state, reason = "stale", "not_claimed"
            else:
                state, reason = "delayed", "worker_busy"
        return JobHealthRead(
            state=state,
            reason=reason,
            waiting_since=last_change,
            stale_after_seconds=threshold,
            can_cancel=True,
            recovery_action="cancel",
        )
    if status == JobStatus.RUNNING:
        threshold = settings.job_running_stale_seconds
        stale = waited >= threshold
        return JobHealthRead(
            state="stale" if stale else "ok",
            reason="no_progress" if stale else None,
            waiting_since=last_change,
            stale_after_seconds=threshold,
            can_cancel=stale,
            recovery_action="abandon" if stale else None,
        )
    return None


def describe_jobs(
    jobs: list[ProcessingJobRead],
    now: datetime,
    settings: Settings,
    availability: Callable[[], WorkerAvailability],
) -> list[ProcessingJobRead]:
    """Attach health to active jobs; probe workers at most once per response."""
    cached: list[WorkerAvailability] = []

    def once() -> WorkerAvailability:
        if not cached:
            cached.append(availability())
        return cached[0]

    for job in jobs:
        job.health = assess_job(job.status, job.updated_at, now, settings, once)
    return jobs
