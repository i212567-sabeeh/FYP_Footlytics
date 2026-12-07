"""Phase 17 heuristics on synthetic pitch positions: control, spells, events."""

import pytest

from app.analytics.passes import link_spells, observed_share
from app.analytics.possession import find_spells, possession_time
from app.analytics.shots import shot_candidates
from app.analytics.trajectory_rows import CleanObservation
from app.cv.events import (
    BallSample,
    ControlFrame,
    EventParameters,
    Nearest,
    classify,
    nearest_players,
)

RULES = EventParameters(
    control_radius_metres=2.0,
    contest_margin_metres=0.5,
    min_control_frames=2,
    max_spell_gap_seconds=1.0,
    max_link_seconds=5.0,
    min_pass_distance_metres=3.0,
    shot_min_speed_mps=15.0,
    shot_max_distance_metres=30.0,
    shot_window_seconds=0.5,
    goal_margin_metres=2.0,
    sync_tolerance_seconds=0.1,
)
TEAMS = {1: "team_a", 2: "team_a", 3: "team_b", 4: "team_b"}


def player(frame, track, x, y, t=None):
    return CleanObservation(frame, frame / 10 if t is None else t, track, 1, (x, y))


def held(frame, track, x, y=34.0):
    """A frame controlled by ``track`` with the ball at (x, y), 10 frames/s."""
    return ControlFrame(frame, frame / 10, "controlled", (x, y), track, TEAMS[track])


def free(frame, x, y=34.0, state="loose"):
    return ControlFrame(frame, frame / 10, state, (x, y))


def unseen(frame):
    return ControlFrame(frame, frame / 10, "no_ball", None)


# Frame-level control evidence.


def test_nearest_player_per_team_at_the_closest_sample_in_time():
    samples = [
        BallSample(0, 0.0, (10, 10)),
        BallSample(5, 0.5, (50, 30)),  # Players are sampled at even frames only.
        BallSample(2, 0.2, None),
        BallSample(6, 0.6, (20, 20)),
    ]
    rows = [
        player(0, 1, 11, 10),
        player(0, 2, 10, 13),
        player(0, 3, 10, 10.5),
        player(0, 9, 10, 10.1),  # No team.
        player(4, 1, 50, 30),
        player(6, 1, 20, 20, t=0.9),  # Too far in time from the ball sample.
        CleanObservation(0, 0.0, 4, None, None),  # Rejected position.
    ]
    nearest, synced = nearest_players(samples, rows, TEAMS, 2, 0.1)
    assert synced == {0, 1}
    assert nearest[0]["team_a"].track_id == 1 and nearest[0]["team_a"].distance == 1
    assert nearest[0]["team_b"].distance == pytest.approx(0.5)
    assert nearest[0]["unassigned"].track_id == 9
    # Frame 5 rounds to player frame 4 (ties round to even), 0.1 s away.
    assert nearest[1]["team_a"].distance == 0
    assert 2 not in nearest and 3 not in nearest


def test_every_ball_sample_gets_exactly_one_control_state():
    samples = [
        BallSample(0, 0.0, None),
        BallSample(1, 0.1, (-5, 30), out_of_play=True),
        BallSample(2, 0.2, (10, 10)),
        BallSample(3, 0.3, (10, 10)),
        BallSample(4, 0.4, (10, 10)),
        BallSample(5, 0.5, (10, 10)),
        BallSample(6, 0.6, (10, 10)),
    ]
    nearest = {
        3: {"team_a": _near(5.0, 1)},
        4: {"team_a": _near(1.0, 1), "team_b": _near(1.2, 3)},
        5: {"team_a": _near(1.5, 1), "unassigned": _near(0.5, 9)},
        6: {"team_a": _near(0.4, 2), "team_b": _near(1.9, 3)},
    }
    frames = classify(samples, nearest, {3, 4, 5, 6}, RULES)
    assert [frame.state for frame in frames] == [
        "no_ball",
        "out_of_play",
        "unsynced",
        "loose",
        "contested",
        "unattributed",
        "controlled",
    ]
    assert (frames[6].track_id, frames[6].team) == (2, "team_a")
    assert frames[1].position == (-5, 30)  # Kept for shots.


def _near(distance, track):
    return Nearest(distance, track)


def test_invalid_event_parameters_are_rejected():
    with pytest.raises(ValueError):
        EventParameters(**{**RULES.__dict__, "control_radius_metres": 0})
    with pytest.raises(ValueError):
        EventParameters(**{**RULES.__dict__, "min_control_frames": 0})
    with pytest.raises(ValueError):
        EventParameters(**{**RULES.__dict__, "max_link_seconds": float("nan")})


# Spells and possession.


def test_spells_need_enough_frames_and_close_on_gaps_changes_and_restarts():
    frames = [
        held(0, 1, 10),
        held(1, 1, 11),
        unseen(2),  # A short gap keeps the spell.
        held(3, 1, 12),
        held(4, 2, 20),  # Another player: a new spell (too short, dropped).
        free(5, 21),
        held(6, 3, 30),
        held(7, 3, 31),
        free(8, 40, state="out_of_play"),  # Ball out: the spell ends.
        held(9, 3, 32),
        held(10, 3, 33),
        unseen(11),
        unseen(25),  # 1.5 s without control: the spell ends.
        held(26, 3, 34),
    ]
    spells = find_spells(frames, RULES)
    assert [
        (s.track_id, s.start.frame, s.end.frame, s.control_frames) for s in spells
    ] == [
        (1, 0, 3, 3),
        (3, 6, 7, 2),
        (3, 9, 10, 2),
    ]


