"""Phase 17 job: the real ball worker and the trajectory/assignment chain feed it.

Players (pitch metres) come from the shared tactical fixture: tracks 1-3 are
team_a, 4-6 team_b and 9 has no team; frames 0, 1 and 3 hold player samples.
The fixture ball detector puts the ball at track 1's feet in frames 0 and 1,
between players in frame 2, and at track 2's feet in frame 3.
"""

from unittest.mock import Mock

import cv2
import numpy as np
import pytest
import test_team_analytics_jobs as previous
from sqlalchemy import select

from app.cv import homography
from app.cv.ball_detector import BaseBallDetector
from app.cv.ball_tracker import BallCandidate
from app.cv.homography import transform_point
from app.cv.video import VideoFrames
from app.models.calibration import PitchCalibration
from app.models.media import ProcessingJob
from app.workers import ball_tracking
from app.workers import match_events as worker
from app.workers.queue import get_job_queue

domain = previous.domain
source_video = previous.source_video
calibrated = previous.calibrated
detections = previous.detections
tracks = previous.tracks
coordinates = previous.coordinates
upstream_queue = previous.upstream_queue
trajectory_queue = previous.trajectory_queue
analytics_queue = previous.analytics_queue
tactical_queue = previous.queue
tactical_inputs = previous.tactical_inputs
BALL_ON_PITCH = [(2, 2), (3, 2), (4.5, 2), (6, 2)]
# Upstream fixtures forbid decoding video and re-mapping player positions by
# replacing these. Ball tracking decodes and maps its own, so it needs them.
GUARDED = (
    (homography, "transform_points", homography.transform_points),
    (cv2, "VideoCapture", cv2.VideoCapture),
    (VideoFrames, "__enter__", VideoFrames.__enter__),
)


class RecordingQueue(previous.RecordingQueue):
    def enqueue_ball_tracking(self, job_id, attempt, rq_job_id, video_seconds=None):
        self.enqueue_player_analytics(job_id, attempt, rq_job_id, video_seconds)

    def enqueue_match_events(self, job_id, attempt, rq_job_id, video_seconds=None):
        self.enqueue_player_analytics(job_id, attempt, rq_job_id, video_seconds)


@pytest.fixture
def queue(client, settings, monkeypatch, tactical_queue):
    instance = RecordingQueue()
    client.app.dependency_overrides[get_job_queue] = lambda: instance
    monkeypatch.setattr(worker, "get_settings", lambda: settings)
    monkeypatch.setattr(ball_tracking, "get_settings", lambda: settings)
    settings.ball_frame_stride = 1
    # Track 2's single sampled frame of control, and a 3 m pass between them.
    settings.event_min_control_frames = 1
    settings.event_min_pass_distance_metres = 2.0
    return instance


class PitchBallDetector(BaseBallDetector):
    model_name = "synthetic-ball.pt"
    device = "cpu"

    def __init__(self, pixels):
        self.pixels = list(pixels)

    def detect(self, frame):
        x, y = self.pixels.pop(0)
        return [BallCandidate(x, y, 0.9, 0.0)]  # Size 0: the centre is the ground.


@pytest.fixture
def ball(client, tactical_inputs, session, queue, coach_headers, monkeypatch):
    """A completed ball track from the real worker, at the planned positions."""
    match_id = tactical_inputs.match_id
    for owner, name, original in GUARDED:  # Every upstream fixture has run.
        monkeypatch.setattr(owner, name, original)
    calibration = session.scalar(
        select(PitchCalibration).where(PitchCalibration.match_id == match_id)
    )
    inverse = np.linalg.inv(np.asarray(calibration.homography_matrix))
    pixels = [transform_point(point, inverse) for point in BALL_ON_PITCH]
    session.rollback()
    monkeypatch.setattr(
        ball_tracking, "YoloBallDetector", Mock(return_value=PitchBallDetector(pixels))
    )
    job = enqueue(client, match_id, coach_headers, "ball-tracking")
    ball_tracking.track_match_ball(job["id"], 0)
    assert job_read(client, job, coach_headers)["status"] == "completed"
    return match_id


def enqueue(client, match_id, headers, kind="match-events"):
    response = client.post(f"/api/matches/{match_id}/jobs/{kind}", headers=headers)
    assert response.status_code == 202, response.text
    return response.json()


def job_read(client, job, headers):
    return client.get(f"/api/jobs/{job['id']}", headers=headers).json()


