"""Worker lifetime: idle Redis timeouts and outages must pause, never end, processing.

No Redis is needed: workers are built with prepare_for_work=False (no connection)
and Redis behaviour is simulated at the RQ boundary.
"""

import logging
import os
import subprocess
import sys
import time
from datetime import timedelta
from types import SimpleNamespace

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError
from rq.exceptions import DequeueTimeout
from rq.serializers import JSONSerializer
from rq.utils import now as rq_now
from rq.worker import Worker

from app.workers import runner
from app.workers.queue import redis_connection, rq_queue
from app.workers.runner import FootlyticsWorker, run_worker, worker_connection


def offline_worker(settings) -> FootlyticsWorker:
    connection = worker_connection(settings)
    return FootlyticsWorker(
        [rq_queue(settings, connection)],
        connection=connection,
        serializer=JSONSerializer,
        prepare_for_work=False,
    )


def messages(caplog) -> list[str]:
    return [
        record.getMessage()
        for record in caplog.records
        if record.name == "app.workers.runner"
    ]


def test_worker_pool_timeout_outlasts_the_idle_blpop_before_any_connection(settings):
    worker = offline_worker(settings)
    pool = worker.connection.connection_pool
    # RQ configures the pool before any socket exists, so every connection,
    # including the first, outlives the blocking idle dequeue.
    assert pool.connection_kwargs["socket_timeout"] == worker.connection_timeout
    assert worker.connection_timeout > worker.dequeue_timeout
    assert pool._created_connections == 0
    assert pool.connection_kwargs["health_check_interval"] == 30
    # The API client keeps its deliberately short timeout for fast 503s.
    api = redis_connection(settings).connection_pool.connection_kwargs
    assert api["socket_timeout"] == settings.redis_connect_timeout_seconds


@pytest.fixture
def idle_worker(settings, monkeypatch):
    worker = offline_worker(settings)
    monkeypatch.setattr(
        FootlyticsWorker, "should_run_maintenance_tasks", property(lambda _: False)
    )
    for name in ("set_state", "procline", "reorder_queues"):
        monkeypatch.setattr(worker, name, lambda *args, **kwargs: None)
    monkeypatch.setattr(worker, "get_redis_server_version", lambda: (7, 4, 0))
    monkeypatch.setattr(worker.connection.connection_pool, "disconnect", lambda: None)
    sleeps: list[float] = []
    monkeypatch.setattr(runner.time, "sleep", sleeps.append)
    worker.sleeps = sleeps
    return worker


def dequeue_script(monkeypatch, worker, outcomes):
    """Each dequeue_any call pops one outcome: an exception to raise or a result."""
    calls = []

    def dequeue_any(queues, timeout, **kwargs):
        calls.append(timeout)
        outcome = outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    monkeypatch.setattr(worker.queue_class, "dequeue_any", staticmethod(dequeue_any))
    return calls


def test_idle_redis_timeout_reconnects_instead_of_quitting(
    idle_worker, monkeypatch, caplog
):
    job = SimpleNamespace(id="job-1")
    queue = SimpleNamespace(name="video-processing")
    calls = dequeue_script(
        monkeypatch,
        idle_worker,
        [
            DequeueTimeout(405, []),  # A normal empty wait is not an outage.
            RedisTimeoutError("Timeout reading from socket"),
            (job, queue),
        ],
    )
    beats = []
    monkeypatch.setattr(idle_worker, "heartbeat", lambda *a, **k: beats.append(1))
    with caplog.at_level(logging.INFO, logger="app.workers.runner"):
        result = idle_worker.dequeue_job_and_maintain_ttl(405)
    assert result == (job, queue) and calls == [405, 405, 405]
    assert idle_worker.sleeps == [1.0]
    log = messages(caplog)
    assert log[0].startswith("Redis temporarily unavailable while waiting for jobs")
    assert "(TimeoutError)" in log[0]
    assert log[1] == "Reconnecting to Redis in 1 s (attempt 1)"
    # The next successful heartbeat proves Redis answers again.
    assert log[2].startswith("Worker recovered: Redis connection restored after")
    assert len(beats) == 4  # Each loop heartbeats, plus the final one.


