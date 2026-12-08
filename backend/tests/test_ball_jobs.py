"""Phase 16 ball tracking: job lifecycle, API, provenance guards and migration 0017.

The YOLO ball detector is replaced by a fixture; the real four-frame clip,
calibration, tracker, pitch mapping, artifacts and worker all run.
"""

import csv
from unittest.mock import Mock

import pytest
import test_detection_jobs as detection
import test_jobs
from conftest import TEST_PASSWORD, migration_config
from sqlalchemy import inspect, select, text, update

from alembic import command
from app.auth.tokens import create_access_token
from app.cv.ball_detector import BaseBallDetector
from app.cv.ball_tracker import BallCandidate
from app.cv.homography import transform_point
from app.database.base import utc_now
from app.models.calibration import PitchCalibration
from app.models.media import ProcessingJob, ProcessingJobEvent
from app.models.team_assignment import TrackTeamAssignment
from app.models.team_colors import TeamColorSet
from app.services.detection_inputs import snapshot
from app.workers import ball_tracking as worker
from app.workers.queue import QueueUnavailable, RQJobQueue, get_job_queue

domain = detection.domain
source_video = detection.source_video
calibrated = detection.calibrated
BALL_SIZE = 2.0
NEW_COLUMNS = {"ball_summary", "ball_snapshot", "event_summary"}


class RecordingQueue(test_jobs.RecordingQueue):
    def enqueue_ball_tracking(self, job_id, attempt, rq_job_id, video_seconds=None):
        if self.unavailable:
            raise QueueUnavailable("Synthetic Redis failure")
        self.calls.append((job_id, attempt, rq_job_id))


@pytest.fixture
def queue(client):
    instance = RecordingQueue()
    client.app.dependency_overrides[get_job_queue] = lambda: instance
    yield instance
    client.app.dependency_overrides.pop(get_job_queue, None)


class FixtureBallDetector(BaseBallDetector):
    """One candidate (or none) per sampled frame, in decode order."""

    model_name = "synthetic-ball.pt"
    device = "cpu"

    def __init__(self, points):
        self.points = list(points)

    def detect(self, frame):
        assert frame.shape == (48, 64, 3)
        point = self.points.pop(0)
        return [] if point is None else [BallCandidate(*point, 0.9, BALL_SIZE)]


class CandidateListDetector(BaseBallDetector):
    """Every candidate of one sampled frame at once, in decode order."""

    model_name = "synthetic-ball.pt"
    device = "cpu"

    def __init__(self, frames):
        self.frames = list(frames)

    def detect(self, frame):
        assert frame.shape == (48, 64, 3)
        return self.frames.pop(0)


# Steady, confident and about 7 m beyond the near touchline: without the pitch
# filter it outscores the moving match ball below and holds the whole track.
SPARE_BALL = BallCandidate(32, 46, 0.95, BALL_SIZE)
MATCH_BALL = [BallCandidate(x, 10, 0.8, BALL_SIZE) for x in (20, 22, 24, 26)]
# Summary fields that jobs saved before each candidate filter do not have.
PITCH_KEYS = ("off_pitch_candidates", "pitch_margin_metres")
STATIONARY_KEYS = (
    "stationary_seconds",
    "stationary_radius_px",
    "stationary_gap_seconds",
    "stationary_candidates",
    "stationary_spots",
)


def use_detector(monkeypatch, settings, points=None, detector=None):
    settings.ball_frame_stride = 1
    factory = Mock(return_value=detector or FixtureBallDetector(points))
    monkeypatch.setattr(worker, "YoloBallDetector", factory)
    monkeypatch.setattr(worker, "get_settings", lambda: settings)
    return factory


def enqueue(client, match_id, headers):
    response = client.post(
        f"/api/matches/{match_id}/jobs/ball-tracking", headers=headers
    )
    assert response.status_code == 202, response.text
    return response.json()


def get(client, match_id, headers, suffix=""):
    return client.get(f"/api/matches/{match_id}/ball{suffix}", headers=headers)