def get(client, match_id, headers, suffix=""):
    return client.get(f"/api/matches/{match_id}/events{suffix}", headers=headers)


def test_events_need_a_current_ball_track(
    client, tactical_inputs, queue, coach_headers
):
    match_id = tactical_inputs.match_id
    response = client.post(
        f"/api/matches/{match_id}/jobs/match-events", headers=coach_headers
    )
    assert response.status_code == 409
    assert response.json()["detail"] == "No ball tracking results are available yet."
    assert get(client, match_id, coach_headers).status_code == 409


def test_job_infers_a_pass_and_serves_possession_events_and_spells(
    client, ball, queue, coach_headers
):
    job = enqueue(client, ball, coach_headers)
    assert job["job_type"] == "match_events" and job["event_summary"] is None
    worker.infer_match_events(job["id"], 0)

    saved = job_read(client, job, coach_headers)
    assert saved["status"] == "completed", saved
    summary = get(client, ball, coach_headers).json()["summary"]
    assert {
        key: summary[key]
        for key in (
            "analysed_frames",
            "controlled_frames",
            "unsynced_frames",
            "spells",
            "passes",
            "turnovers",
            "shots",
            "validation",
        )
    } == {
        "analysed_frames": 4,
        "controlled_frames": 3,
        "unsynced_frames": 1,  # No player sample at frame 2.
        "spells": 2,
        "passes": 1,
        "turnovers": 0,
        "shots": 0,
        "validation": "experimental_unvalidated",
    }
    assert summary["possession_coverage"] == pytest.approx(1)
    teams = get(client, ball, coach_headers).json()["teams"]
    assert [(t["team"], t["passes"], t["possession_share"]) for t in teams] == [
        ("team_a", 1, pytest.approx(1)),
        ("team_b", 0, pytest.approx(0)),
    ]
    items = get(client, ball, coach_headers, "/items").json()
    assert items["total"] == 1
    (event,) = items["items"]
    assert (event["event_type"], event["from_track_id"], event["to_track_id"]) == (
        "pass",
        1,
        2,
    )
    assert event["distance_metres"] == pytest.approx(3, abs=1e-6)
    assert event["ball_observed_share"] == 1
    shots = get(client, ball, coach_headers, "/items?event_type=shot").json()
    assert (shots["total"], shots["items"]) == (0, [])
    spells = get(client, ball, coach_headers, "/spells").json()
    assert [(s["track_id"], s["control_frames"]) for s in spells["items"]] == [
        (1, 2),
        (2, 1),
    ]


def test_assignment_changes_stale_results_and_queued_jobs_then_retry_uses_them(
    client, ball, queue, coach_headers, session
):
    done = enqueue(client, ball, coach_headers)
    worker.infer_match_events(done["id"], 0)
    queued = enqueue(client, ball, coach_headers)
    assert previous.change_team(client, ball, coach_headers, "team_b", 2).is_success
    response = get(client, ball, coach_headers)
    assert response.status_code == 409 and "stale" in response.json()["detail"]

    with pytest.raises(Exception, match="changed. Retry"):
        worker.infer_match_events(queued["id"], 0)
    assert job_read(client, queued, coach_headers)["status"] == "failed"
    retried = client.post(f"/api/jobs/{queued['id']}/retry", headers=coach_headers)
    assert retried.status_code == 202, retried.text
    job = session.get(ProcessingJob, queued["id"])
    assert job.attempt == 1 and job.event_summary is None
    session.rollback()  # End this read: SQLite lets the worker write only then.
    worker.infer_match_events(queued["id"], 1)

    # Track 2 now plays for team_b: the same ball movement is a turnover.
    read = get(client, ball, coach_headers).json()
    assert (read["job_id"], read["summary"]["passes"]) == (queued["id"], 0)
    assert read["summary"]["turnovers"] == 1
    assert [(t["turnovers_lost"], t["turnovers_won"]) for t in read["teams"]] == [
        (1, 0),
        (0, 1),
    ]


def test_role_and_club_access(client, ball, queue, coach_headers, domain, settings):
    job = enqueue(client, ball, coach_headers)
    worker.infer_match_events(job["id"], 0)
    other = domain["matches"][1]["id"]
    for headers, status in ((coach_headers, 404), ({}, 401)):
        for suffix in ("", "/items", "/spells"):
            assert get(client, other, headers, suffix).status_code == status
    for suffix in ("/items?event_type=goal", "/items?limit=101", "/spells?offset=-1"):
        assert get(client, ball, coach_headers, suffix).status_code == 422
