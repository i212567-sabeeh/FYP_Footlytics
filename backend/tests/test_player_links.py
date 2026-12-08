"""Staff links from CV tracks to squad players, and per-player totals."""

import pytest
import test_player_analytics_jobs as analytics_jobs
from conftest import TEST_PASSWORD, migration_config
from sqlalchemy import text
from test_player_analytics import point

from alembic import command
from app.auth.tokens import create_access_token
from app.models.football import Match
from app.models.team_assignment import TrackTeamAssignment
from app.services.result_inputs import current_result
from app.services.team_assignment_service import tracking_version
from app.workers import player_analytics as worker

domain = analytics_jobs.domain
source_video = analytics_jobs.source_video
calibrated = analytics_jobs.calibrated
detections = analytics_jobs.detections
tracks = analytics_jobs.tracks
coordinates = analytics_jobs.coordinates
upstream_queue = analytics_jobs.upstream_queue
trajectory_queue = analytics_jobs.trajectory_queue
queue = analytics_jobs.queue


def walk(track, start, end, y):
    """A steady 1 m/s walk along X, sampled every 0.1 s of a 20 fps video."""
    steps = round((end - start) * 10)
    return [
        point(t, 2 + i / 10, y, track=track, frame=round(t * 20))
        for i in range(steps + 1)
        for t in [start + i / 10]
    ]


@pytest.fixture
def moving(source_video, detections, tracks, coordinates, settings, session):
    # Tracks 3 and 7 move at the same time; Track 9 starts after both end.
    points = walk(3, 0, 2, 5) + walk(7, 1, 3, 10) + walk(9, 4, 6, 15)
    job = analytics_jobs.publish_synthetic_pipeline(
        session, settings, source_video, detections, tracks, coordinates, points
    )
    # Read the saved state the API will see, not attributes kept in memory.
    session.expire_all()
    match = session.get(Match, job.match_id)
    version = tracking_version(
        current_result(session, match, "tracking", settings).version
    )
    for track_id in (3, 7, 9):
        session.add(
            TrackTeamAssignment(
                match_id=job.match_id,
                tracking_job_id=tracks.id,
                tracking_version=version,
                track_id=track_id,
                automatic_team="team_a",
                automatic_confidence=0.9,
            )
        )
    session.commit()
    return job


@pytest.fixture
def squad(domain, coach_headers):
    north = domain["players"][0]
    benched = domain["post"](
        "players",
        {"club_id": domain["clubs"][0]["id"], "first_name": "Ben", "last_name": "Ched"},
    )
    keeper = domain["post"](
        "players",
        {
            "club_id": domain["clubs"][0]["id"],
            "first_name": "Kim",
            "last_name": "Keeper",
            "display_name": "K. Keeper",
        },
    )
    domain["post"](
        f"teams/{domain['teams'][1]['id']}/squad",
        {"player_id": keeper["id"], "shirt_number": 1},
        coach_headers,
    )
    return {
        "north": north,
        "keeper": keeper,
        "benched": benched,
        "south": domain["players"][1],
    }


def analyze(client, match_id, headers):
    job = analytics_jobs.enqueue(client, match_id, headers)
    worker.analyze_players(job["id"], 0)


def link(client, match_id, track_id, player_id, headers):
    return client.patch(
        f"/api/matches/{match_id}/tracks/{track_id}/player",
        json={"player_id": player_id},
        headers=headers,
    )


def get(client, match_id, suffix, headers):
    return client.get(f"/api/matches/{match_id}/{suffix}", headers=headers)