def test_job_tracks_maps_publishes_and_serves_the_ball(
    client, source_video, calibrated, coach_headers, queue, settings, monkeypatch
):
    factory = use_detector(monkeypatch, settings, [(20, 10), (22, 10), None, (26, 10)])
    match_id = source_video[0].match_id
    job = enqueue(client, match_id, coach_headers)
    assert job["job_type"] == "ball_tracking" and job["ball_summary"] is None
    assert queue.calls == [(job["id"], 0, queue.calls[0][2])]
    factory.assert_not_called()  # The API only enqueues.
    assert get(client, match_id, coach_headers).status_code == 409

    worker.track_match_ball(job["id"], 0)

    saved = client.get(f"/api/jobs/{job['id']}", headers=coach_headers).json()
    assert saved["status"] == "completed", saved
    summary = saved["ball_summary"]
    assert {
        key: summary[key]
        for key in (
            "processed_frames",
            "decoded_frames",
            "detected_frames",
            "interpolated_frames",
            "missing_frames",
            "segments",
            "mapped_frames",
            "inside_frames",
            "frame_stride",
            "model",
            "validation",
        )
    } == {
        "processed_frames": 4,
        "decoded_frames": 4,
        "detected_frames": 3,
        "interpolated_frames": 1,
        "missing_frames": 0,
        "segments": 1,
        "mapped_frames": 4,
        "inside_frames": 4,
        "frame_stride": 1,
        "model": "synthetic-ball.pt",
        "validation": "experimental",
    }
    assert summary["coverage"] == 1
    assert "artifact_versions" not in summary  # Internal provenance only.

    read = get(client, match_id, coach_headers).json()
    assert (read["job_id"], read["video_id"]) == (job["id"], source_video[0].id)
    first = get(client, match_id, coach_headers, "/positions?limit=2").json()
    assert first["total"] == 4 and len(first["items"]) == 2
    expected = transform_point((20, 10 + BALL_SIZE / 2), calibrated.homography_matrix)
    row = first["items"][0]
    assert (row["state"], row["confidence"], row["pitch_status"]) == (
        "detected",
        0.9,
        "inside",
    )
    assert (row["pitch_x"], row["pitch_y"]) == pytest.approx(expected)
    filled = get(client, match_id, coach_headers, "/positions?offset=2").json()
    assert filled["items"][0]["state"] == "interpolated"
    assert filled["items"][0]["confidence"] is None
    assert filled["items"][0]["pixel_x"] == pytest.approx(24)


def test_low_coverage_completes_with_a_warning(
    client, source_video, calibrated, coach_headers, queue, settings, monkeypatch
):
    use_detector(monkeypatch, settings, [None, (20, 10), None, None])
    job = enqueue(client, source_video[0].match_id, coach_headers)
    worker.track_match_ball(job["id"], 0)
    saved = client.get(f"/api/jobs/{job['id']}", headers=coach_headers).json()
    # One detection is below BALL_MIN_SEGMENT_DETECTIONS: nothing is kept.
    assert saved["status"] == "completed_with_warnings"
    assert "located in 0% of sampled frames" in saved["warning_message"]
    assert saved["ball_summary"]["missing_frames"] == 4
    assert saved["ball_summary"]["candidate_frames"] == 1


def test_a_ball_beside_the_pitch_cannot_capture_the_track(
    client, source_video, calibrated, coach_headers, queue, settings, monkeypatch
):
    frames = [[SPARE_BALL, ball] for ball in MATCH_BALL]
    use_detector(monkeypatch, settings, detector=CandidateListDetector(frames))
    # Off-pitch candidates go before the per-frame limit, or the more confident
    # spare ball would take the only place.
    settings.ball_max_candidates = 1
    match_id = source_video[0].match_id
    job = enqueue(client, match_id, coach_headers)
    worker.track_match_ball(job["id"], 0)

    saved = client.get(f"/api/jobs/{job['id']}", headers=coach_headers).json()
    assert saved["status"] == "completed", saved
    summary = saved["ball_summary"]
    assert {
        key: summary[key]
        for key in (
            "candidate_frames",
            "total_candidates",
            "off_pitch_candidates",
            "pitch_margin_metres",
            "detected_frames",
            "inside_frames",
        )
    } == {
        "candidate_frames": 4,  # Candidates the tracker could choose from.
        "total_candidates": 4,
        "off_pitch_candidates": 4,
        "pitch_margin_metres": 2.0,
        "detected_frames": 4,
        "inside_frames": 4,
    }
    rows = get(client, match_id, coach_headers, "/positions").json()["items"]
    assert [row["pixel_x"] for row in rows] == [20, 22, 24, 26]


