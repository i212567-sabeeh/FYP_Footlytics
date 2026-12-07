"""Ball path selection on explicit synthetic candidates: no model or video."""

import pytest

from app.cv.ball_tracker import (
    BallCandidate,
    BallFrame,
    BallTrackParameters,
    track_ball,
)

FPS = 25.0
PARAMETERS = BallTrackParameters(
    max_speed_px_per_second=1000.0,
    jitter_px=10.0,
    max_gap_seconds=0.5,
    restart_penalty=1.5,
    min_segment_detections=3,
)


def frames(*candidates_per_frame):
    """One BallFrame per argument; each argument lists (x, y, confidence)."""
    return [
        BallFrame(
            frame_number=number,
            timestamp_seconds=number / FPS,
            candidates=tuple(BallCandidate(x, y, c) for x, y, c in candidates),
        )
        for number, candidates in enumerate(candidates_per_frame)
    ]


def states(track):
    return [item.state for item in track]


def test_a_steadily_moving_ball_is_followed_in_every_frame():
    track = track_ball(
        frames(*[[(100 + 8 * k, 200, 0.6)] for k in range(10)]), PARAMETERS
    )
    assert states(track) == ["detected"] * 10
    assert [item.x for item in track] == [100 + 8 * k for k in range(10)]
    assert {item.segment for item in track} == {0}


def test_one_observation_per_input_frame_in_order():
    source = frames(*[[(100 + 8 * k, 200, 0.6)] for k in range(5)], [], [])
    track = track_ball(source, PARAMETERS)
    assert [item.frame_number for item in track] == [f.frame_number for f in source]
    assert [item.timestamp_seconds for item in track] == [
        f.timestamp_seconds for f in source
    ]


def test_a_distant_false_detection_does_not_pull_the_track_away():
    candidates = [[(100 + 8 * k, 200, 0.6)] for k in range(8)]
    candidates[4] = candidates[4] + [(1500, 50, 0.4)]
    track = track_ball(frames(*candidates), PARAMETERS)
    assert states(track) == ["detected"] * 8
    assert track[4].x == 132


def test_continuity_beats_a_single_stronger_false_detection():
    candidates = [[(100 + 8 * k, 200, 0.3)] for k in range(8)]
    candidates[4] = [(132, 200, 0.3), (900, 600, 0.9)]
    track = track_ball(frames(*candidates), PARAMETERS)
    assert (track[4].x, track[4].y, track[4].confidence) == (132, 200, 0.3)


def test_a_short_gap_is_interpolated_along_the_straight_line():
    candidates = [[(100 + 10 * k, 200, 0.6)] for k in range(8)]
    candidates[3] = candidates[4] = []
    track = track_ball(frames(*candidates), PARAMETERS)
    assert states(track) == ["detected"] * 3 + ["interpolated"] * 2 + ["detected"] * 3
    assert (track[3].y, track[3].confidence) == (200, None)
    assert (track[3].x, track[4].x) == (pytest.approx(130), pytest.approx(140))
    assert {item.segment for item in track} == {0}


def test_box_sizes_are_kept_and_interpolated():
    source = [
        BallFrame(k, k / FPS, (BallCandidate(100 + 10 * k, 200, 0.6, 10 + 2 * k),))
        for k in range(6)
    ]
    source[2] = BallFrame(2, 2 / FPS, ())
    track = track_ball(source, PARAMETERS)
    assert [item.size for item in track] == pytest.approx([10, 12, 14, 16, 18, 20])
    assert track[2].state == "interpolated"


def test_a_gap_longer_than_the_limit_is_left_missing():
    moving = [[(100 + 10 * k, 200, 0.6)] for k in range(5)]
    later = [[(600 + 10 * k, 200, 0.6)] for k in range(5)]
    track = track_ball(frames(*moving, *[[]] * 15, *later), PARAMETERS)
    assert states(track) == ["detected"] * 5 + ["missing"] * 15 + ["detected"] * 5
    assert all(item.x is None and item.segment is None for item in track[5:20])
    assert [track[0].segment, track[20].segment] == [0, 1]


def test_an_impossible_jump_is_not_linked_or_interpolated():
    near = [[(100 + 5 * k, 200, 0.6)] for k in range(4)]
    far = [[(1800 + 5 * k, 900, 0.6)] for k in range(4)]
    track = track_ball(frames(*near, [], *far), PARAMETERS)
    assert states(track) == ["detected"] * 4 + ["missing"] + ["detected"] * 4
    assert track[3].segment != track[5].segment


def test_an_isolated_short_burst_is_dropped():
    burst = [[(700, 300, 0.9)], [(704, 300, 0.9)]]
    track = track_ball(frames([], [], *burst, [], []), PARAMETERS)
    assert states(track) == ["missing"] * 6
    assert all(item.confidence is None for item in track)


def test_frames_without_candidates_are_reported_missing():
    assert states(track_ball(frames([], [], []), PARAMETERS)) == ["missing"] * 3
    assert track_ball([], PARAMETERS) == []


def test_timestamps_must_increase():
    source = frames([(1, 1, 0.5)], [(2, 2, 0.5)])
    source[1] = BallFrame(1, source[0].timestamp_seconds, source[1].candidates)
    with pytest.raises(ValueError, match="increase"):
        track_ball(source, PARAMETERS)


@pytest.mark.parametrize(
    "field,value",
    [
        ("max_speed_px_per_second", 0),
        ("jitter_px", -1),
        ("max_gap_seconds", 0),
        ("restart_penalty", -0.1),
        ("min_segment_detections", 0),
    ],
)
def test_parameters_are_validated(field, value):
    values = {**PARAMETERS.__dict__, field: value}
    with pytest.raises(ValueError):
        BallTrackParameters(**values)