def test_links_name_tracks_and_add_up_what_they_measured(
    client, moving, squad, coach_headers, queue
):
    match_id = moving.match_id
    analyze(client, match_id, coach_headers)
    north = squad["north"]["id"]
    linked = link(client, match_id, 3, north, coach_headers)
    assert linked.status_code == 200, linked.text
    assert linked.json()["player_id"] == north
    assert linked.json()["player_name"] == "Test North"
    assert linked.json()["effective_team"] == "team_a"
    assert link(client, match_id, 9, north, coach_headers).status_code == 200
    rows = get(client, match_id, "team-assignments", coach_headers).json()["items"]
    assert {r["track_id"]: r["player_name"] for r in rows} == {
        3: "Test North",
        7: None,
        9: "Test North",
    }
    tracks = {
        t: get(client, match_id, f"player-analytics/{t}", coach_headers).json()
        for t in (3, 9)
    }
    response = get(client, match_id, "linked-players", coach_headers)
    assert response.status_code == 200, response.text
    (player,) = response.json()["items"]
    assert player["player_id"] == north and player["player_name"] == "Test North"
    assert player["teams"] == ["team_a"] and player["shirt_number"] == 9
    assert player["track_ids"] == player["analyzed_track_ids"] == [3, 9]
    assert player["simultaneous_track_pairs"] == []
    duration = sum(t["active_duration_seconds"] for t in tracks.values())
    distance = sum(t["total_distance_metres"] for t in tracks.values())
    assert player["active_duration_seconds"] == pytest.approx(duration)
    assert player["total_distance_metres"] == pytest.approx(distance)
    assert player["average_speed_kmh"] == pytest.approx(distance / duration * 3.6)
    assert player["max_speed_kmh"] == pytest.approx(
        max(t["max_speed_kmh"] for t in tracks.values())
    )
    assert player["first_timestamp"] == tracks[3]["first_timestamp"]
    assert player["last_timestamp"] == tracks[9]["last_timestamp"]
    assert player["observed_coverage_percent"] == pytest.approx(
        100 * duration / player["video_duration_seconds"]
    )
    heatmap = get(client, match_id, f"linked-players/{north}/heatmap", coach_headers)
    assert heatmap.status_code == 200, heatmap.text
    cells = heatmap.json()["cells"]
    assert heatmap.json()["total_occupancy_seconds"] == pytest.approx(duration)
    assert sum(c["occupancy_seconds"] for c in cells) == pytest.approx(duration)
    assert sum(c["occupancy_fraction"] for c in cells) == pytest.approx(1)
    assert heatmap.json()["track_ids"] == [3, 9]
    path = get(client, match_id, f"linked-players/{north}/path", coach_headers)
    assert path.status_code == 200, path.text
    intervals = path.json()["intervals"]
    assert path.json()["measured_interval_count"] == sum(
        t["valid_interval_count"] for t in tracks.values()
    )
    assert [i["track_id"] for i in intervals] == sorted(
        i["track_id"] for i in intervals
    )
    assert {i["track_id"] for i in intervals} == {3, 9}
    assert sum(i["distance_metres"] for i in intervals) == pytest.approx(distance)
    cleared = link(client, match_id, 3, None, coach_headers)
    assert cleared.status_code == 200 and cleared.json()["player_name"] is None
    (player,) = get(client, match_id, "linked-players", coach_headers).json()["items"]
    assert player["track_ids"] == [9]


def test_tracks_measured_at_the_same_time_cannot_name_one_player(
    client, moving, squad, coach_headers, queue
):
    match_id = moving.match_id
    analyze(client, match_id, coach_headers)
    assert (
        link(client, match_id, 3, squad["north"]["id"], coach_headers).status_code
        == 200
    )
    clash = link(client, match_id, 7, squad["north"]["id"], coach_headers)
    assert clash.status_code == 409
    assert "Track 7 was measured at the same time as Track 3" in clash.json()["detail"]
    rows = get(client, match_id, "team-assignments", coach_headers).json()["items"]
    assert [r["player_id"] for r in rows if r["track_id"] == 7] == [None]
    keeper = link(client, match_id, 7, squad["keeper"]["id"], coach_headers)
    assert keeper.status_code == 200 and keeper.json()["player_name"] == "K. Keeper"
    players = get(client, match_id, "linked-players", coach_headers).json()["items"]
    # Team A players are listed before Team B players.
    assert [(p["player_name"], p["teams"], p["shirt_number"]) for p in players] == [
        ("Test North", ["team_a"], 9),
        ("K. Keeper", ["team_b"], 1),
    ]


