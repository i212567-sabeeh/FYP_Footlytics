"""Ball ground-point mapping: pitch statuses, the calibration horizon, and the
off-pitch and stationary candidate filters. Their place before the per-frame
limit is covered by test_ball_jobs.py."""

import math

import numpy as np
import pytest

from app.cv.ball_pipeline import (
    PitchFilter,
    StationaryFilter,
    StationarySpot,
    ground_point,
    map_ball,
)
from app.cv.ball_tracker import BallCandidate, BallFrame, BallObservation
from app.cv.homography import compute_homography, transform_point

# A perspective view: the far touchline (y = 10 px) is shorter than the near one.
IMAGE = [(20, 10), (44, 10), (60, 40), (4, 40)]
PITCH = [(0, 0), (105, 0), (105, 68), (0, 68)]
MATRIX = compute_homography(IMAGE, PITCH)


def image_of(x, y):
    return transform_point((x, y), np.linalg.inv(MATRIX))


def located(x, y, size=0.0, frame=0):
    return BallObservation(frame, frame / 25, "detected", x, y, 0.9, 0, size)


def missing(frame=0):
    return BallObservation(frame, frame / 25, "missing")


def test_ground_point_is_the_bottom_of_the_ball():
    assert ground_point(located(30, 20, size=4)) == (30, 22)


def test_located_balls_are_mapped_and_classified_missing_ones_skipped():
    corner = located(*image_of(0, 0))
    centre = located(*image_of(52.5, 34))
    just_out = located(*image_of(-0.5, 34))  # Within the 1 m tolerance.
    far_out = located(*image_of(-5, 34))
    result = map_ball(
        [corner, missing(1), centre, just_out, far_out], MATRIX, IMAGE, 105, 68, 1.0
    )
    assert result[1] is None
    assert (result[0].x, result[0].y) == pytest.approx((0, 0), abs=1e-6)
    assert result[0].status == "inside"
    assert result[2].status == "inside" and 0 < result[2].x < 105
    assert result[3].status == "near_boundary"
    assert result[4].status == "outside"


def test_points_beyond_the_horizon_have_no_pitch_position():
    # Far above the image: on the other side of the pitch plane's horizon, where
    # the homography would send the point behind the camera.
    result = map_ball(
        [located(32, -1000), located(32, 25)], MATRIX, IMAGE, 105, 68, 1.0
    )
    assert (result[0].x, result[0].y, result[0].status) == (None, None, "unmapped")
    assert result[1].status == "inside"


def test_only_missing_observations_map_to_nothing():
    assert map_ball([missing(0), missing(1)], MATRIX, IMAGE, 105, 68, 1.0) == [
        None,
        None,
    ]


def test_invalid_calibration_is_rejected():
    with pytest.raises(ValueError):
        map_ball([located(32, 25)], [[0, 0, 0]] * 3, IMAGE, 105, 68, 1.0)
    with pytest.raises(ValueError):  # Before any frame is decoded.
        PitchFilter([[0, 0, 0]] * 3, IMAGE, 105, 68, 2.0)


def candidate(x, y, size=0.0):
    return BallCandidate(x, y, 0.9, size)


def test_candidates_beyond_the_margin_or_the_horizon_are_dropped():
    inside = candidate(*image_of(52.5, 34))
    within = candidate(*image_of(-1.5, 34))  # Outside the lines, within 2 m.
    beyond = candidate(*image_of(-5, 34))  # A spare ball beside the pitch.
    horizon = candidate(32, -1000)  # No pitch position at all.
    pitch = PitchFilter(MATRIX, IMAGE, 105, 68, 2.0)
    assert pitch.keep([inside, beyond, within, horizon]) == [inside, within]
    assert pitch.keep([beyond]) == []
    assert pitch.keep([]) == []


