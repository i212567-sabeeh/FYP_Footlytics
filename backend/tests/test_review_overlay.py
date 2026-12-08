"""Saved boxes as data, the undrawn frame and track runs for the interactive review."""

from unittest.mock import Mock

import cv2
import numpy as np
import pytest
import test_review
from conftest import TEST_PASSWORD
from sqlalchemy import update

from app.auth.tokens import create_access_token
from app.database.base import utc_now
from app.database.session import create_session_factory
from app.models.calibration import PitchCalibration
from app.models.football import Match
from app.models.team_assignment import TrackTeamAssignment
from app.services import review_service
from app.services.result_inputs import current_result
from app.services.team_assignment_service import tracking_version

domain = test_review.domain
source_video = test_review.source_video
calibrated = test_review.calibrated
detections = test_review.detections
tracks = test_review.tracks
no_cv_execution = test_review.no_cv_execution

# Every read the overlay makes, with the parameters each needs.
READS = [
    ("detections/boxes", {"frame_number": 0}),
    ("tracking/boxes", {"frame_number": 0}),
    ("detections/frame", {"frame_number": 0}),
    ("tracking/frame", {"frame_number": 0}),
    ("tracking/tracks/3", {}),
]


def api(job, path):
    return f"/api/matches/{job.match_id}/{path}"


def box(x1, x2, confidence, track_id=None, team=None, player_name=None):
    return {
        "x1": x1,
        "y1": 5,
        "x2": x2,
        "y2": 40,
        "confidence": confidence,
        "track_id": track_id,
        "team": team,
        "player_name": player_name,
    }


@pytest.fixture
def labelled(tracks, domain, settings, session):
    """Track 7: classified Team A, corrected to Team B and linked to a player."""
    session.expire_all()
    match = session.get(Match, tracks.match_id)
    version = tracking_version(
        current_result(session, match, "tracking", settings).version
    )
    session.add(
        TrackTeamAssignment(
            match_id=tracks.match_id,
            tracking_job_id=tracks.id,
            tracking_version=version,
            track_id=7,
            automatic_team="team_a",
            automatic_confidence=0.9,
            manual_team="team_b",
            player_id=domain["players"][0]["id"],
        )
    )
    session.commit()
    return tracks


def test_boxes_are_the_saved_rows_of_one_processed_frame(
    client, tracks, detections, coach_headers
):
    response = client.get(
        api(tracks, "tracking/boxes"), params={"frame_number": 3}, headers=coach_headers
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["job_id"], body["video_id"], body["frame_number"]) == (
        tracks.id,
        tracks.video_id,
        3,
    )
    assert (body["frame_width"], body["frame_height"]) == (64, 48)
    assert body["boxes"] == [box(13, 23, 0.9, 3), box(40, 50, 0.85, 7)]
    detected = client.get(
        api(tracks, "detections/boxes"),
        params={"frame_number": 3},
        headers=coach_headers,
    ).json()
    assert detected["job_id"] == detections.id
    assert detected["boxes"][0] == box(13, 23, 0.9)
    assert [item["confidence"] for item in detected["boxes"]] == [0.9, 0.85]
    # Without a frame the first frame with observations opens, as in the preview.
    default = client.get(api(tracks, "tracking/boxes"), headers=coach_headers).json()
    assert default["frame_number"] == 0
    empty = client.get(
        api(tracks, "tracking/boxes"), params={"frame_number": 2}, headers=coach_headers
    ).json()
    assert (empty["frame_number"], empty["boxes"]) == (2, [])


def test_tracking_boxes_carry_the_effective_team_and_linked_name(
    client, labelled, coach_headers
):
    boxes = client.get(
        api(labelled, "tracking/boxes"),
        params={"frame_number": 1},
        headers=coach_headers,
    ).json()["boxes"]
    assert [
        (item["track_id"], item["team"], item["player_name"]) for item in boxes
    ] == [
        (3, None, None),
        (7, "team_b", "Test North"),
    ]
    track = client.get(api(labelled, "tracking/tracks/7"), headers=coach_headers)
    assert (track.json()["team"], track.json()["player_name"]) == (
        "team_b",
        "Test North",
    )


