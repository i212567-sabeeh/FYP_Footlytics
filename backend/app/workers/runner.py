"""Long-running RQ worker: Redis outages pause processing, they never end it.

While idle, RQ blocks in BLPOP for ``dequeue_timeout`` (worker TTL - 15 s) and
needs a socket timeout longer than that. The API's Redis client deliberately uses
a short timeout so requests fail fast, so the worker builds its own client and
opens no connection before RQ has configured the pool (an earlier connection
kept the 2 s API timeout and later ended the idle BLPOP as a "Redis connection
timeout"). Transient Redis failures are retried with capped backoff. The process
exits only on a stop signal, burst completion, or repeated loop failures while
Redis itself is reachable.
"""

import logging
import math
import os
import time
from collections.abc import Callable

from redis import Redis
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import RedisError
from redis.exceptions import TimeoutError as RedisTimeoutError
from rq.exceptions import DequeueTimeout
from rq.job import Job
from rq.queue import Queue
from rq.serializers import JSONSerializer
from rq.utils import now as rq_now
from rq.worker import Worker, WorkerStatus

from app.core.config import Settings
from app.services.storage_cleanup import remove_stale_temporaries
from app.workers.queue import redis_connection, rq_queue

logger = logging.getLogger(__name__)

TRANSIENT_REDIS_ERRORS = (RedisConnectionError, RedisTimeoutError)
RECONNECT_INITIAL_SECONDS = 1.0
RECONNECT_MAX_SECONDS = 30.0
# A loop that ran this long, or processed a job, was not a crash loop.
STABLE_RUN_SECONDS = 300.0
MAX_UNEXPECTED_STOPS = 5
# Waiting for a work horse that outlived its loop: poll this often, and stop it
# when RQ's own monitor would have, this long past the job's time limit.
HORSE_POLL_SECONDS = 1.0
HORSE_KILL_GRACE_SECONDS = 60.0


def worker_connection(settings: Settings) -> Redis:
    """Client for the long-lived worker; RQ sets its socket timeout.

    ``socket_timeout`` stays unset so RQ raises it above the idle BLPOP duration
    before the first connection exists. The health check replaces sockets that
    went stale while idle instead of failing on them.
    """
    return Redis.from_url(
        settings.redis_url,
        socket_connect_timeout=settings.redis_connect_timeout_seconds,
        socket_keepalive=True,
        health_check_interval=30,
    )


def redis_reachable(settings: Settings) -> bool:
    """Short-timeout probe on a separate client, so a down Redis answers quickly."""
    client = redis_connection(settings)
    try:
        return bool(client.ping())
    except RedisError:
        return False
    finally:
        client.close()


