"""Streaming ball sampling, the off-pitch and stationary candidate filters and
pitch mapping, invoked by the background worker.

Candidates are collected for every sampled frame first, because the tracker
chooses one ball path over the whole video and the stationary filter judges a
spot over the whole video too. A candidate is a few numbers, and the live
panorama had about 1.4 on the pitch per sampled frame, so a full match stays
small in memory.
"""

import math
import statistics
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass, replace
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
class StationarySpot:
    """Where the stationary filter dropped candidates: their median image
    position, the first and last time one was dropped there, and how many."""

    pixel_x: float
    pixel_y: float
    first_seconds: float
    last_seconds: float
    candidates: int


@dataclass(frozen=True)
class BallSampling:
    frames: list[BallFrame]
    decoded_frames: int
    timestamp_fallback_frames: int
    # Both dropped before the per-frame limit.
    off_pitch_candidates: int
    stationary_spots: list[StationarySpot]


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


Cell = tuple[int, int]


class StationaryFilter:
    """Drops ball candidates at a spot where candidates keep appearing for at
    least `seconds`.

    With a fixed camera, as calibration requires, an object lying still on or
    near the pitch (a spare ball, a bottle, a marker) stays on the same pixels
    and can be detected in frame after frame. Steady and confident, it would win
    the path over the moving match ball, as an object 1.3 m beyond the touchline
    did on a live panorama. The match ball rests at set pieces too, but rarely
    for a minute, and while it rests it is out of play.

    Positions are grouped on a grid of `radius_px` cells, and a candidate's spot
    is its cell and the eight around it: candidates less than `radius_px` apart
    in x and in y always share a spot, and some up to twice that apart do. A
    stay is a run of sampled frames with a candidate at the spot, in which
    detection may lapse for up to `gap_seconds` (a player walking past). The
    candidates of a stay lasting at least `seconds`, first to last, are dropped.
    0 seconds turns the filter off.
    """

    def __init__(self, seconds: float, radius_px: float, gap_seconds: float):
        values = (seconds, radius_px, gap_seconds)
        if not all(math.isfinite(value) for value in values) or (
            seconds < 0 or radius_px <= 0 or gap_seconds <= 0
        ):
            raise ValueError(
                "The stationary filter needs a finite non-negative duration and a "
                "positive radius and gap"
            )
        self.seconds, self.radius_px, self.gap_seconds = values

    def drop(
        self, frames: Sequence[BallFrame]
    ) -> tuple[list[BallFrame], list[StationarySpot]]:
        """The frames without stationary candidates, and the spots those were
        at, most candidates first."""
        if not self.seconds:
            return list(frames), []
        seen: dict[Cell, set[int]] = {}  # Frame indices with a candidate there.
        for index, frame in enumerate(frames):
            for item in frame.candidates:
                seen.setdefault(self._cell(item), set()).add(index)
        stays: dict[Cell, list[tuple[int, int]]] = {}
        for x, y in seen:
            occupied = sorted(
                set().union(
                    *(
                        seen.get((x + dx, y + dy), ())
                        for dx in (-1, 0, 1)
                        for dy in (-1, 0, 1)
                    )
                )
            )
            long = [
                (first, last)
                for first, last in self._stays(occupied, frames)
                if frames[last].timestamp_seconds - frames[first].timestamp_seconds
                >= self.seconds
            ]
            if long:
                stays[(x, y)] = long
        if not stays:
            return list(frames), []
        kept: list[BallFrame] = []
        dropped: dict[Cell, list[tuple[BallCandidate, float]]] = {}
        for index, frame in enumerate(frames):
            moving = []
            for item in frame.candidates:
                cell = self._cell(item)
                # A candidate's own frame is in exactly one stay of its spot.
                if any(first <= index <= last for first, last in stays.get(cell, ())):
                    dropped.setdefault(cell, []).append((item, frame.timestamp_seconds))
                else:
                    moving.append(item)
            kept.append(
                frame
                if len(moving) == len(frame.candidates)
                else replace(frame, candidates=tuple(moving))
            )
        return kept, _spots(dropped)

    def _cell(self, item: BallCandidate) -> Cell:
        return math.floor(item.x / self.radius_px), math.floor(item.y / self.radius_px)

    def _stays(
        self, occupied: list[int], frames: Sequence[BallFrame]
    ) -> Iterator[tuple[int, int]]:
        """(first, last) frame index of each run, split where detection lapses
        for longer than the gap."""
        first = previous = occupied[0]
        for index in occupied[1:]:
            lapse = frames[index].timestamp_seconds - frames[previous].timestamp_seconds
            if lapse > self.gap_seconds:
                yield first, previous
                first = index
            previous = index
        yield first, previous


def _spots(
    dropped: dict[Cell, list[tuple[BallCandidate, float]]],
) -> list[StationarySpot]:
    """Dropped candidates in touching cells form one spot: an object whose
    position jitters across a cell edge is reported once."""
    spots, done = [], set()
    for start in dropped:
        if start in done:
            continue
        group: list[tuple[BallCandidate, float]] = []
        done.add(start)
        pending = [start]
        while pending:
            x, y = pending.pop()
            group.extend(dropped[(x, y)])
            for near in ((x + dx, y + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)):
                if near in dropped and near not in done:
                    done.add(near)
                    pending.append(near)
        times = [t for _, t in group]
        spots.append(
            StationarySpot(
                round(statistics.median(item.x for item, _ in group), 1),
                round(statistics.median(item.y for item, _ in group), 1),
                min(times),
                max(times),
                len(group),
            )
        )
    return sorted(spots, key=lambda spot: (-spot.candidates, spot.first_seconds))


def sample_ball_candidates(
    path: Path,
    detector: BaseBallDetector,
    *,
    stride: int,
    image_width: int,
    image_height: int,
    pitch: PitchFilter,
    stationary: StationaryFilter,
    limit: int,
    progress: Callable[[int, int | None], None],
) -> BallSampling:
    """Per sampled frame, every candidate minus those off the pitch; then, over
    the whole video, minus those at a spot where something stayed still; then
    each frame's `limit` most confident. Neither kind of object takes a place."""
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
                sampled.append(
                    BallFrame(frame.number, frame.timestamp_seconds, tuple(on_pitch))
                )
                estimated += int(frame.timestamp_estimated)
            progress(frames.decoded_frames, frames.total_frames)
    moving, spots = stationary.drop(sampled)
    strongest = [
        replace(
            frame,
            candidates=tuple(
                sorted(frame.candidates, key=lambda item: -item.confidence)[:limit]
            ),
        )
        for frame in moving
    ]
    return BallSampling(strongest, frames.decoded_frames, estimated, dropped, spots)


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