def test_an_object_lying_still_on_the_pitch_cannot_capture_the_track(
    client, source_video, calibrated, coach_headers, queue, settings, monkeypatch
):
    # On the pitch, steady and more confident than the moving match ball.
    still = BallCandidate(40, 30, 0.95, BALL_SIZE)
    frames = [[still, ball] for ball in MATCH_BALL]
    use_detector(monkeypatch, settings, detector=CandidateListDetector(frames))
    settings.ball_max_candidates = 1  # The filter runs before the limit.
    # The clip lasts 0.3 s, so a stay counts from 0.2 s here (60 s by default),
    # and the match ball's 2 px steps need cells smaller than that.
    settings.ball_stationary_seconds = 0.2
    settings.ball_stationary_radius_px = 0.5
    match_id = source_video[0].match_id
    job = enqueue(client, match_id, coach_headers)
    worker.track_match_ball(job["id"], 0)

    saved = client.get(f"/api/jobs/{job['id']}", headers=coach_headers).json()
    assert saved["status"] == "completed", saved
    summary = saved["ball_summary"]
    assert {key: summary[key] for key in STATIONARY_KEYS} == {
        "stationary_seconds": 0.2,
        "stationary_radius_px": 0.5,
        "stationary_gap_seconds": 10.0,
        "stationary_candidates": 4,
        "stationary_spots": [
            {
                "pixel_x": 40.0,
                "pixel_y": 30.0,
                "first_seconds": 0.0,
                "last_seconds": pytest.approx(0.3),
                "candidates": 4,
            }
        ],
    }
    assert (summary["total_candidates"], summary["inside_frames"]) == (4, 4)
    rows = get(client, match_id, coach_headers, "/positions").json()["items"]
    assert [row["pixel_x"] for row in rows] == [20, 22, 24, 26]


def test_a_track_mostly_off_the_pitch_completes_with_a_warning(
    client, source_video, calibrated, coach_headers, queue, settings, monkeypatch
):
    settings.ball_pitch_margin_metres = 50  # Far enough to keep the spare ball.
    detector = CandidateListDetector([[SPARE_BALL]] * 4)
    use_detector(monkeypatch, settings, detector=detector)
    job = enqueue(client, source_video[0].match_id, coach_headers)
    worker.track_match_ball(job["id"], 0)

    saved = client.get(f"/api/jobs/{job['id']}", headers=coach_headers).json()
    summary = saved["ball_summary"]
    assert (summary["coverage"], summary["mapped_frames"]) == (1, 4)
    assert (summary["inside_frames"], summary["off_pitch_candidates"]) == (0, 0)
    assert saved["status"] == "completed_with_warnings"
    assert (
        "Only 0% of located ball positions are on the pitch"
        in (saved["warning_message"])
    )


@pytest.mark.parametrize(
    "missing",
    # Saved before the pitch filter (like live job 29), or after it but before
    # the stationary filter (like live job 33).
    [PITCH_KEYS + STATIONARY_KEYS, STATIONARY_KEYS],
)
def test_summaries_saved_before_the_pitch_filter_are_still_served(
    client,
    session,
    source_video,
    calibrated,
    coach_headers,
    queue,
    settings,
    monkeypatch,
    missing,
):
    use_detector(monkeypatch, settings, [(20, 10), (22, 10), (24, 10), (26, 10)])
    match_id = source_video[0].match_id
    job = enqueue(client, match_id, coach_headers)
    worker.track_match_ball(job["id"], 0)
    session.expire_all()
    row = session.get(ProcessingJob, job["id"])
    older = dict(row.ball_summary)
    for key in missing:
        del older[key]
    row.ball_summary = older
    session.commit()

    response = get(client, match_id, coach_headers)
    assert response.status_code == 200, response.text
    summary = response.json()["summary"]
    assert {key: summary[key] for key in missing} == dict.fromkeys(missing)


