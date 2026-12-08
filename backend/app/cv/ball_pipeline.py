"""Streaming ball sampling, the off-pitch candidate filter and pitch mapping,
invoked by the background worker.

Candidates are collected for every sampled frame first, because the tracker
chooses one ball path over the whole video. A candidate is a few numbers, so a
full match stays small in memory.
"""

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from numpy.typing import ArrayLike

from app.cv import homography
from app.cv.ball_detector import BaseBallDetector
from app.cv.ball_tracker import BallCandidate, BallFrame, BallObservation
from app.cv.detector import DetectionError
from app.cv.player_position import boundary_status
from app.cv.video import VideoFrames


@dataclass(frozen=True)
class BallSampling:
    frames: list[BallFrame]
    decoded_frames: int
    timestamp_fallback_frames: int
    off_pitch_candidates: int  # Dropped before the per-frame limit.


class PitchFilter:
    """Keeps ball candidates whose ground point lies on the calibrated pitch or
    within margin_metres of its lines.

    A ball beside the pitch (a spare ball, say) can be detected in every frame
    and, being steady and confident, would otherwise take a candidate place and
    win the whole path over the moving match ball. Candidates beyond the
    calibration's horizon have no pitch position and are dropped too.
    """

    def __init__(
        self,
        matrix: ArrayLike,
        image_points: Sequence[Sequence[float]],
        length_metres: float,
        width_metres: float,
        margin_metres: float,
    ):
        if not math.isfinite(margin_metres) or margin_metres < 0:
            raise ValueError("The pitch margin must be finite and non-negative")
        self.matrix = homography.validate_homography(matrix)
        self.image_points = image_points
        self.length_metres, self.width_metres = length_metres, width_metres
        self.margin_metres = margin_metres
        _pitch_side(np.empty((0, 2)), self.matrix, image_points)  # Fail early.

    def keep(self, candidates: Sequence[BallCandidate]) -> list[BallCandidate]:
        points = np.asarray(
            [ground_point(item) for item in candidates], dtype=np.float64
        ).reshape(-1, 2)
        usable, mapped = _pitch_side(points, self.matrix, self.image_points)
        statuses = iter(  # One per usable point, read in step with the mask.
            boundary_status(
                x, y, self.length_metres, self.width_metres, self.margin_metres
            )
            for x, y in mapped
        )
        return [
            item
            for item, ok in zip(candidates, usable, strict=True)
            if ok and next(statuses) != "outside"
        ]


def sample_ball_candidates(
    path: Path,
    detector: BaseBallDetector,
    *,
    stride: int,
    image_width: int,
    image_height: int,
    pitch: PitchFilter,
    limit: int,
    progress: Callable[[int, int | None], None],
) -> BallSampling:
    """Per sampled frame: every candidate, minus those off the pitch, then the
    `limit` most confident, so an object beside the pitch takes no place."""
    if stride < 1 or limit < 1:
        raise ValueError("Frame stride and candidate limit must be positive")
    sampled: list[BallFrame] = []
    estimated = dropped = 0
    with VideoFrames(path) as frames:
        for frame in frames:
            if frame.image.shape[:2] != (image_height, image_width):
                raise DetectionError(
                    "Video frame dimensions changed. Recalibrate the active source "
                    "before ball tracking."
                )
            if frame.number % stride == 0:
                found = detector.detect_all(frame.image)
                on_pitch = pitch.keep(found)
                dropped += len(found) - len(on_pitch)
                strongest = sorted(on_pitch, key=lambda item: -item.confidence)
                sampled.append(
                    BallFrame(
                        frame.number, frame.timestamp_seconds, tuple(strongest[:limit])
                    )
                )
                estimated += int(frame.timestamp_estimated)
            progress(frames.decoded_frames, frames.total_frames)
    return BallSampling(sampled, frames.decoded_frames, estimated, dropped)


@dataclass(frozen=True)
class PitchPoint:
    x: float | None
    y: float | None
    status: str


def ground_point(item: BallObservation | BallCandidate) -> tuple[float, float]:
    """The bottom of the ball's box: its contact point if it is on the ground."""
    assert item.x is not None and item.y is not None
    return item.x, item.y + (item.size or 0) / 2


def _pitch_side(
    points: np.ndarray, matrix: ArrayLike, image_points: Sequence[Sequence[float]]
) -> tuple[np.ndarray, list[tuple[float, float]]]:
    """Which image points have a pitch position, and those positions.

    A point on the far side of the calibration's horizon (the image line where
    the pitch plane vanishes) has no pitch position: the homography would send
    it behind the camera. Every calibrated pitch point lies on the near side,
    so the sign of their projective denominator defines it. Returns the mask
    and the pitch (x, y) of the points it keeps, in order.
    """
    matrix = homography.validate_homography(matrix)
    reference = np.column_stack(
        (np.asarray(image_points, dtype=np.float64), np.ones(len(image_points)))
    )
    sign = np.sign(np.median(reference @ matrix[2]))
    if sign == 0:
        raise ValueError("The calibration has no usable pitch side")
    homogeneous = np.column_stack((points, np.ones(len(points))))
    # The same near-horizon tolerance that transform_points enforces.
    tolerance = np.maximum(
        np.finfo(np.float32).eps,
        1e-10 * np.linalg.norm(matrix[2]) * np.linalg.norm(homogeneous, axis=1),
    )
    usable = (homogeneous @ matrix[2]) * sign > tolerance
    mapped = homography.transform_points(points[usable], matrix) if usable.any() else []
    return usable, mapped


def map_ball(
    observations: Sequence[BallObservation],
    matrix: ArrayLike,
    image_points: Sequence[Sequence[float]],
    length_metres: float,
    width_metres: float,
    tolerance_metres: float,
) -> list[PitchPoint | None]:
    """Pitch positions for located observations; None for missing ones.

    Located points beyond the calibration's horizon are "unmapped".
    """
    located = [index for index, item in enumerate(observations) if item.x is not None]
    points = np.asarray(
        [ground_point(observations[index]) for index in located], dtype=np.float64
    ).reshape(-1, 2)
    usable, mapped = _pitch_side(points, matrix, image_points)
    positions = iter(mapped)
    result: list[PitchPoint | None] = [None] * len(observations)
    for index, ok in zip(located, usable, strict=True):
        if not ok:
            result[index] = PitchPoint(None, None, "unmapped")
            continue
        x, y = next(positions)
        result[index] = PitchPoint(
            x, y, boundary_status(x, y, length_metres, width_metres, tolerance_metres)
        )
    return result