def test_the_ground_point_decides_whether_a_candidate_stays():
    # Centred 3 m beyond the far touchline; the bottom of its box is 1.5 m beyond.
    centre_x, centre_y = image_of(52.5, -3)
    _, bottom_y = image_of(52.5, -1.5)
    tall = candidate(centre_x, centre_y, size=2 * (bottom_y - centre_y))
    assert PitchFilter(MATRIX, IMAGE, 105, 68, 2.0).keep([tall]) == [tall]
    assert PitchFilter(MATRIX, IMAGE, 105, 68, 1.0).keep([tall]) == []


# One sampled frame per second for 100 s; a fixed camera, as calibration needs.
SECONDS = [float(second) for second in range(100)]
STILL = (100.3, 50.2)  # An object lying in one place.


def frames_at(points_at):
    """One frame per second; points_at(t) gives that frame's candidate points."""
    return [
        BallFrame(index, t, tuple(candidate(x, y) for x, y in points_at(t)))
        for index, t in enumerate(SECONDS)
    ]


def moving(t):
    return 10 + 7 * t, 20.0  # The match ball in play.


def points(frames):
    return [[(item.x, item.y) for item in frame.candidates] for frame in frames]


def dropped(frames, seconds=60, radius_px=4, gap_seconds=10):
    _, spots = StationaryFilter(seconds, radius_px, gap_seconds).drop(frames)
    return sum(spot.candidates for spot in spots)


def test_objects_lying_still_are_dropped_and_the_moving_ball_kept():
    other = (400.0, 60.0)  # A second object, there for the first 70 s.
    frames = frames_at(lambda t: [STILL, moving(t), *([other] if t < 70 else [])])
    kept, spots = StationaryFilter(60, 4, 10).drop(frames)
    assert points(kept) == [[moving(t)] for t in SECONDS]
    assert [(frame.frame_number, frame.timestamp_seconds) for frame in kept] == [
        (index, t) for index, t in enumerate(SECONDS)
    ]
    assert spots == [
        StationarySpot(100.3, 50.2, 0.0, 99.0, 100),
        StationarySpot(400.0, 60.0, 0.0, 69.0, 70),
    ]


def test_a_ball_resting_for_a_set_piece_is_kept():
    # Still for 45 s, then played on: rests that short are left to the tracker.
    frames = frames_at(lambda t: [(200.0, 80.0)] if 20 <= t < 65 else [moving(t)])
    assert StationaryFilter(60, 4, 10).drop(frames) == (frames, [])


@pytest.mark.parametrize(("last", "expected"), [(79, 0), (80, 61)])
def test_a_spot_must_stay_occupied_for_the_whole_duration(last, expected):
    frames = frames_at(lambda t: [(200.0, 80.0)] if 20 <= t <= last else [])
    assert dropped(frames) == expected  # 59 s is kept, 60 s dropped.


def test_short_lapses_in_detection_do_not_end_a_stay_but_long_ones_do():
    # Seen every third second, as if players kept walking past: one 99 s stay.
    assert dropped(frames_at(lambda t: [STILL] if t % 3 == 0 else [])) == 34
    # Two 40 s stays 21 s apart: neither lasts a minute.
    split = frames_at(lambda t: [STILL] if t < 40 or t >= 60 else [])
    assert dropped(split) == 0
    assert dropped(split, gap_seconds=30) == 80


def test_jitter_across_a_grid_edge_stays_one_spot():
    # 3 px apart (within the 4 px radius), either side of the cell edge x = 100.
    frames = frames_at(lambda t: [(98.5, 50.0) if t % 2 else (101.5, 50.0)])
    kept, spots = StationaryFilter(60, 4, 10).drop(frames)
    assert points(kept) == [[] for _ in SECONDS]
    assert spots == [StationarySpot(100.0, 50.0, 0.0, 99.0, 100)]


def test_zero_seconds_turns_the_filter_off():
    frames = frames_at(lambda t: [STILL])
    assert StationaryFilter(0, 4, 10).drop(frames) == (frames, [])


@pytest.mark.parametrize(
    "values",
    [(-1, 4, 10), (60, 0, 10), (60, 4, 0), (math.nan, 4, 10), (60, math.inf, 10)],
)
def test_invalid_stationary_settings_are_rejected(values):
    with pytest.raises(ValueError):
        StationaryFilter(*values)
