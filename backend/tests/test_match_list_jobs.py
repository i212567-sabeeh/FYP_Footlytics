"""Processing state on the match list: each match's latest job, for the roles
that may read jobs, from one query whatever the page size."""

from datetime import timedelta

import pytest
import test_jobs
from sqlalchemy import Engine, event
from test_football import role_account

from app.core.jobs import JobStatus, JobType
from app.database.base import utc_now
from app.models.media import ProcessingJob

domain = test_jobs.domain
source_video = test_jobs.source_video


@pytest.fixture
def add_job(session, source_video, admin):
    video = source_video[0]

    def add(status, minutes_ago, job_type=JobType.VIDEO_PREPARATION, progress=0):
        job = ProcessingJob(
            match_id=video.match_id,
            video_id=video.id,
            job_type=job_type,
            status=status,
            progress_percent=progress,
            current_stage="test",
            created_by_user_id=admin.id,
            created_at=utc_now() - timedelta(minutes=minutes_ago),
        )
        session.add(job)
        session.commit()
        return job.id

    return add


def latest(client, headers, **query):
    response = client.get("/api/matches", headers=headers, params=query)
    assert response.status_code == 200, response.text
    return {item["id"]: item["latest_job"] for item in response.json()["items"]}


def test_staff_see_each_matchs_latest_job_with_an_active_one_first(
    client, domain, source_video, add_job, admin_headers
):
    processed, unprocessed = (match["id"] for match in domain["matches"])
    assert latest(client, admin_headers) == {processed: None, unprocessed: None}

    add_job(JobStatus.COMPLETED, minutes_ago=60, progress=100)
    newest = add_job(JobStatus.FAILED, minutes_ago=10, job_type=JobType.BALL_TRACKING)
    assert latest(client, admin_headers) == {
        processed: {
            "id": newest,
            "job_type": "ball_tracking",
            "status": "failed",
            "progress_percent": 0,
        },
        unprocessed: None,
    }
    # A retried older job is active again: it leads, as in the match's job list.
    running = add_job(JobStatus.RUNNING, minutes_ago=120, progress=45)
    assert latest(client, admin_headers)[processed] == {
        "id": running,
        "job_type": "video_preparation",
        "status": "running",
        "progress_percent": 45,
    }
    jobs = client.get(f"/api/matches/{processed}/jobs", headers=admin_headers).json()
    assert [job["id"] for job in jobs["items"]][:2] == [running, newest]


@pytest.mark.parametrize("role", ["club_management", "analyst"])
def test_every_role_that_reads_jobs_sees_the_state(
    client, domain, source_video, add_job, role
):
    job = add_job(JobStatus.QUEUED, minutes_ago=1)
    _, headers = role_account(client, domain, role)
    assert latest(client, headers)[domain["matches"][0]["id"]]["id"] == job


def test_players_see_their_matches_without_processing_state(
    client, domain, source_video, add_job, admin_headers
):
    add_job(JobStatus.COMPLETED, minutes_ago=5, progress=100)
    account, headers = role_account(client, domain, "player")
    linked = client.patch(
        f"/api/players/{domain['players'][0]['id']}",
        json={"user_id": account["id"]},
        headers=admin_headers,
    )
    assert linked.status_code == 200, linked.text
    assert latest(client, headers) == {domain["matches"][0]["id"]: None}


def test_one_query_finds_the_latest_jobs_for_a_whole_page(
    client, domain, source_video, add_job, admin_headers
):
    add_job(JobStatus.COMPLETED, minutes_ago=5, progress=100)
    statements = []

    def record(connection, cursor, statement, *args):
        statements.append(statement)

    # On every engine: the app opens its own at startup.
    event.listen(Engine, "before_cursor_execute", record)
    try:
        counts = []
        for size in (1, 2):
            statements.clear()
            assert len(latest(client, admin_headers, limit=size)) == size
            counts.append(len(statements))
    finally:
        event.remove(Engine, "before_cursor_execute", record)
    assert counts[0] == counts[1] > 0