def test_calibration_changes_make_results_stale_and_queued_jobs_fail(
    client,
    source_video,
    calibrated,
    coach_headers,
    queue,
    settings,
    monkeypatch,
    session,
):
    match_id = source_video[0].match_id
    use_detector(monkeypatch, settings, [(20, 10)] * 8)
    done = enqueue(client, match_id, coach_headers)
    worker.track_match_ball(done["id"], 0)
    queued = enqueue(client, match_id, coach_headers)
    session.execute(
        update(PitchCalibration)
        .where(PitchCalibration.id == calibrated.id)
        .values(updated_at=utc_now())
    )
    session.commit()
    response = get(client, match_id, coach_headers)
    assert response.status_code == 409 and "stale" in response.json()["detail"]

    with pytest.raises(Exception, match="calibration changed"):
        worker.track_match_ball(queued["id"], 0)
    failed = client.get(f"/api/jobs/{queued['id']}", headers=coach_headers).json()
    assert (
        failed["status"] == "failed"
        and "calibration changed" in (failed["error_message"])
    )
    retried = client.post(f"/api/jobs/{queued['id']}/retry", headers=coach_headers)
    assert retried.status_code == 202, retried.text
    session.expire_all()
    job = session.get(ProcessingJob, queued["id"])
    assert job.attempt == 1 and job.ball_summary is None
    assert job.calibration_snapshot == snapshot(calibrated)  # Recaptured.
    session.rollback()  # End this read: SQLite lets the worker write only then.
    worker.track_match_ball(queued["id"], 1)
    assert get(client, match_id, coach_headers).json()["job_id"] == queued["id"]


def test_damaged_or_moved_artifacts_are_not_served(
    client,
    source_video,
    calibrated,
    coach_headers,
    queue,
    settings,
    monkeypatch,
    session,
):
    match_id = source_video[0].match_id
    use_detector(monkeypatch, settings, [(20, 10)] * 4)
    job = enqueue(client, match_id, coach_headers)
    worker.track_match_ball(job["id"], 0)
    saved = session.get(ProcessingJob, job["id"])
    path = settings.storage_dir / saved.artifact_relative_path / "ball_positions.csv"
    with path.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.reader(stream))
    rows[1][3] = "1000.25"
    with path.open("w", newline="", encoding="utf-8") as stream:
        csv.writer(stream).writerows(rows)
    for suffix in ("", "/positions"):
        response = get(client, match_id, coach_headers, suffix)
        assert response.status_code == 409
        assert response.json()["detail"] == (
            "The ball-tracking result is invalid or unavailable."
        )
    session.execute(
        update(ProcessingJob)
        .where(ProcessingJob.id == job["id"])
        .values(artifact_relative_path="ball/../../outside")
    )
    session.commit()
    assert get(client, match_id, coach_headers).status_code == 409


@pytest.mark.parametrize(
    "role,read,write",
    [
        ("analyst", 200, 202),
        ("club_management", 200, 403),
        ("player", 403, 403),
    ],
)
def test_role_permissions(
    client,
    source_video,
    calibrated,
    coach_headers,
    queue,
    domain,
    settings,
    monkeypatch,
    role,
    read,
    write,
):
    match_id = source_video[0].match_id
    use_detector(monkeypatch, settings, [(20, 10)] * 4)
    job = enqueue(client, match_id, coach_headers)
    worker.track_match_ball(job["id"], 0)
    account = domain["post"](
        "users",
        {
            "email": f"ball-{role}@example.com",
            "full_name": role,
            "password": TEST_PASSWORD,
            "roles": [role],
        },
    )
    domain["post"](
        f"clubs/{domain['clubs'][0]['id']}/members", {"user_id": account["id"]}
    )
    headers = {
        "Authorization": f"Bearer {create_access_token(account['id'], settings)}"
    }
    for suffix in ("", "/positions"):
        assert get(client, match_id, headers, suffix).status_code == read
    response = client.post(
        f"/api/matches/{match_id}/jobs/ball-tracking", headers=headers
    )
    assert response.status_code == write


def test_cross_club_anonymous_and_uncalibrated_are_refused(
    client, source_video, coach_headers, queue, domain
):
    other = domain["matches"][1]["id"]
    for headers, status in ((coach_headers, 404), ({}, 401)):
        assert get(client, other, headers).status_code == status
        response = client.post(
            f"/api/matches/{other}/jobs/ball-tracking", headers=headers
        )
        assert response.status_code == status
    # The active video has no calibration yet.
    response = client.post(
        f"/api/matches/{source_video[0].match_id}/jobs/ball-tracking",
        headers=coach_headers,
    )
    assert response.status_code == 409 and "calibration" in response.json()["detail"]
    assert not queue.calls