class FootlyticsWorker(Worker):
    """RQ worker whose idle wait survives transient Redis failures."""

    # Set only by a SIGINT/SIGTERM warm-shutdown request, never by a Redis error.
    stop_requested = False
    # The job whose work horse is monitored; kept when the monitor stops early on a
    # Redis error while that horse still runs (see _finish_running_job).
    monitored_job: Job | None = None

    def monitor_work_horse(self, job: Job, queue: Queue) -> None:
        self.monitored_job = job
        super().monitor_work_horse(job, queue)
        self.monitored_job = None

    def poll_horse(self) -> int | None:
        """The work horse's wait status once it has exited (reaping it), else None."""
        try:
            pid, status = os.waitpid(self.horse_pid, os.WNOHANG)
        except ChildProcessError:  # Already reaped elsewhere: nothing to report.
            return 0
        return status if pid else None

    def request_stop(self, signum, frame):
        self.stop_requested = True
        try:
            super().request_stop(signum, frame)
        except RedisError as error:
            # Only RQ's Redis record of the request is lost; it is still honoured,
            # and a signal handler must not raise into a wait for a running job.
            logger.warning(
                "Stop request kept; Redis could not record it (%s)",
                type(error).__name__,
            )

    def dequeue_job_and_maintain_ttl(
        self, timeout: int | None, max_idle_time: int | None = None
    ) -> tuple[Job, Queue] | None:
        """RQ 2.12's idle loop, with Redis timeouts treated as temporary outages.

        Upstream retries connection errors here but quits the whole worker on a
        Redis TimeoutError. Both are now an outage: drop the pooled sockets, wait
        with capped backoff and resume listening once Redis answers again.
        """
        result = None
        names = ",".join(self.queue_names())
        self.set_state(WorkerStatus.IDLE)
        self.procline("Listening on " + names)
        idle_started = time.monotonic()
        idle_time_left = max_idle_time
        outage_started: float | None = None
        delay, attempt = RECONNECT_INITIAL_SECONDS, 0
        while True:
            try:
                self.heartbeat()
                if outage_started is not None:
                    logger.info(
                        "Worker recovered: Redis connection restored after %.0f s; "
                        "listening on %s again",
                        time.monotonic() - outage_started,
                        names,
                    )
                    outage_started = None
                    delay, attempt = RECONNECT_INITIAL_SECONDS, 0
                if self.should_run_maintenance_tasks:
                    self.run_maintenance_tasks()
                if timeout is not None and idle_time_left is not None:
                    timeout = min(timeout, idle_time_left)
                result = self.queue_class.dequeue_any(
                    self._ordered_queues,
                    timeout,
                    connection=self.connection,
                    job_class=self.job_class,
                    serializer=self.serializer,
                    death_penalty_class=self.death_penalty_class,
                )
                if result is not None:
                    job, queue = result
                    self.reorder_queues(reference_queue=queue)
                    job.redis_server_version = self.get_redis_server_version()
                    self.log.info("Worker %s: %s: %s", self.name, queue.name, job.id)
                break
            except DequeueTimeout:
                if max_idle_time is not None:
                    idle_for = time.monotonic() - idle_started
                    idle_time_left = math.ceil(max_idle_time - idle_for)
                    if idle_time_left <= 0:
                        break
            except TRANSIENT_REDIS_ERRORS as error:
                attempt += 1
                if outage_started is None:
                    outage_started = time.monotonic()
                    logger.warning(
                        "Redis temporarily unavailable while waiting for jobs (%s). "
                        "Processing is paused; queued jobs stay queued.",
                        type(error).__name__,
                    )
                # Half-open sockets must not be reused after the outage.
                self.connection.connection_pool.disconnect()
                logger.info(
                    "Reconnecting to Redis in %.0f s (attempt %d)", delay, attempt
                )
                time.sleep(delay)
                delay = min(delay * 2, RECONNECT_MAX_SECONDS)
        self.heartbeat()
        return result


def build_worker(settings: Settings) -> FootlyticsWorker:
    """The production worker: same queue, serializer and failure hook as the API."""
    from app.workers.video_preparation import record_workhorse_failure

    connection = worker_connection(settings)
    return FootlyticsWorker(
        [rq_queue(settings, connection)],
        connection=connection,
        serializer=JSONSerializer,
        log_job_description=False,
        work_horse_killed_handler=record_workhorse_failure,
    )


def _wait_for_redis(
    probe: Callable[[], bool],
    sleep: Callable[[float], None],
    clock: Callable[[], float],
) -> None:
    """Block until Redis answers. There is deliberately no give-up limit."""
    if probe():
        return
    started, delay, attempt = clock(), RECONNECT_INITIAL_SECONDS, 0
    logger.warning(
        "Redis temporarily unavailable. Processing is paused; queued jobs stay "
        "queued until it returns."
    )
    while True:
        attempt += 1
        logger.info("Reconnecting to Redis in %.0f s (attempt %d)", delay, attempt)
        sleep(delay)
        if probe():
            logger.info(
                "Worker recovered: Redis connection restored after %.0f s",
                clock() - started,
            )
            return
        delay = min(delay * 2, RECONNECT_MAX_SECONDS)


def _kill_deadline(job: Job | None, clock: Callable[[], float]) -> float | None:
    """When RQ's own monitor would kill the horse: 60 s past the job's time limit."""
    timeout = getattr(job, "timeout", None)
    started = getattr(job, "started_at", None)
    if not isinstance(timeout, int | float) or timeout <= 0 or started is None:
        return None  # Unknown or unlimited: wait as RQ would.
    elapsed = (rq_now() - started).total_seconds()
    return clock() + max(0.0, timeout + HORSE_KILL_GRACE_SECONDS - elapsed)