def test_links_made_before_analytics_report_a_simultaneous_pair_later(
    client, moving, squad, coach_headers, queue
):
    match_id = moving.match_id
    assert get(client, match_id, "linked-players", coach_headers).status_code == 409
    for track_id in (3, 7):
        assert (
            link(
                client, match_id, track_id, squad["north"]["id"], coach_headers
            ).status_code
            == 200
        )
    analyze(client, match_id, coach_headers)
    (player,) = get(client, match_id, "linked-players", coach_headers).json()["items"]
    assert player["simultaneous_track_pairs"] == [[3, 7]]


def test_only_active_squad_players_of_this_match_can_be_linked(
    client, moving, squad, coach_headers, queue
):
    match_id = moving.match_id
    linkable = get(client, match_id, "linkable-players", coach_headers)
    assert linkable.status_code == 200
    assert [(p["player_name"], p["teams"]) for p in linkable.json()] == [
        ("Test North", ["team_a"]),
        ("K. Keeper", ["team_b"]),
    ]
    for player in (squad["benched"]["id"], squad["south"]["id"], 999999):
        response = link(client, match_id, 3, player, coach_headers)
        assert response.status_code == 422
        assert "active squad" in response.json()["detail"]
    missing = link(client, match_id, 99, squad["north"]["id"], coach_headers)
    assert missing.status_code == 404
    for body in ({}, {"player_id": 0}, {"player_id": squad["north"]["id"], "x": 1}):
        response = client.patch(
            f"/api/matches/{match_id}/tracks/3/player", json=body, headers=coach_headers
        )
        assert response.status_code == 422
    assert get(
        client, match_id, "linked-players/12345/heatmap", coach_headers
    ).status_code in (
        404,
        409,
    )


def test_unlinked_player_results_are_not_found(
    client, moving, squad, coach_headers, queue
):
    analyze(client, moving.match_id, coach_headers)
    for suffix in ("heatmap", "path"):
        response = get(
            client,
            moving.match_id,
            f"linked-players/{squad['north']['id']}/{suffix}",
            coach_headers,
        )
        assert response.status_code == 404


@pytest.mark.parametrize(
    "role,read,write",
    [
        ("analyst", 200, 200),
        ("club_management", 200, 403),
        ("player", 403, 403),
    ],
)
def test_role_permissions(
    client, moving, squad, domain, settings, coach_headers, queue, role, read, write
):
    analyze(client, moving.match_id, coach_headers)
    account = domain["post"](
        "users",
        {
            "email": f"links-{role}@example.com",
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
    for suffix in ("linkable-players", "linked-players"):
        assert get(client, moving.match_id, suffix, headers).status_code == read
    assert (
        link(client, moving.match_id, 3, squad["north"]["id"], headers).status_code
        == write
    )


def test_cross_club_and_anonymous_requests_are_denied(
    client, domain, coach_headers, squad
):
    match_id = domain["matches"][1]["id"]
    for headers, status in ((coach_headers, 404), ({}, 401)):
        for suffix in ("linkable-players", "linked-players", "linked-players/1/path"):
            assert get(client, match_id, suffix, headers).status_code == status
        assert (
            link(client, match_id, 3, squad["north"]["id"], headers).status_code
            == status
        )


LINKED_ROWS = text(
    "SELECT count(*) FROM track_team_assignments WHERE player_id IS NOT NULL"
)


def test_downgrade_keeps_existing_links(client, moving, squad, engine, coach_headers):
    response = link(client, moving.match_id, 3, squad["north"]["id"], coach_headers)
    assert response.status_code == 200
    with engine.begin() as connection:
        with pytest.raises(RuntimeError, match="linked to players"):
            command.downgrade(migration_config(connection), "0017_ball_and_events")
        assert connection.scalar(LINKED_ROWS) == 1