def test_possession_follows_the_last_spell_until_a_change_restart_or_timeout():
    frames = [held(0, 1, 10), held(1, 1, 11)]
    frames += [free(i, 12 + i) for i in range(2, 5)]
    frames += [held(5, 3, 20), held(6, 3, 21)]
    frames += [free(7, 22, state="out_of_play")]
    frames += [held(8, 2, 30), held(9, 2, 31)]
    frames += [unseen(i) for i in range(10, 80)]  # Seven seconds unseen.
    spells = find_spells(frames, RULES)
    result = possession_time(frames, spells, RULES)
    assert result.control_seconds == pytest.approx({"team_a": 0.2, "team_b": 0.1})
    # team_a: 0.0-0.5 (next spell) and 0.8-5.9 (link limit); team_b: 0.5-0.7 (out).
    assert result.possession_seconds == pytest.approx({"team_a": 5.6, "team_b": 0.2})
    assert result.analysed_seconds == pytest.approx(7.9)
    assert result.attributed_seconds == pytest.approx(5.8)


def test_possession_without_frames_or_spells_is_zero():
    empty = possession_time([], [], RULES)
    assert empty.attributed_seconds == 0 and empty.analysed_seconds == 0
    frames = [free(0, 10), free(1, 11)]
    assert possession_time(frames, [], RULES).attributed_seconds == 0


# Passes and turnovers.


def test_links_become_passes_turnovers_or_nothing():
    frames = [
        held(0, 1, 10),
        held(1, 1, 10),
        free(2, 15),
        held(3, 2, 20),  # Teammate 10 m away: a pass.
        held(4, 2, 20),
        held(5, 1, 21),  # Teammate 1 m away: identity switch, not counted.
        held(6, 1, 21),
        held(7, 3, 22),  # Opponent: a turnover.
        held(8, 3, 22),
        free(9, 25, state="out_of_play"),
        held(10, 4, 26),  # After a restart: not linked.
        held(11, 4, 26),
        unseen(12),
        unseen(80),
        held(81, 1, 30),  # Too long after: not linked.
        held(82, 1, 30),
    ]
    spells = find_spells(frames, RULES)
    links = link_spells(frames, spells, RULES)
    assert [
        (link.kind, link.source.track_id, link.target.track_id) for link in links
    ] == [("pass", 1, 2), ("turnover", 1, 3)]
    assert links[0].distance_metres == 10
    assert links[0].ball_observed_share == 1.0


def test_observed_share_counts_frames_strictly_between_the_spells():
    frames = [held(0, 1, 10), unseen(1), free(2, 12), unseen(3), held(4, 2, 20)]
    times = [frame.timestamp for frame in frames]
    assert observed_share(frames, times, 0.0, 0.4) == pytest.approx(1 / 3)
    assert observed_share(frames, times, 0.0, 0.1) == 1.0


# Shots.


def shot_frames(speed_x, y_rate=0.0, start_x=80.0, receiver=None):
    """A team_a spell, then the ball moving at speed_x m/s along x."""
    frames = [held(0, 1, start_x), held(1, 1, start_x)]
    for step in range(1, 6):
        x = start_x + speed_x * step / 10
        y = 34 + y_rate * step / 10
        frames.append(free(1 + step, x, y))
    if receiver is not None:
        frames += [held(7, receiver, frames[-1].position[0]), held(8, receiver, 99)]
    return frames


def shots_for(frames):
    spells = find_spells(frames, RULES)
    links = link_spells(frames, spells, RULES)
    index = {spell: number for number, spell in enumerate(spells)}
    passers = {index[link.source] for link in links if link.kind == "pass"}
    return shot_candidates(frames, spells, passers, RULES, 105, 68)


def test_fast_ball_towards_the_goal_mouth_is_a_shot_candidate():
    (shot,) = shots_for(shot_frames(20))
    assert (shot.spell.track_id, shot.target_goal) == (1, "x_max")
    assert shot.speed_mps == pytest.approx(20)
    assert shot.goal_distance_metres == pytest.approx(25)
    assert shot.ball_observed_share == 1.0
    (back,) = shots_for(shot_frames(-20, start_x=20))
    assert back.target_goal == "x_min"


@pytest.mark.parametrize(
    "frames",
    [
        shot_frames(10),  # Too slow.
        shot_frames(20, y_rate=20),  # Heads wide of the posts.
        shot_frames(20, start_x=40),  # Released too far from goal.
        shot_frames(20, receiver=2),  # Received by a teammate: a pass.
    ],
)
def test_slow_wide_distant_or_received_balls_are_not_shots(frames):
    assert shots_for(frames) == []


def test_a_shot_blocked_by_an_opponent_is_also_a_turnover():
    frames = shot_frames(20, receiver=3)
    assert len(shots_for(frames)) == 1
    links = link_spells(frames, find_spells(frames, RULES), RULES)
    assert [link.kind for link in links] == ["turnover"]