def test_frame_is_the_decoded_frame_without_drawn_boxes(
    client, tracks, coach_headers, monkeypatch
):
    rectangle = Mock(wraps=cv2.rectangle)
    monkeypatch.setattr(cv2, "rectangle", rectangle)
    for kind, job_id in (("detections", None), ("tracking", tracks.id)):
        response = client.get(
            api(tracks, f"{kind}/frame"),
            params={"frame_number": 3},
            headers=coach_headers,
        )
        assert response.status_code == 200, response.text
        assert response.headers["content-type"] == "image/jpeg"
        assert response.headers["cache-control"] == "no-store"
        assert response.headers["x-frame-number"] == "3"
        assert float(response.headers["x-frame-timestamp-seconds"]) == pytest.approx(
            0.3
        )
        if job_id is not None:
            assert response.headers["x-job-id"] == str(job_id)
        image = cv2.imdecode(np.frombuffer(response.content, np.uint8), 1)
        assert image.shape == (48, 64, 3) and image.std() < 3
    rectangle.assert_not_called()


@pytest.mark.parametrize(
    "params",
    [{}, {"frame_number": -1}, {"frame_number": 4}, {"frame_number": "oops"}],
)
def test_frame_and_boxes_need_a_processed_frame(client, tracks, coach_headers, params):
    for kind in ("detections", "tracking"):
        frame = client.get(
            api(tracks, f"{kind}/frame"), params=params, headers=coach_headers
        )
        assert frame.status_code == 422
        if params:
            boxes = client.get(
                api(tracks, f"{kind}/boxes"), params=params, headers=coach_headers
            )
            assert boxes.status_code == 422


def test_track_runs_list_consecutive_processed_frames(client, tracks, coach_headers):
    response = client.get(api(tracks, "tracking/tracks/3"), headers=coach_headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["job_id"], body["track_id"], body["observations"]) == (tracks.id, 3, 3)
    assert (body["first_frame"], body["last_frame"]) == (0, 3)
    assert body["segments"] == [[0, 1], [3, 3]]
    assert (body["team"], body["player_name"]) == (None, None)
    missing = client.get(api(tracks, "tracking/tracks/99"), headers=coach_headers)
    assert missing.status_code == 404
    assert "Track 99" in missing.json()["detail"]
    invalid = client.get(api(tracks, "tracking/tracks/0"), headers=coach_headers)
    assert invalid.status_code == 422


def test_superseded_or_corrupt_results_are_refused(
    client, tracks, settings, coach_headers
):
    for path, params in READS:
        stale = client.get(
            api(tracks, path), params={**params, "job_id": 99999}, headers=coach_headers
        )
        assert stale.status_code == 409, path
    artifact = settings.storage_dir / tracks.artifact_relative_path
    artifact.write_text(
        artifact.read_text().replace("10,5,20,40", "10,5,10,40"), encoding="utf-8"
    )
    for path in ("tracking/boxes", "tracking/tracks/3"):
        response = client.get(api(tracks, path), headers=coach_headers)
        assert response.status_code == 409, path
        assert str(settings.storage_dir) not in response.text


@pytest.mark.parametrize(
    "path,params,step",
    [
        ("tracking/boxes", {"frame_number": 1}, "_observations"),
        ("tracking/frame", {"frame_number": 1}, "extract_frame"),
        ("tracking/tracks/3", {}, "_appearances"),
    ],
)
def test_result_changed_while_reading_is_refused(
    client, tracks, calibrated, engine, coach_headers, monkeypatch, path, params, step
):
    original = getattr(review_service, step)
    calibration_id = calibrated.id

    def changed(*args, **kwargs):
        result = original(*args, **kwargs)
        with create_session_factory(engine)() as session:
            session.execute(
                update(PitchCalibration)
                .where(PitchCalibration.id == calibration_id)
                .values(updated_at=utc_now())
            )
            session.commit()
        return result

    monkeypatch.setattr(review_service, step, changed)
    response = client.get(api(tracks, path), params=params, headers=coach_headers)
    assert response.status_code == 409


@pytest.mark.parametrize("role", ["analyst", "club_management", "player"])
def test_overlay_reads_follow_review_permissions(
    client, tracks, domain, settings, role
):
    account = domain["post"](
        "users",
        {
            "email": f"overlay-{role}@example.com",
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
    for path, params in READS:
        response = client.get(api(tracks, path), params=params, headers=headers)
        assert response.status_code == (403 if role == "player" else 200), path


def test_overlay_reads_deny_other_clubs_and_anonymous(client, domain, coach_headers):
    other = domain["matches"][1]["id"]
    for path, params in READS:
        url = f"/api/matches/{other}/{path}"
        assert client.get(url, params=params, headers=coach_headers).status_code == 404
        assert client.get(url, params=params).status_code == 401
