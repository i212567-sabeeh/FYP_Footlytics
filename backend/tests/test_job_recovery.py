"""Stuck-job detection and recovery: stale thresholds, cancel/abandon, audit, retry."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import test_football
import test_jobs
from conftest import fixed_worker_status
from redis.exceptions import ConnectionError as RedisConnectionError
from rq.exceptions import NoSuchJobError
from rq.job import JobStatus as RQJobStatus
from sqlalchemy import select, update
from test_football import role_account
from test_jobs import create_job, persisted_job

from app.core.jobs import JobStatus
from app.database.base import utc_now
from app.database.session import create_session_factory
from app.models.media import ProcessingJob, ProcessingJobEvent
from app.models.user import User
from app.services.domain_common import DomainError
from app.services.system_status import WorkerAvailability, get_worker_status
from app.services.upload_service import check_upload
from app.workers import queue as queue_module
from app.workers import video_preparation
from app.workers.queue import QueueUnavailable, RQJobQueue, get_job_queue

domain = test_football.domain
source_video = test_jobs.source_video

NO_WORKER = WorkerAvailability(redis="ok", workers=0, busy=0)
BUSY_WORKER = WorkerAvailability(redis="ok", workers=1, busy=1)
IDLE_WORKER = WorkerAvailability(redis="ok", workers=1, busy=0)
NO_REDIS = WorkerAvailability(redis="unavailable")


class RecoveryQueue:
    def __init__(self):
        self.calls: list[tuple[int, int, str]] = []
        self.discarded: list[str] = []
        self.discard_error: Exception | None = None

    def enqueue_video_preparation(self, job_id, attempt, rq_job_id):
        self.calls.append((job_id, attempt, rq_job_id))

    def discard(self, rq_job_id):
        if self.discard_error is not None:
            raise self.discard_error
        self.discarded.append(rq_job_id)


@pytest.fixture
def queue(client):
    recovery_queue = RecoveryQueue()
    client.app.dependency_overrides[get_job_queue] = lambda: recovery_queue
    yield recovery_queue
    client.app.dependency_overrides.pop(get_job_queue, None)


def workers(client, availability):
    client.app.dependency_overrides[get_worker_status] = fixed_worker_status(
        availability
    )


def age_job(engine, job_id, *, status=None, minutes=0, stage=None, progress=None):
    """Move a job's last state change into the past, optionally changing state."""
    values = {"updated_at": utc_now() - timedelta(minutes=minutes)}
    if status is not None:
        values["status"] = status
    if status == JobStatus.RUNNING:
        values["started_at"] = utc_now() - timedelta(minutes=minutes + 1)
    if stage is not None:
        values["current_stage"] = stage
    if progress is not None:
        values["progress_percent"] = progress
    with create_session_factory(engine)() as session:
        session.execute(
            update(ProcessingJob).where(ProcessingJob.id == job_id).values(**values)
        )
        session.commit()


def read(client, job, headers):
    return client.get(f"/api/jobs/{job['id']}", headers=headers).json()


def cancel(client, job, headers, reason=None):
    body = {"reason": reason} if reason is not None else None
    return client.post(f"/api/jobs/{job['id']}/cancel", headers=headers, json=body)


def test_normal_queued_job_is_healthy_and_cancellable(
    client, source_video, coach_headers, queue
):
    job = create_job(client, source_video, coach_headers)
    health = job["health"]
    assert health == {
        "state": "ok",
        "reason": None,
        "waiting_since": job["updated_at"],
        "stale_after_seconds": 600,
        "can_cancel": True,
        "recovery_action": "cancel",
    }
    assert read(client, job, coach_headers) == job


def test_normal_running_job_is_healthy_and_cannot_be_abandoned(
    client, source_video, coach_headers, queue, engine
):
    job = create_job(client, source_video, coach_headers)
    age_job(engine, job["id"], status=JobStatus.RUNNING, minutes=3, progress=40)
    health = read(client, job, coach_headers)["health"]
    assert health["state"] == "ok" and health["reason"] is None
    assert health["can_cancel"] is False and health["recovery_action"] is None
    assert health["stale_after_seconds"] == 900
    response = cancel(client, job, coach_headers)
    assert response.status_code == 409
    assert "15 minutes without progress" in response.json()["detail"]
    assert persisted_job(engine, job["id"]).status == "running"
    assert queue.discarded == []


@pytest.mark.parametrize(
    ("availability", "state", "reason"),
    [
        (NO_WORKER, "stale", "no_worker"),
        (IDLE_WORKER, "stale", "not_claimed"),
        (BUSY_WORKER, "delayed", "worker_busy"),
        (NO_REDIS, "stale", "queue_unreachable"),
    ],
)
def test_long_queued_job_health_depends_on_worker_evidence(
    client, source_video, coach_headers, queue, engine, availability, state, reason
):
    job = create_job(client, source_video, coach_headers)
    age_job(engine, job["id"], minutes=18)
    workers(client, availability)
    health = read(client, job, coach_headers)["health"]
    assert (health["state"], health["reason"]) == (state, reason)
    assert health["can_cancel"] and health["recovery_action"] == "cancel"
    page = client.get(
        f"/api/matches/{job['match_id']}/jobs", headers=coach_headers
    ).json()
    assert page["items"][0]["health"]["reason"] == reason