def _finish_running_job(
    worker: FootlyticsWorker,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """Let a job outlive the loop that lost track of it, then reap its work horse.

    RQ's horse monitor raises on a Redis error while the forked horse keeps running.
    The job records its own outcome in the database and keeps its own RQ time limit,
    so wait for it rather than discard its progress; a new loop must not start a
    second CV job beside it, and the finished horse must not remain a zombie. As
    RQ's monitor would, stop a horse that is still running 60 s past its time limit
    (stuck where the limit cannot interrupt it), and record a horse that was killed
    or exited abnormally, since its job could not record that itself.
    """
    pid, job = worker.horse_pid, worker.monitored_job
    logger.warning(
        "A job was still running when the worker loop stopped; waiting for it to "
        "finish before restarting (work horse pid %s)",
        pid,
    )
    deadline = _kill_deadline(job, clock)
    while (status := worker.poll_horse()) is None:
        if deadline is not None and clock() >= deadline:
            logger.error(
                "Work horse %s is still running past its job's time limit; stopping it",
                pid,
            )
            worker.kill_horse()
            worker.wait_for_horse()
            break
        sleep(HORSE_POLL_SECONDS)
    if status != 0 and job is not None:  # Killed here (None) or ended abnormally.
        worker.handle_work_horse_killed(job, pid, status, None)
    logger.info("Work horse %s finished; restarting the worker loop", pid)


def run_worker(
    settings: Settings,
    *,
    burst: bool = False,
    build: Callable[[Settings], FootlyticsWorker] = build_worker,
    probe: Callable[[], bool] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    max_unexpected_stops: int = MAX_UNEXPECTED_STOPS,
) -> int:
    """Supervise worker loops; return the process exit code."""
    check = probe or (lambda: redis_reachable(settings))
    logger.info(
        "Worker started: queue %s, pid %s%s",
        settings.rq_queue_name,
        os.getpid(),
        " (burst mode)" if burst else "",
    )
    try:
        removed = remove_stale_temporaries(settings.storage_dir)
        if removed:
            logger.info(
                "Removed %d temporary outputs left by stopped processes", removed
            )
    except Exception:  # Housekeeping must never keep the worker from starting.
        logger.exception("Could not check storage for stale temporary outputs")
    unexpected = 0
    try:
        while True:
            _wait_for_redis(check, sleep, clock)
            try:
                worker = build(settings)
            except RedisError as error:
                logger.warning(
                    "Could not register the worker with Redis (%s); retrying",
                    type(error).__name__,
                )
                continue
            started, worked, failed = clock(), False, False
            try:
                worked = worker.work(burst=burst)
            except RedisError as error:
                logger.warning(
                    "Worker loop interrupted by a Redis error (%s)",
                    type(error).__name__,
                )
                failed = True
            except Exception:
                logger.exception("Worker loop failed unexpectedly")
                failed = True
            finally:
                worker.connection.close()
            if worker.horse_pid:
                _finish_running_job(worker, sleep, clock)
            if worker.stop_requested:  # Also when requested during a failed loop.
                logger.info("Worker exiting permanently: stop requested")
                return 0
            if not failed and burst:
                logger.info("Worker exiting permanently: burst mode emptied the queue")
                return 0
            if not check():
                continue  # A Redis outage; the wait above logs and recovers.
            if worked or clock() - started >= STABLE_RUN_SECONDS:
                unexpected = 0
            unexpected += 1
            if unexpected >= max_unexpected_stops:
                logger.error(
                    "Worker exiting permanently: the worker loop stopped %d times in "
                    "a row while Redis was reachable. Check the errors above.",
                    unexpected,
                )
                return 1
            delay = min(2.0**unexpected, 60.0)
            logger.warning(
                "Worker loop stopped unexpectedly while Redis is reachable; "
                "restarting in %.0f s (%d/%d)",
                delay,
                unexpected,
                max_unexpected_stops,
            )
            sleep(delay)
    except KeyboardInterrupt:
        logger.info("Worker exiting permanently: interrupted")
        return 0
    except SystemExit:
        logger.info("Worker exiting permanently: forced shutdown")
        raise
