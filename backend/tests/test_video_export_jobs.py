"""Annotated video export: saved boxes drawn on the decoded source frames.

The real four-frame clip, tracking artifact, assignments, worker, encoder and
publication all run; only the H.264 test needs an ffmpeg with libx264.
"""

import shutil
from unittest.mock import Mock

import cv2
import pytest
import test_ball_jobs
import test_jobs
import test_review
from conftest import migration_config
from sqlalchemy import text
from test_football import role_account

from alembic import command
from app.cv import annotated_video
from app.cv.annotated_video import ExportError, FrameBox, frame_boxes, output_size
from app.cv.detector import DetectionError
from app.models.football import Match
from app.models.media import ProcessingJob
from app.models.team_assignment import TrackTeamAssignment
from app.services.result_inputs import current_result
from app.services.team_assignment_service import tracking_version
from app.workers import ball_tracking as ball_worker
from app.workers import video_export as worker
from app.workers.queue import QueueUnavailable, RQJobQueue, get_job_queue

domain = test_review.domain
source_video = test_review.source_video
calibrated = test_review.calibrated
detections = test_review.detections
tracks = test_review.tracks
no_cv_execution = test_review.no_cv_execution
EXPORT_COLUMNS = {"export_snapshot", "export_summary"}


class RecordingQueue(test_jobs.RecordingQueue):
    def enqueue_video_export(self, job_id, attempt, rq_job_id, video_seconds=None):
        if self.unavailable:
            raise QueueUnavailable("Synthetic Redis failure")
        self.calls.append((job_id, attempt, rq_job_id))

    enqueue_ball_tracking = enqueue_video_export


@pytest.fixture
def queue(client, settings, tmp_path, monkeypatch):
    instance = RecordingQueue()
    client.app.dependency_overrides[get_job_queue] = lambda: instance
    monkeypatch.setattr(worker, "get_settings", lambda: settings)
    # Deterministic by default: the OpenCV MPEG-4 fallback needs no ffmpeg.
    settings.ffmpeg_path = str(tmp_path / "ffmpeg-not-installed")
    yield instance
    client.app.dependency_overrides.pop(get_job_queue, None)


@pytest.fixture
def labelled(tracks, domain, settings, session):
    """Track 3 is classified Team A; Track 7 is corrected to Team B and named."""
    session.expire_all()
    match = session.get(Match, tracks.match_id)
    version = tracking_version(
        current_result(session, match, "tracking", settings).version
    )
    for track_id, manual, player in (
        (3, None, None),
        (7, "team_b", domain["players"][0]["id"]),
    ):
        session.add(
            TrackTeamAssignment(
                match_id=tracks.match_id,
                tracking_job_id=tracks.id,
                tracking_version=version,
                track_id=track_id,
                automatic_team="team_a",
                automatic_confidence=0.9,
                manual_team=manual,
                player_id=player,
            )
        )
    session.commit()
    return tracks


def export(client, match_id, headers, **params):
    response = client.post(
        f"/api/matches/{match_id}/jobs/video-export", params=params, headers=headers
    )
    assert response.status_code == 202, response.text
    return response.json()


