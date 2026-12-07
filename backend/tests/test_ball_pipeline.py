"""Ball ground-point mapping: pitch statuses and the calibration horizon."""

import numpy as np
import pytest

from app.cv.ball_pipeline import ground_point, map_ball
from app.cv.ball_tracker import BallObservation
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