def test_worker_status_is_not_probed_for_fresh_or_terminal_jobs(
    client, source_video, coach_headers, queue, engine
):
    job = create_job(client, source_video, coach_headers)
    probe = Mock(side_effect=AssertionError("Redis probed unnecessarily"))
    client.app.dependency_overrides[get_worker_status] = lambda: probe
    assert read(client, job, coach_headers)["health"]["state"] == "ok"
    age_job(engine, job["id"], status=JobStatus.FAILED)
    assert read(client, job, coach_headers)["health"] is None
    probe.assert_not_called()


def test_stale_running_job_is_marked_abandoned_with_audit(
    client, source_video, coach_headers, queue, engine, coach
):
    job = create_job(client, source_video, coach_headers)
    age_job(
        engine,
        job["id"],
        status=JobStatus.RUNNING,
        minutes=16,
        stage="validating_video",
        progress=25,
    )
    health = read(client, job, coach_headers)["health"]
    assert (health["state"], health["reason"]) == ("stale", "no_progress")
    assert health["can_cancel"] and health["recovery_action"] == "abandon"
    response = cancel(client, job, coach_headers, reason="  Worker host rebooted  ")
    assert response.status_code == 200, response.text
    abandoned = response.json()
    assert abandoned["status"] == "cancelled" and abandoned["health"] is None
    assert abandoned["current_stage"] == "abandoned" and abandoned["finished_at"]
    assert "Marked abandoned after 16 minutes" in abandoned["error_message"]
    assert "Partial outputs were not published" in abandoned["error_message"]
    assert queue.discarded == [persisted_job(engine, job["id"]).rq_job_id]
    events = client.get(f"/api/jobs/{job['id']}/events", headers=coach_headers).json()
    assert len(events) == 1
    event = events[0]
    assert (event["action"], event["from_status"], event["to_status"]) == (
        "abandon",
        "running",
        "cancelled",
    )
    assert event["reason"] == "Worker host rebooted"
    assert event["actor_user_id"] == coach.id and event["attempt"] == 0
    assert event["details"]["stage"] == "validating_video"
    assert event["details"]["progress_percent"] == 25
    assert event["details"]["stale_after_seconds"] == 900


def test_cancelled_queued_job_is_skipped_by_a_late_worker(
    client, source_video, coach_headers, queue, engine, monkeypatch
):
    job = create_job(client, source_video, coach_headers)
    response = cancel(client, job, coach_headers)
    assert response.status_code == 200
    cancelled = response.json()
    assert (
        cancelled["status"] == "cancelled" and cancelled["current_stage"] == "cancelled"
    )
    assert cancelled["error_message"].startswith("Cancelled while queued")
    inspector = Mock()
    monkeypatch.setattr(video_preparation, "inspect_video", inspector)
    video_preparation.prepare_video(job["id"], 0)  # The RQ entry arrives anyway.
    inspector.assert_not_called()
    assert persisted_job(engine, job["id"]).status == "cancelled"


def test_abandoned_attempt_cannot_publish_later_progress_or_results(
    client, source_video, coach_headers, queue, engine, settings
):
    job = create_job(client, source_video, coach_headers)
    age_job(engine, job["id"], status=JobStatus.RUNNING, minutes=20)
    assert cancel(client, job, coach_headers).status_code == 200
    # The original worker wakes up and continues: every RUNNING-conditional
    # transition fails, so no metadata or completion is written.
    with create_session_factory(engine)() as session:
        video_preparation._prepare(session, job["id"], 0, settings)
    saved = persisted_job(engine, job["id"])
    assert saved.status == "cancelled" and saved.current_stage == "abandoned"


def test_retry_after_cancellation_records_both_actions(
    client, source_video, coach_headers, queue, engine
):
    job = create_job(client, source_video, coach_headers)
    assert cancel(client, job, coach_headers, reason="Wrong stage").status_code == 200
    retried = client.post(f"/api/jobs/{job['id']}/retry", headers=coach_headers)
    assert retried.status_code == 202 and retried.json()["status"] == "queued"
    assert retried.json()["retry_count"] == 1 and queue.calls[-1][1] == 1
    events = client.get(f"/api/jobs/{job['id']}/events", headers=coach_headers).json()
    assert [event["action"] for event in events] == ["cancel", "retry"]
    assert events[1]["from_status"] == "cancelled" and events[1]["attempt"] == 0
    assert events[1]["details"]["previous_error"].startswith("Cancelled while queued")
    # The new attempt is an ordinary queued job again.
    assert cancel(client, job, coach_headers).status_code == 200