def status(client, match_id, headers):
    response = client.get(f"/api/matches/{match_id}/video-export", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def exported_files(settings):
    exports = settings.storage_dir / "exports"
    return [path for path in exports.rglob("*") if path.is_file()]


def decode(path):
    capture = cv2.VideoCapture(str(path))
    frames = []
    while True:
        readable, image = capture.read()
        if not readable:
            break
        frames.append(image)
    capture.release()
    return frames


def edge(frame, x):
    """Mean BGR colour of a box's left edge, below its label and the top bar."""
    return frame[15:35, x - 1 : x + 2].reshape(-1, 3).mean(axis=0)


def test_export_draws_team_coloured_named_boxes_and_serves_the_mp4(
    client, labelled, queue, engine, settings, tmp_path, coach_headers
):
    match_id = labelled.match_id
    assert status(client, match_id, coach_headers)["available"] is False
    job = export(client, match_id, coach_headers)
    assert job["job_type"] == "video_export" and job["export_summary"] is None
    assert queue.calls[-1][:2] == (job["id"], 0)

    worker.export_video(job["id"], 0)

    saved = test_jobs.persisted_job(engine, job["id"])
    assert saved.status == "completed_with_warnings", saved.error_message
    assert "H.264" in saved.warning_message
    # Only the published file remains: the partial encode was renamed into place.
    assert [path.name for path in exported_files(settings)] == [
        saved.artifact_relative_path.rsplit("/", 1)[1]
    ]
    body = status(client, match_id, coach_headers)
    assert body["available"] and body["current"] and not body["stale"]
    summary = body["summary"]
    assert (summary["frame_count"], summary["width"], summary["height"]) == (4, 64, 48)
    assert (summary["codec"], summary["fps"], summary["ball_trail"]) == (
        "mpeg4",
        10,
        False,
    )
    assert (
        summary["tracks_drawn"],
        summary["labelled_tracks"],
        summary["named_tracks"],
        summary["held_frames"],
    ) == (2, 2, 1, 0)
    response = client.get(
        f"/api/matches/{match_id}/video-export/file", headers=coach_headers
    )
    assert response.status_code == 200
    assert response.headers["content-type"] == "video/mp4"
    assert response.headers["cache-control"] == "no-store"
    disposition = response.headers["content-disposition"]
    assert f"footlytics-match-{match_id}-annotated.mp4" in disposition
    path = tmp_path / "download.mp4"
    path.write_bytes(response.content)
    frames = decode(path)
    assert len(frames) == 4 and frames[0].shape == (48, 64, 3)
    # Track 3 (x 10) is drawn in Team A sky blue, Track 7 (x 40) in Team B amber.
    team_a, team_b = edge(frames[0], 10), edge(frames[0], 40)
    assert team_a[0] > team_a[2] + 60
    assert team_b[2] > team_b[0] + 60


def test_h264_when_ffmpeg_can_encode_it(
    client, labelled, queue, engine, settings, coach_headers
):
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None or not annotated_video.h264_available(ffmpeg):
        pytest.skip("ffmpeg with libx264 is not installed")
    settings.ffmpeg_path = ffmpeg
    job = export(client, labelled.match_id, coach_headers)
    worker.export_video(job["id"], 0)
    saved = test_jobs.persisted_job(engine, job["id"])
    assert saved.status == "completed" and saved.warning_message is None
    assert saved.export_summary["codec"] == "h264"
    path = settings.storage_dir / saved.artifact_relative_path
    assert path.read_bytes()[4:8] == b"ftyp"
    frames = decode(path)
    assert len(frames) == 4
    assert edge(frames[0], 10)[0] > edge(frames[0], 10)[2] + 60


def test_label_changes_make_the_export_stale_and_refuse_the_file(
    client, labelled, queue, coach_headers
):
    match_id = labelled.match_id
    job = export(client, match_id, coach_headers)
    worker.export_video(job["id"], 0)
    unlink = client.patch(
        f"/api/matches/{match_id}/tracks/7/player",
        json={"player_id": None},
        headers=coach_headers,
    )
    assert unlink.status_code == 200, unlink.text
    body = status(client, match_id, coach_headers)
    assert body["available"] and body["stale"] and not body["current"]
    response = client.get(
        f"/api/matches/{match_id}/video-export/file", headers=coach_headers
    )
    assert response.status_code == 409
    assert "Regenerate" in response.json()["detail"]


def test_inputs_changed_after_queueing_fail_then_retry_exports_current_labels(
    client, labelled, queue, engine, settings, coach_headers
):
    match_id = labelled.match_id
    job = export(client, match_id, coach_headers)
    client.patch(
        f"/api/matches/{match_id}/tracks/7/player",
        json={"player_id": None},
        headers=coach_headers,
    )
    with pytest.raises(Exception, match="changed"):
        worker.export_video(job["id"], 0)
    failed = test_jobs.persisted_job(engine, job["id"])
    assert failed.status == "failed" and "changed" in failed.error_message
    assert failed.artifact_relative_path is None
    assert not exported_files(settings)
    retry = client.post(f"/api/jobs/{job['id']}/retry", headers=coach_headers)
    assert retry.status_code == 202, retry.text
    worker.export_video(job["id"], 1)
    body = status(client, match_id, coach_headers)
    assert body["current"] and body["summary"]["named_tracks"] == 0


def test_ball_trail_needs_a_current_ball_track(client, labelled, queue, coach_headers):
    match_id = labelled.match_id
    assert status(client, match_id, coach_headers)["ball_available"] is False
    response = client.post(
        f"/api/matches/{match_id}/jobs/video-export",
        params={"ball_trail": True},
        headers=coach_headers,
    )
    assert response.status_code == 409
    assert "ball" in response.json()["detail"].lower()


def test_ball_trail_draws_the_experimental_ball_track(
    client, labelled, queue, engine, settings, monkeypatch, tmp_path, coach_headers
):
    match_id = labelled.match_id
    test_ball_jobs.use_detector(
        monkeypatch, settings, [(30, 25), (31, 25), None, (33, 25)]
    )
    ball = client.post(
        f"/api/matches/{match_id}/jobs/ball-tracking", headers=coach_headers
    )
    assert ball.status_code == 202, ball.text
    ball_worker.track_match_ball(ball.json()["id"], 0)
    assert status(client, match_id, coach_headers)["ball_available"] is True
    job = export(client, match_id, coach_headers, ball_trail=True)
    worker.export_video(job["id"], 0)
    body = status(client, match_id, coach_headers)
    assert body["current"] and body["summary"]["ball_trail"] is True
    assert body["summary"]["ball_frames"] == 4
    path = tmp_path / "ball.mp4"
    path.write_bytes(
        client.get(
            f"/api/matches/{match_id}/video-export/file", headers=coach_headers
        ).content
    )
    # The ball is white: every channel is high, unlike the grey frame or a team.
    assert decode(path)[3][23:28, 31:36].min(axis=2).max() > 220


@pytest.mark.parametrize(
    "error,message",
    [
        (DetectionError("A video frame could not be decoded."), None),
        (
            ExportError("ffmpeg could not encode the export. Check the worker log."),
            None,
        ),
        (RuntimeError("/private/storage/trace"), "Video export failed."),
    ],
)
def test_failures_show_only_curated_messages(
    client,
    labelled,
    queue,
    engine,
    settings,
    monkeypatch,
    coach_headers,
    error,
    message,
):
    monkeypatch.setattr(worker, "render", Mock(side_effect=error))
    job = export(client, labelled.match_id, coach_headers)
    with pytest.raises(type(error)):
        worker.export_video(job["id"], 0)
    failed = test_jobs.persisted_job(engine, job["id"])
    assert failed.status == "failed" and failed.artifact_relative_path is None
    assert failed.error_message.startswith(message or str(error))
    assert "private" not in failed.error_message
    assert not exported_files(settings)


def test_damaged_published_video_is_not_served(
    client, labelled, queue, engine, settings, coach_headers
):
    job = export(client, labelled.match_id, coach_headers)
    worker.export_video(job["id"], 0)
    saved = test_jobs.persisted_job(engine, job["id"])
    with (settings.storage_dir / saved.artifact_relative_path).open("ab") as stream:
        stream.write(b"tampered")
    body = status(client, labelled.match_id, coach_headers)
    assert not body["available"] and not body["current"]
    response = client.get(
        f"/api/matches/{labelled.match_id}/video-export/file", headers=coach_headers
    )
    assert response.status_code == 409


@pytest.mark.parametrize(
    "role,start,read",
    [("analyst", 202, 200), ("club_management", 403, 200), ("player", 403, 403)],
)
def test_role_permissions(client, labelled, queue, domain, role, start, read):
    _, headers = role_account(client, domain, role)
    match_id = labelled.match_id
    started = client.post(f"/api/matches/{match_id}/jobs/video-export", headers=headers)
    assert started.status_code == start
    read_status = client.get(f"/api/matches/{match_id}/video-export", headers=headers)
    assert read_status.status_code == read


def test_other_clubs_and_anonymous_are_refused(client, domain, queue, coach_headers):
    other = domain["matches"][1]["id"]
    for method, path in (
        ("post", f"/api/matches/{other}/jobs/video-export"),
        ("get", f"/api/matches/{other}/video-export"),
        ("get", f"/api/matches/{other}/video-export/file"),
    ):
        assert getattr(client, method)(path, headers=coach_headers).status_code == 404
        assert getattr(client, method)(path).status_code == 401


def test_boxes_are_held_until_the_next_processed_frame():
    a, b, c = (FrameBox(track, 0, 0, 1, 1) for track in (1, 2, 3))
    shown = frame_boxes(range(8), iter([(0, [a]), (2, [b]), (6, [c])]), 2)
    assert [(n, [box.track_id for box in boxes], held) for n, boxes, held in shown] == [
        (0, [1], False),
        (1, [1], True),
        (2, [2], False),
        (3, [2], True),
        (4, [], False),
        (5, [], False),
        (6, [3], False),
        (7, [3], True),
    ]
    with pytest.raises(ValueError):
        list(frame_boxes(range(2), iter([(0, [a]), (4, [b])]), 2))


def test_output_keeps_the_aspect_ratio_within_the_width_limit():
    assert output_size(1920, 1080, 1280) == (1280, 720)
    assert output_size(64, 48, 1280) == (64, 48)
    assert output_size(1000, 563, 640) == (640, 360)


def test_default_width_keeps_panorama_players_readable(settings):
    # At 1280 px, players in a 4096 x 734 panorama were only a few pixels high.
    width = settings.video_export_max_width
    assert output_size(4096, 734, width) == (2560, 458)
    assert output_size(1920, 1080, width) == (1920, 1080)  # Broadcast: native.


def test_rq_payload_is_ids_only(settings):
    queue = RQJobQueue(settings)
    queue.queue = Mock()
    queue.enqueue_video_export(9, 1, "export-attempt", video_seconds=60)
    (call,) = queue.queue.enqueue.call_args_list
    assert call.args == ("app.workers.video_export.export_video",)
    assert call.kwargs["kwargs"] == {"processing_job_id": 9, "attempt": 1}
    assert call.kwargs["job_id"] == "export-attempt" and call.kwargs["unique"]
    queue.close()


def test_0019_round_trip_keeps_rows_and_refuses_to_drop_exports(
    engine, session, source_video, admin
):
    test_ball_jobs.populate_job_references(session, source_video, admin)
    with engine.begin() as connection:
        config = migration_config(connection)
        before = test_ball_jobs.rows_by_table(connection)
        command.downgrade(config, "0018_track_player_links")
        downgraded = test_ball_jobs.rows_by_table(connection)
        for name, rows in before.items():
            assert downgraded[name] == [
                {key: value for key, value in row.items() if key not in EXPORT_COLUMNS}
                for row in rows
            ]
        command.upgrade(config, "head")
        assert test_ball_jobs.rows_by_table(connection) == before
        assert connection.execute(text("PRAGMA foreign_key_check")).all() == []
    video = source_video[0]
    session.add(
        ProcessingJob(
            match_id=video.match_id,
            video_id=video.id,
            job_type="video_export",
            status="failed",
            current_stage="failed",
            created_by_user_id=admin.id,
        )
    )
    session.commit()
    with engine.begin() as connection:
        with pytest.raises(RuntimeError, match="annotated video"):
            command.downgrade(migration_config(connection), "0018_track_player_links")
