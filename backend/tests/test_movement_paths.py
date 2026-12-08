"""Measured movement paths: the valid intervals behind each track's distance."""

import math

import pytest
import test_player_analytics_jobs as analytics_jobs

from app.models.media import ProcessingJob
from app.schemas.player_analytics import MovementInterval
from app.services.analytics_artifacts import read_rows
from app.services.player_analytics_service import simplify_path
from app.services.tracking_inputs import file_version
from app.workers import player_analytics as worker

domain = analytics_jobs.domain
source_video = analytics_jobs.source_video
calibrated = analytics_jobs.calibrated
detections = analytics_jobs.detections
tracks = analytics_jobs.tracks
coordinates = analytics_jobs.coordinates
upstream_queue = analytics_jobs.upstream_queue
trajectory_queue = analytics_jobs.trajectory_queue
trajectories = analytics_jobs.trajectories
queue = analytics_jobs.queue


def chain(count, segment=1, first=0, speed=2.0, sprint_at=()):
    """Connected 0.5 s windows along X; index i covers frames 5i to 5i + 5."""
    rows, start = [], first * speed * 0.5
    for index in range(first, first + count):
        step = speed * 0.5 * (4 if index in sprint_at else 1)
        rows.append(
            MovementInterval(
                track_id=7,
                segment_id=segment,
                start_frame=index * 5,
                end_frame=index * 5 + 5,
                start_timestamp=index * 0.5,
                end_timestamp=index * 0.5 + 0.5,
                start_x=start,
                start_y=10,
                end_x=start + step,
                end_y=10,
                dt_seconds=0.5,
                distance_metres=step,
                speed_mps=step / 0.5,
                speed_kmh=step / 0.5 * 3.6,
                above_sprint_threshold=step / 0.5 >= 7,
            )
        )
        start += step
    return rows


def test_short_paths_are_returned_unchanged():
    rows = chain(3)
    path = simplify_path(rows, limit=10)
    assert [p.merged_intervals for p in path] == [1, 1, 1]
    assert [(p.start_x, p.end_x, p.speed_kmh) for p in path] == [
        (r.start_x, r.end_x, r.speed_kmh) for r in rows
    ]
    assert all(p.track_id == 7 and p.segment_id == 1 for p in path)


def test_long_paths_merge_connected_intervals_only():
    # Frames 50 to 60 are missing, so the second run never joins the first.
    rows = chain(10) + chain(5, segment=2, first=12)
    path = simplify_path(rows, limit=5)
    assert [p.merged_intervals for p in path] == [3, 3, 3, 1, 3, 2]
    assert sum(p.merged_intervals for p in path) == len(rows)
    first = path[0]
    assert (first.start_frame, first.end_frame) == (0, 15)
    assert (first.start_x, first.end_x) == (0, 3)
    assert first.distance_metres == pytest.approx(3)
    assert first.speed_kmh == pytest.approx(3 / 1.5 * 3.6)
    assert path[4].start_frame == 60 and path[3].end_frame == 50
    assert {p.segment_id for p in path[4:]} == {2}
    assert sum(p.distance_metres for p in path) == pytest.approx(
        sum(r.distance_metres for r in rows)
    )


def test_a_merged_window_keeps_any_sprint():
    rows = chain(3, sprint_at=(1,))
    (merged,) = simplify_path(rows, limit=1)
    assert merged.above_sprint_threshold and merged.merged_intervals == 3
    assert merged.distance_metres == pytest.approx(6)
    assert merged.speed_kmh == pytest.approx(6 / 1.5 * 3.6)
    assert not any(p.above_sprint_threshold for p in simplify_path(chain(3), 1))


def test_path_api_returns_the_measured_intervals(
    client, trajectories, settings, engine, coach_headers, queue
):
    job = analytics_jobs.enqueue(client, trajectories.match_id, coach_headers)
    worker.analyze_players(job["id"], 0)
    stored = analytics_jobs.test_jobs.persisted_job(engine, job["id"])
    saved = [
        row
        for row in read_rows(
            settings.storage_dir / stored.artifact_relative_path / "intervals.csv",
            "intervals",
        )
        if row.track_id == 7
    ]
    response = analytics_jobs.result(
        client, trajectories.match_id, coach_headers, "/7/path"
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["track_id"] == 7 and body["job_id"] == job["id"]
    assert (body["pitch_length_metres"], body["pitch_width_metres"]) == (30, 20)
    assert body["measured_interval_count"] == len(saved) == 1
    assert body["method"] == "measured_intervals_v1"
    assert [
        (i["start_frame"], i["end_frame"], i["start_x"], i["end_y"])
        for i in body["intervals"]
    ] == [(r.start_frame, r.end_frame, r.start_x, r.end_y) for r in saved]
    detail = analytics_jobs.result(
        client, trajectories.match_id, coach_headers, "/7"
    ).json()
    assert math.isclose(body["total_distance_metres"], detail["total_distance_metres"])
    assert body["active_duration_seconds"] == detail["active_duration_seconds"]
    assert body["observed_coverage_percent"] == detail["observed_coverage_percent"]
    empty = analytics_jobs.result(
        client, trajectories.match_id, coach_headers, "/3/path"
    ).json()
    assert empty["intervals"] == [] and empty["measured_interval_count"] == 0
    missing = analytics_jobs.result(
        client, trajectories.match_id, coach_headers, "/999/path"
    )
    assert missing.status_code == 404
    assert "artifact_relative_path" not in response.text


def test_inconsistent_saved_intervals_are_unavailable(
    client, trajectories, settings, session, coach_headers, queue
):
    job = analytics_jobs.enqueue(client, trajectories.match_id, coach_headers)
    worker.analyze_players(job["id"], 0)
    stored = session.get(ProcessingJob, job["id"])
    path = settings.storage_dir / stored.artifact_relative_path / "intervals.csv"
    header = path.read_text(encoding="utf-8").splitlines()[0]
    # Same columns without Track 7's interval, and a manifest updated to match:
    # only the comparison with the saved track metrics can catch it.
    path.write_text(header + "\n", encoding="utf-8")
    summary = dict(stored.analytics_summary)
    summary["artifact_versions"] = {
        **summary["artifact_versions"],
        "intervals": file_version(path),
    }
    stored.analytics_summary = summary
    session.commit()
    response = analytics_jobs.result(
        client, trajectories.match_id, coach_headers, "/7/path"
    )
    assert response.status_code == 409