def test_repeated_and_concurrent_recovery_attempts_change_state_once(
    client, source_video, coach_headers, queue, engine
):
    job = create_job(client, source_video, coach_headers)
    age_job(engine, job["id"], status=JobStatus.RUNNING, minutes=30)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: cancel(client, job, coach_headers), [0, 1]))
    assert sorted(r.status_code for r in responses) == [200, 409]
    conflict = next(r for r in responses if r.status_code == 409)
    assert "no longer queued or running" in conflict.json()["detail"]
    assert cancel(client, job, coach_headers).status_code == 409
    with create_session_factory(engine)() as session:
        events = session.scalars(
            select(ProcessingJobEvent).where(ProcessingJobEvent.job_id == job["id"])
        ).all()
    assert len(events) == 1 and len(queue.discarded) == 1


def test_stale_job_stops_blocking_processing_and_video_replacement_once_recovered(
    client, source_video, coach_headers, queue, engine, coach
):
    job = create_job(client, source_video, coach_headers)
    age_job(engine, job["id"], status=JobStatus.RUNNING, minutes=40)
    blocked = client.post(
        f"/api/matches/{job['match_id']}/jobs/video-preparation",
        headers=coach_headers,
    )
    assert blocked.status_code == 409 and "cancel it" in blocked.json()["detail"]
    with create_session_factory(engine)() as session:
        with pytest.raises(DomainError) as error:
            check_upload(session, session.get(User, coach.id), job["match_id"], True)
        assert error.value.status_code == 409 and "cancel it" in error.value.detail
    assert cancel(client, job, coach_headers).status_code == 200
    fresh = client.post(
        f"/api/matches/{job['match_id']}/jobs/video-preparation",
        headers=coach_headers,
    )
    assert fresh.status_code == 202 and fresh.json()["id"] != job["id"]
    assert cancel(client, fresh.json(), coach_headers).status_code == 200
    with create_session_factory(engine)() as session:
        user = session.get(User, coach.id)
        assert check_upload(session, user, job["match_id"], True) is not None


def test_queue_cleanup_failure_does_not_undo_a_cancellation(
    client, source_video, coach_headers, queue, engine
):
    job = create_job(client, source_video, coach_headers)
    queue.discard_error = QueueUnavailable("Redis is unavailable")
    response = cancel(client, job, coach_headers)
    assert response.status_code == 200 and response.json()["status"] == "cancelled"
    assert persisted_job(engine, job["id"]).status == "cancelled"


@pytest.mark.parametrize("role", ["analyst", "club_management", "player"])
def test_cancel_and_events_permissions(
    client, domain, source_video, admin_headers, queue, role
):
    job = create_job(client, source_video, admin_headers)
    _, headers = role_account(client, domain, role)
    expected_write = 200 if role == "analyst" else 403
    assert cancel(client, job, headers).status_code == expected_write
    expected_read = 403 if role == "player" else 200
    assert (
        client.get(f"/api/jobs/{job['id']}/events", headers=headers).status_code
        == expected_read
    )
    assert client.post(f"/api/jobs/{job['id']}/cancel").status_code == 401


def test_cancel_reason_is_bounded(client, source_video, coach_headers, queue):
    job = create_job(client, source_video, coach_headers)
    assert cancel(client, job, coach_headers, reason="x" * 501).status_code == 422


def test_readiness_reports_components_without_failing_liveness(client):
    workers(client, IDLE_WORKER)
    ready = client.get("/api/health/ready")
    assert ready.status_code == 200
    assert ready.json() == {
        "status": "ready",
        "api": "ok",
        "database": "ok",
        "redis": "ok",
        "worker": {
            "status": "available",
            "count": 1,
            "busy": 0,
            "last_heartbeat_seconds_ago": None,
        },
    }
    workers(client, NO_WORKER)
    degraded = client.get("/api/health/ready").json()
    assert degraded["status"] == "degraded"
    assert degraded["worker"]["status"] == "unavailable"
    workers(client, NO_REDIS)
    down = client.get("/api/health/ready")
    assert down.status_code == 200 and down.json()["redis"] == "unavailable"
    assert down.json()["worker"]["status"] == "unknown"
    assert "redis://" not in down.text and "6379" not in down.text
    assert client.get("/api/health").json()["status"] == "ok"


def test_rq_discard_cancels_queued_and_stops_started_jobs(settings, monkeypatch):
    rq_queue = RQJobQueue(settings)
    queued = SimpleNamespace(get_status=lambda: RQJobStatus.QUEUED, cancel=Mock())
    started = SimpleNamespace(get_status=lambda: RQJobStatus.STARTED, cancel=Mock())
    jobs = {"queued": queued, "started": started}

    def fetch(job_id, connection, serializer):
        if job_id == "missing":
            raise NoSuchJobError(job_id)
        if job_id == "down":
            raise RedisConnectionError("refused")
        return jobs[job_id]

    stop = Mock()
    monkeypatch.setattr(queue_module.Job, "fetch", staticmethod(fetch))
    monkeypatch.setattr(queue_module, "send_stop_job_command", stop)
    rq_queue.discard("queued")
    queued.cancel.assert_called_once()
    rq_queue.discard("started")
    started.cancel.assert_not_called()
    assert stop.call_args.args[1] == "started"
    rq_queue.discard("missing")
    with pytest.raises(QueueUnavailable):
        rq_queue.discard("down")
