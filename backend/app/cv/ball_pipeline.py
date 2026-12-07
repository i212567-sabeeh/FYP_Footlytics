"""Streaming ball sampling and pitch mapping, invoked by the background worker.

Candidates are collected for every sampled frame first, because the tracker
chooses one ball path over the whole video. A candidate is a few numbers, so a
full match stays small in memory.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from numpy.typing import ArrayLike

from app.cv import homography
from app.cv.ball_detector import BaseBallDetector
from app.cv.ball_tracker import BallFrame, BallObservation
from app.cv.detector import DetectionError
from app.cv.player_position import boundary_status
from app.cv.video import VideoFrames


@dataclass(frozen=True)
class BallSampling:
    frames: list[BallFrame]
    decoded_frames: int
    timestamp_fallback_frames: int


def sample_ball_candidates(
    path: Path,
    detector: BaseBallDetector,
    *,
    stride: int,
    image_width: int,
    image_height: int,
    progress: Callable[[int, int | None], None],
) -> BallSampling:
    if stride < 1:
        raise ValueError("Frame stride must be positive")
    sampled: list[BallFrame] = []
    estimated = 0
    with VideoFrames(path) as frames:
        for frame in frames:
            if frame.image.shape[:2] != (image_height, image_width):
                raise DetectionError(
                    "Video frame dimensions changed. Recalibrate the active source "
                    "before ball tracking."
                )
            if frame.number % stride == 0:
                candidates = tuple(detector.detect(frame.image))
                sampled.append(
                    BallFrame(frame.number, frame.timestamp_seconds, candidates)
                )
                estimated += int(frame.timestamp_estimated)
            progress(frames.decoded_frames, frames.total_frames)
    return BallSampling(sampled, frames.decoded_frames, estimated)


@dataclass(frozen=True)
class PitchPoint:
    x: float | None
    y: float | None
    status: str


def ground_point(observation: BallObservation) -> tuple[float, float]:
    """The bottom of the ball's box: its contact point if it is on the ground."""
    assert observation.x is not None and observation.y is not None
    return observation.x, observation.y + (observation.size or 0) / 2


def map_ball(
    observations: Sequence[BallObservation],
    matrix: ArrayLike,
    image_points: Sequence[Sequence[float]],
    length_metres: float,
    width_metres: float,
    tolerance_metres: float,
) -> list[PitchPoint | None]:
    """Pitch positions for located observations; None for missing ones.

    A point on the far side of the calibration's horizon (the image line where
    the pitch plane vanishes) has no pitch position: the homography would send
    it behind the camera. Every calibrated pitch point lies on the near side,
    so the sign of their projective denominator defines it.
    """
    matrix = homography.validate_homography(matrix)
    reference = np.column_stack(
        (np.asarray(image_points, dtype=np.float64), np.ones(len(image_points)))
    )
    sign = np.sign(np.median(reference @ matrix[2]))
    if sign == 0:
        raise ValueError("The calibration has no usable pitch side")
    located = [index for index, item in enumerate(observations) if item.x is not None]
    points = np.asarray(
        [ground_point(observations[index]) for index in located], dtype=np.float64
    ).reshape(-1, 2)
    homogeneous = np.column_stack((points, np.ones(len(points))))
    # The same near-horizon tolerance that transform_points enforces.
    tolerance = np.maximum(
        np.finfo(np.float32).eps,
        1e-10 * np.linalg.norm(matrix[2]) * np.linalg.norm(homogeneous, axis=1),
    )
    usable = (homogeneous @ matrix[2]) * sign > tolerance
    mapped = iter(
        homography.transform_points(points[usable], matrix) if usable.any() else []
    )
    result: list[PitchPoint | None] = [None] * len(observations)
    for index, ok in zip(located, usable, strict=True):
        if not ok:
            result[index] = PitchPoint(None, None, "unmapped")
            continue
        x, y = next(mapped)
        result[index] = PitchPoint(
            x, y, boundary_status(x, y, length_metres, width_metres, tolerance_metres)
        )
    return result