def test_idle_connection_outage_waits_with_capped_backoff_then_resumes(
    idle_worker, monkeypatch, caplog
):
    job, queue = SimpleNamespace(id="job-2"), SimpleNamespace(name="q")
    dequeue_script(monkeypatch, idle_worker, [(job, queue)])
    failures = [RedisConnectionError("refused")] * 7

    def heartbeat(*args, **kwargs):
        if failures:
            raise failures.pop()

    monkeypatch.setattr(idle_worker, "heartbeat", heartbeat)
    with caplog.at_level(logging.INFO, logger="app.workers.runner"):
        assert idle_worker.dequeue_job_and_maintain_ttl(405) == (job, queue)
    assert idle_worker.sleeps == [1.0, 2.0, 4.0, 8.0, 16.0, 30.0, 30.0]
    log = messages(caplog)
    assert sum(m.startswith("Redis temporarily unavailable") for m in log) == 1
    assert log[-1].startswith("Worker recovered")


def test_max_idle_time_still_ends_an_idle_wait(idle_worker, monkeypatch):
    clock = iter([0.0, 10.0, 20.0, 30.0])
    monkeypatch.setattr(runner.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(idle_worker, "heartbeat", lambda *a, **k: None)
    dequeue_script(monkeypatch, idle_worker, [DequeueTimeout(5, [])] * 3)
    assert idle_worker.dequeue_job_and_maintain_ttl(405, max_idle_time=25) is None


class FakeWorker:
    horse_pid = 0  # RQ resets this once it has reaped a finished work horse.
    monitored_job = None  # As FootlyticsWorker: no job monitored.

    def __init__(self, behaviour):
        self.behaviour = behaviour
        self.stop_requested = False
        self.connection = SimpleNamespace(close=lambda: None)

    def work(self, burst=False):
        return self.behaviour(self)


def supervise(settings, workers, probes, **kwargs):
    built, slept = [], []
    probe_results = list(probes)

    def build(_settings):
        worker = FakeWorker(workers.pop(0))
        built.append(worker)
        return worker

    result = run_worker(
        settings,
        build=build,
        probe=lambda: probe_results.pop(0) if probe_results else True,
        sleep=kwargs.pop("sleep", slept.append),
        clock=kwargs.pop("clock", lambda: 0.0),
        **kwargs,
    )
    return result, built, slept


def stop(worker):
    worker.stop_requested = True
    return False


def test_redis_down_at_startup_waits_then_runs_and_stops_cleanly(settings, caplog):
    with caplog.at_level(logging.INFO, logger="app.workers.runner"):
        code, built, slept = supervise(settings, [stop], [False, False, True])
    assert code == 0 and len(built) == 1 and slept == [1.0, 2.0]
    log = messages(caplog)
    assert log[0].startswith("Worker started: queue video-processing")
    assert log[1].startswith("Redis temporarily unavailable")
    assert log[2:4] == [
        "Reconnecting to Redis in 1 s (attempt 1)",
        "Reconnecting to Redis in 2 s (attempt 2)",
    ]
    assert log[4].startswith("Worker recovered: Redis connection restored")
    assert log[-1] == "Worker exiting permanently: stop requested"


def test_redis_error_during_work_rebuilds_the_worker(settings, caplog):
    def outage(worker):
        raise RedisConnectionError("Connection reset by peer")

    with caplog.at_level(logging.INFO, logger="app.workers.runner"):
        # Reachable at start; down after the error; back on the first retry.
        code, built, _ = supervise(settings, [outage, stop], [True, False, False, True])
    assert code == 0 and len(built) == 2
    log = messages(caplog)
    assert any(m.startswith("Worker loop interrupted by a Redis error") for m in log)
    assert any(m.startswith("Worker recovered") for m in log)


def test_a_job_still_running_after_a_redis_error_finishes_before_a_new_loop(
    settings, caplog
):
    events = []

    def outage_during_job(worker):
        # RQ's horse monitor raised while the forked work horse ran a CV job.
        worker.horse_pid = 4321
        worker.poll_horse = lambda: events.append(("reaped", worker.horse_pid)) or 0
        raise RedisConnectionError("Connection reset by peer")

    def next_loop(worker):
        events.append("next loop")
        return stop(worker)

    with caplog.at_level(logging.INFO, logger="app.workers.runner"):
        code, built, _ = supervise(
            settings, [outage_during_job, next_loop], [True, False, True]
        )
    assert code == 0 and len(built) == 2
    assert events == [("reaped", 4321), "next loop"]
    assert any("waiting for it to finish" in m for m in messages(caplog))


def test_a_stop_request_while_waiting_for_the_job_ends_the_worker(settings, caplog):
    def outage_during_job(worker):
        worker.horse_pid = 4321

        def poll_horse():  # SIGTERM arrives while the job finishes.
            worker.stop_requested = True
            return 0

        worker.poll_horse = poll_horse
        raise RedisConnectionError("Connection reset by peer")

    with caplog.at_level(logging.INFO, logger="app.workers.runner"):
        code, built, _ = supervise(settings, [outage_during_job], [True, True])
    assert code == 0 and len(built) == 1
    assert messages(caplog)[-1] == "Worker exiting permanently: stop requested"


def lost_job(events, job, statuses):
    """A worker loop that lost Redis while the work horse kept running."""

    def outage_during_job(worker):
        worker.horse_pid = 4321
        worker.monitored_job = job
        worker.poll_horse = lambda: statuses.pop(0) if statuses else None
        worker.kill_horse = lambda: events.append("killed")
        worker.wait_for_horse = lambda: events.append("reaped")
        worker.handle_work_horse_killed = lambda job, pid, status, rusage: (
            events.append(("recorded", job.id, pid, status))
        )
        raise RedisConnectionError("Connection reset by peer")

    return outage_during_job


def test_a_hung_job_is_stopped_at_its_time_limit_and_recorded(settings, caplog):
    events, now, slept = [], [0.0], []

    def sleep(seconds):
        slept.append(seconds)
        now[0] += seconds

    # RQ would kill this horse 10 + 60 s after it started: 3 s from now.
    job = SimpleNamespace(
        id="j1", timeout=10, started_at=rq_now() - timedelta(seconds=67)
    )
    with caplog.at_level(logging.INFO, logger="app.workers.runner"):
        code, built, _ = supervise(
            settings,
            [lost_job(events, job, []), stop],
            [True, True, True],
            sleep=sleep,
            clock=lambda: now[0],
        )
    assert code == 0 and len(built) == 2
    assert events == ["killed", "reaped", ("recorded", "j1", 4321, None)]
    assert 2 <= slept.count(runner.HORSE_POLL_SECONDS) <= 4
    assert any("time limit" in m for m in messages(caplog))


@pytest.mark.parametrize("status, recorded", [(0, False), (9, True), (256, True)])
def test_a_job_that_ends_while_unmonitored_is_recorded_only_if_it_failed(
    settings, status, recorded
):
    events = []
    job = SimpleNamespace(id="j1", timeout=3600, started_at=rq_now())
    code, built, slept = supervise(
        settings,
        [lost_job(events, job, [None, None, status]), stop],
        [True, True, True],
    )
    assert code == 0 and slept.count(runner.HORSE_POLL_SECONDS) == 2
    assert events == ([("recorded", "j1", 4321, status)] if recorded else [])


def test_the_monitored_job_is_kept_only_when_monitoring_stops_early(monkeypatch):
    worker = FootlyticsWorker.__new__(FootlyticsWorker)  # No Redis needed.
    job = SimpleNamespace(id="j1")
    seen = []
    monkeypatch.setattr(
        Worker,
        "monitor_work_horse",
        lambda self, job, queue: seen.append(self.monitored_job),
    )
    worker.monitor_work_horse(job, None)
    assert seen == [job] and worker.monitored_job is None

    def lost(self, job, queue):
        raise RedisConnectionError("Connection reset by peer")

    monkeypatch.setattr(Worker, "monitor_work_horse", lost)
    with pytest.raises(RedisConnectionError):
        worker.monitor_work_horse(job, None)
    assert worker.monitored_job is job


def test_polling_the_work_horse_never_blocks_and_reaps_its_exit_status():
    child = subprocess.Popen(
        [sys.executable, "-c", "import sys, time; time.sleep(0.5); sys.exit(3)"]
    )
    worker = SimpleNamespace(horse_pid=child.pid)
    assert FootlyticsWorker.poll_horse(worker) is None  # Still running.
    deadline = time.monotonic() + 10
    while (status := FootlyticsWorker.poll_horse(worker)) is None:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    child.returncode = 3  # Reaped here; stop Popen from waiting for it again.
    assert os.WIFEXITED(status) and os.WEXITSTATUS(status) == 3
    assert FootlyticsWorker.poll_horse(worker) == 0  # Already reaped elsewhere.


def test_burst_mode_exits_after_one_clean_loop(settings, caplog):
    with caplog.at_level(logging.INFO, logger="app.workers.runner"):
        code, built, _ = supervise(settings, [lambda w: True], [], burst=True)
    assert code == 0 and len(built) == 1
    assert messages(caplog)[-1] == (
        "Worker exiting permanently: burst mode emptied the queue"
    )


def test_repeated_stops_with_redis_reachable_end_permanently(settings, caplog):
    ended = lambda worker: False  # noqa: E731 - RQ's loop broke without a stop request
    with caplog.at_level(logging.INFO, logger="app.workers.runner"):
        code, built, slept = supervise(
            settings, [ended] * 3, [], max_unexpected_stops=3
        )
    assert code == 1 and len(built) == 3 and slept == [2.0, 4.0]
    assert messages(caplog)[-1].startswith(
        "Worker exiting permanently: the worker loop stopped 3 times in a row"
    )


def test_a_loop_that_processed_jobs_resets_the_failure_count(settings):
    worked = lambda worker: True  # noqa: E731 - processed jobs, then RQ's loop ended
    code, built, _ = supervise(
        settings, [worked, worked, worked, stop], [], max_unexpected_stops=2
    )
    assert code == 0 and len(built) == 4


def test_unhandled_loop_error_is_logged_and_restarted(settings, caplog):
    def crash(worker):
        raise RuntimeError("boom")

    with caplog.at_level(logging.INFO, logger="app.workers.runner"):
        code, built, _ = supervise(settings, [crash, stop], [])
    assert code == 0 and len(built) == 2
    assert any(m == "Worker loop failed unexpectedly" for m in messages(caplog))


def test_signal_stop_request_is_recorded(settings, monkeypatch):
    worker = offline_worker(settings)
    monkeypatch.setattr(runner.Worker, "request_stop", lambda self, signum, frame: None)
    worker.request_stop(15, None)
    assert worker.stop_requested


def test_a_stop_request_is_kept_when_redis_cannot_record_it(settings, monkeypatch):
    worker = offline_worker(settings)

    def unrecorded(self, signum, frame):
        raise RedisConnectionError("Connection refused")

    monkeypatch.setattr(runner.Worker, "request_stop", unrecorded)
    worker.request_stop(15, None)  # A signal handler must not raise into a wait.
    assert worker.stop_requested


def test_worker_start_removes_only_temporaries_untouched_for_a_day(settings, caplog):
    storage, old = settings.storage_dir, time.time() - 2 * 24 * 60 * 60

    def make(relative, *, age=old, directory=False):
        path = storage / relative
        if directory:
            path.mkdir(parents=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"x")
        os.utime(path, (age, age))
        return path

    stale_file = make("tracks/matches/1/detections.csv.partial")
    stale_upload = make("raw/matches/1/.temporary/tmpabc.mp4")
    published = make("tracks/matches/1/published.csv")
    fresh_file = make("tracks/matches/1/running.csv.partial", age=time.time())
    stale_dir = make("analytics/matches/1/job-2.partial", directory=True)
    make("analytics/matches/1/job-2.partial/players.csv")
    os.utime(stale_dir, (old, old))
    active_dir = make("analytics/matches/1/job-3.partial", directory=True)
    make("analytics/matches/1/job-3.partial/rows.csv", age=time.time())
    os.utime(active_dir, (old, old))  # A file inside is still being written.
    with caplog.at_level(logging.INFO, logger="app.workers.runner"):
        code, _, _ = supervise(settings, [stop], [])
    assert code == 0
    assert not any(p.exists() for p in (stale_file, stale_upload, stale_dir))
    assert all(p.exists() for p in (published, fresh_file, active_dir))
    assert "Removed 3 temporary outputs left by stopped processes" in messages(caplog)