def test_rq_payloads_are_ids_only(settings):
    queue = RQJobQueue(settings)
    queue.queue = Mock()
    queue.enqueue_ball_tracking(7, 2, "ball-attempt", video_seconds=60)
    queue.enqueue_match_events(8, 1, "events-attempt")
    (ball, ball_kwargs), (events, events_kwargs) = (
        (call.args, call.kwargs) for call in queue.queue.enqueue.call_args_list
    )
    assert ball == ("app.workers.ball_tracking.track_match_ball",)
    assert ball_kwargs["kwargs"] == {"processing_job_id": 7, "attempt": 2}
    assert events == ("app.workers.match_events.infer_match_events",)
    assert events_kwargs["kwargs"] == {"processing_job_id": 8, "attempt": 1}
    assert ball_kwargs["job_id"] == "ball-attempt" and events_kwargs["unique"]
    queue.close()


def rows_by_table(connection) -> dict[str, list[dict]]:
    return {
        name: [
            dict(row)
            for row in connection.execute(
                text(f'SELECT * FROM "{name}" ORDER BY rowid')
            ).mappings()
        ]
        for name in inspect(connection).get_table_names()
        if name != "alembic_version"
    }


def populate_job_references(session, source_video, admin) -> ProcessingJob:
    """A row in each table whose foreign key points at processing_jobs."""
    video = source_video[0]
    tracking = ProcessingJob(
        match_id=video.match_id,
        video_id=video.id,
        job_type="player_tracking",
        status="failed",
        current_stage="failed",
        created_by_user_id=admin.id,
        rq_job_id="tracking-attempt",
    )
    session.add(tracking)
    session.flush()
    session.add_all(
        [
            TrackTeamAssignment(
                match_id=video.match_id,
                tracking_job_id=tracking.id,
                tracking_version="a" * 64,
                track_id=1,
                automatic_team="team_a",
                automatic_confidence=0.9,
                manual_team="team_b",
            ),
            TeamColorSet(
                match_id=video.match_id,
                video_id=video.id,
                tracking_job_id=tracking.id,
                tracking_version="a" * 64,
                samples=[],
                prototypes=[],
                created_by_user_id=admin.id,
            ),
            ProcessingJobEvent(
                job_id=tracking.id,
                match_id=video.match_id,
                attempt=0,
                action="retry",
                from_status="failed",
                to_status="queued",
                actor_user_id=admin.id,
            ),
        ]
    )
    session.commit()
    return tracking


def test_0017_round_trip_keeps_every_referencing_row_and_foreign_key(
    engine, session, source_video, admin
):
    populate_job_references(session, source_video, admin)
    with engine.begin() as connection:
        config = migration_config(connection)
        before = rows_by_table(connection)
        assert all(
            before[name]
            for name in (
                "track_team_assignments",
                "team_color_sets",
                "processing_job_events",
            )
        )
        # Compare with the rows as 0017 left them: later revisions add columns.
        command.downgrade(config, "0017_ball_and_events")
        at_0017 = rows_by_table(connection)
        command.downgrade(config, "0016_processing_job_events")
        downgraded = rows_by_table(connection)
        for name, rows in at_0017.items():
            assert downgraded[name] == [
                {key: value for key, value in row.items() if key not in NEW_COLUMNS}
                for row in rows
            ]
        command.upgrade(config, "head")
        assert rows_by_table(connection) == before
        for table in (
            "track_team_assignments",
            "team_color_sets",
            "processing_job_events",
        ):
            references = connection.execute(
                text(f"PRAGMA foreign_key_list({table})")
            ).mappings()
            assert any(
                item["table"] == "processing_jobs" and item["on_delete"] == "RESTRICT"
                for item in references
            ), table
        assert connection.execute(text("PRAGMA foreign_key_check")).all() == []
        assert (
            connection.scalar(text("SELECT version_num FROM alembic_version"))
            == "0019_video_export"
        )


def test_0017_downgrade_refuses_ball_and_event_history(
    engine, session, source_video, admin
):
    video = source_video[0]
    session.add(
        ProcessingJob(
            match_id=video.match_id,
            video_id=video.id,
            job_type="ball_tracking",
            status="failed",
            current_stage="failed",
            created_by_user_id=admin.id,
        )
    )
    session.commit()
    with engine.begin() as connection:
        with pytest.raises(RuntimeError, match="ball-tracking or match-event jobs"):
            command.downgrade(
                migration_config(connection), "0016_processing_job_events"
            )
    assert session.scalar(select(ProcessingJob.job_type)) == "ball_tracking"
