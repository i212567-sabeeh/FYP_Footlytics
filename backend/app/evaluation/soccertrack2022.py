"""Readers, timing and reference geometry for the original SoccerTrack (2022).

Kaggle ``atomscott/soccertrack``: clips of a fixed wide-view camera (rectified
panorama), drone (top-view) boxes, 10 Hz GNSS, and 65 pitch keypoints per
source. Box and GNSS CSVs share a three-row header (TeamID / PlayerID /
attribute) indexed by frame or by clock time. Identities are (team, player)
strings; the ball is not a player.

Measured release facts (docs/SOCCERTRACK_2022_VALIDATION.md):

* The wide-view clips are 750-frame pieces cut and tagged as 25 fps, but the
  footage is the camera's 30 fps: the clip labelled L starts at capture frame
  25 L, i.e. at 25 L / 30 seconds.
* GNSS player p is wide-view/drone player (p + 2) mod 11 of the same team.

GNSS preprocessing is deliberately minimal and fixed in advance: duplicate
timestamps are averaged, single missing samples are interpolated, longer gaps
split the series, steps faster than the production plausibility limit are
removed, and positions are smoothed by a centred moving average.
"""

import ast
import csv
import json
import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np

from app.evaluation.production_kpi import MovementWindow, match_events, window_pairs

Identity = tuple[str, str]
Box = tuple[float, float, float, float]  # left, top, width, height
Series = tuple[np.ndarray, np.ndarray]  # times (s), points (n x 2)
BALL_TEAM = "BALL"
EARTH_METRES_PER_DEGREE = 111_320.0
WIDE_TAGGED_FPS = 25.0  # container rate and clip naming of the wide-view files
CAPTURE_FPS = 30.0  # wide-view and drone capture rate (paper, Table 2)
PLAYERS_PER_TEAM = 11


def wide_time(label_start: int, frame: int) -> float:
    """Capture time (s) of 1-based ``frame`` of the wide-view clip labelled
    ``label_start``: the clip starts at capture frame 25 * label_start."""
    return (label_start * WIDE_TAGGED_FPS + frame - 1) / CAPTURE_FPS


def drone_time(label_start: int, frame: int) -> float:
    """Label time (s) of 1-based ``frame`` of the drone clip ``label_start``."""
    return label_start + (frame - 1) / CAPTURE_FPS


def gnss_identity(identity: Identity) -> Identity:
    """The wide-view/drone identity of a GNSS identity (measured relabelling)."""
    team, player = identity
    return team, str((int(player) + 2) % PLAYERS_PER_TEAM)


@dataclass(frozen=True)
class TimeModel:
    """Wide-view capture time -> drone label time and GNSS time.

    drone = wide + wide_offset + wide_drift * (wide - reference_time);
    gnss = drone - gnss_offset.
    """

    wide_offset: float
    wide_drift: float
    gnss_offset: float
    reference_time: float = 300.0

    def drone(self, wide: float | np.ndarray) -> np.ndarray:
        wide = np.asarray(wide, dtype=float)
        return wide + self.wide_offset + self.wide_drift * (wide - self.reference_time)

    def gnss(self, wide: float | np.ndarray) -> np.ndarray:
        return self.drone(wide) - self.gnss_offset

    def wide_from_drone(self, drone: float | np.ndarray) -> np.ndarray:
        drone = np.asarray(drone, dtype=float)
        return (drone - self.wide_offset + self.wide_drift * self.reference_time) / (
            1 + self.wide_drift
        )

    def wide_from_gnss(self, gnss: float | np.ndarray) -> np.ndarray:
        return self.wide_from_drone(np.asarray(gnss, dtype=float) + self.gnss_offset)


def _header(rows: list[list[str]]) -> list[tuple[str, str, str]]:
    teams, players, attributes = rows[0][1:], rows[1][1:], rows[2][1:]
    return list(zip(teams, players, attributes, strict=True))


def read_boxes(path: Path) -> dict[int, dict[Identity, Box]]:
    """Frame number -> identity -> (left, top, width, height); ball excluded,
    incomplete boxes skipped."""
    with path.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.reader(stream))
    columns = _header(rows)
    frames: dict[int, dict[Identity, Box]] = {}
    for row in rows[3:]:
        if not row or not row[0] or not row[0].replace(".", "", 1).isdigit():
            continue
        values: dict[Identity, dict[str, float]] = defaultdict(dict)
        for (team, player, attribute), cell in zip(columns, row[1:], strict=True):
            if team == BALL_TEAM or cell in ("", "nan", "NaN"):
                continue
            values[(team, player)][attribute] = float(cell)
        frames[int(float(row[0]))] = {
            identity: (v["bb_left"], v["bb_top"], v["bb_width"], v["bb_height"])
            for identity, v in values.items()
            if {"bb_left", "bb_top", "bb_width", "bb_height"} <= set(v)
        }
    return frames


def clock_seconds(text: str) -> float:
    """'13:45:18.100000' or '13:45:18' -> seconds since midnight."""
    value = datetime.strptime(text if "." in text else text + ".0", "%H:%M:%S.%f")
    return (
        value.hour * 3600 + value.minute * 60 + value.second + value.microsecond / 1e6
    )


def read_gnss(path: Path) -> list[tuple[float, dict[Identity, tuple[float, float]]]]:
    """Rows of (clock seconds, identity -> (lat, lon)) in file order."""
    with path.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.reader(stream))
    columns = _header(rows)
    samples = []
    for row in rows[3:]:
        if not row or not row[0] or row[0] == "Time":
            continue
        values: dict[Identity, dict[str, float]] = defaultdict(dict)
        for (team, player, attribute), cell in zip(columns, row[1:], strict=True):
            if cell not in ("", "nan", "NaN"):
                values[(team, player)][attribute] = float(cell)
        samples.append(
            (
                clock_seconds(row[0]),
                {i: (v["Lat"], v["Lon"]) for i, v in values.items() if len(v) == 2},
            )
        )
    return samples


def read_keypoints(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """(pitch points in metres, source points) in file order."""
    data = json.loads(path.read_text(encoding="utf-8"))
    pitch = np.array([ast.literal_eval(key) for key in data], dtype=float)
    source = np.array(list(data.values()), dtype=float)
    return pitch, source


def local_metres(
    lat: np.ndarray, lon: np.ndarray, origin: tuple[float, float]
) -> np.ndarray:
    """Equirectangular east/north metres around ``origin`` (lat, lon)."""
    lat0, lon0 = origin
    east = (
        (np.asarray(lon) - lon0)
        * EARTH_METRES_PER_DEGREE
        * math.cos(math.radians(lat0))
    )
    north = (np.asarray(lat) - lat0) * EARTH_METRES_PER_DEGREE
    return np.column_stack([east, north])


def fit_homography(source: np.ndarray, target: np.ndarray) -> np.ndarray:
    """Least-squares homography over all points (no outlier rejection)."""
    import cv2

    matrix, _ = cv2.findHomography(
        np.asarray(source, dtype=np.float64), np.asarray(target, dtype=np.float64), 0
    )
    if matrix is None:
        raise ValueError("Homography could not be fitted")
    return matrix


def apply_homography(matrix: np.ndarray, points: np.ndarray) -> np.ndarray:
    points = np.asarray(points, dtype=float).reshape(-1, 2)
    homogeneous = np.column_stack([points, np.ones(len(points))]) @ matrix.T
    return homogeneous[:, :2] / homogeneous[:, 2:3]


def leave_one_out_errors(source: np.ndarray, target: np.ndarray) -> np.ndarray:
    """Error of each point when the homography is fitted to all the others."""
    errors = []
    for index in range(len(source)):
        keep = np.arange(len(source)) != index
        matrix = fit_homography(source[keep], target[keep])
        predicted = apply_homography(matrix, source[index : index + 1])[0]
        errors.append(float(np.hypot(*(predicted - target[index]))))
    return np.array(errors)


def scale_box(box: Box, scale_x: float, scale_y: float) -> Box:
    left, top, width, height = box
    return left * scale_x, top * scale_y, width * scale_x, height * scale_y


def foot(box: Box) -> tuple[float, float]:
    left, top, width, height = box
    return left + width / 2, top + height


def centre(box: Box) -> tuple[float, float]:
    left, top, width, height = box
    return left + width / 2, top + height / 2


def regularise(
    times: Sequence[float], points: np.ndarray, step: float = 0.1
) -> tuple[np.ndarray, np.ndarray]:
    """Uniform series on a ``step`` grid: duplicate timestamps averaged, single
    missing samples linearly interpolated, longer gaps left as NaN."""
    times = np.asarray(times, dtype=float)
    points = np.asarray(points, dtype=float).reshape(-1, 2)
    if len(times) == 0:
        return np.empty(0), np.empty((0, 2))
    ticks = np.round((times - times[0]) / step).astype(int)
    sums = defaultdict(lambda: np.zeros(2))
    counts: dict[int, int] = defaultdict(int)
    for tick, point in zip(ticks, points, strict=True):
        if np.isfinite(point).all():
            sums[tick] = sums[tick] + point
            counts[tick] += 1
    grid = np.arange(ticks.max() + 1)
    values = np.full((len(grid), 2), np.nan)
    for tick, count in counts.items():
        values[tick] = sums[tick] / count
    missing = ~np.isfinite(values[:, 0])
    for index in np.flatnonzero(missing):
        if (
            0 < index < len(grid) - 1
            and not missing[index - 1]
            and not missing[index + 1]
        ):
            values[index] = (values[index - 1] + values[index + 1]) / 2
    return times[0] + grid * step, values


def reject_implausible(values: np.ndarray, step: float, max_speed: float) -> np.ndarray:
    """NaN for samples reached by a step faster than ``max_speed`` from the
    previous valid sample (isolated spikes); the next sample is kept if it is
    plausible from the last valid one."""
    values = np.array(values, dtype=float, copy=True)
    last = None
    for index in range(len(values)):
        if not np.isfinite(values[index]).all():
            last = None
            continue
        if last is not None:
            gap = (index - last) * step
            if np.hypot(*(values[index] - values[last])) / gap > max_speed:
                values[index] = np.nan
                continue
        last = index
    return values


def moving_average(values: np.ndarray, window: int) -> np.ndarray:
    """Centred moving average over ``window`` (odd) samples; NaN where the full
    window is not available inside a finite run."""
    if window % 2 == 0 or window < 1:
        raise ValueError("Use an odd, positive window")
    values = np.asarray(values, dtype=float)
    half, result = window // 2, np.full_like(values, np.nan)
    finite = np.isfinite(values).all(axis=1)
    for index in range(half, len(values) - half):
        span = slice(index - half, index + half + 1)
        if finite[span].all():
            result[index] = values[span].mean(axis=0)
    return result


def preprocess_gnss(
    times: Sequence[float],
    points: np.ndarray,
    step: float,
    max_speed: float,
    window: int,
) -> Series:
    """The fixed GNSS chain: regularise (duplicates averaged, single missing
    samples interpolated), remove implausible steps, centred moving average."""
    grid, values = regularise(times, points, step)
    return grid, moving_average(reject_implausible(values, step, max_speed), window)


def interpolate_series(
    times: np.ndarray, points: np.ndarray, query: np.ndarray, max_gap: float
) -> np.ndarray:
    """Linear interpolation at ``query`` times between the two bracketing
    samples, NaN when either is not finite, they are more than ``max_gap``
    seconds apart, or the query lies outside the series."""
    times = np.asarray(times, dtype=float)
    points = np.asarray(points, dtype=float).reshape(-1, 2)
    query = np.atleast_1d(np.asarray(query, dtype=float))
    out = np.full((len(query), 2), np.nan)
    if len(times) == 0:
        return out
    upper = np.clip(np.searchsorted(times, query, side="left"), 0, len(times) - 1)
    exact = np.isclose(times[upper], query, rtol=0, atol=1e-9)
    lower = np.where(exact, upper, np.maximum(upper - 1, 0))
    inside = (query >= times[0] - 1e-9) & (query <= times[-1] + 1e-9)
    usable = (
        inside
        & np.isfinite(points[lower]).all(axis=1)
        & np.isfinite(points[upper]).all(axis=1)
        & (times[upper] - times[lower] <= max_gap + 1e-9)
    )
    span = times[upper] - times[lower]
    weight = np.divide(
        query - times[lower], span, out=np.zeros(len(query)), where=span > 0
    )[:, None]
    values = points[lower] + weight * (points[upper] - points[lower])
    out[usable] = values[usable]
    return out


def velocity_offset(
    source: Mapping[Identity, Series],
    target: Mapping[Identity, Series],
    window: tuple[float, float],
    offsets: np.ndarray,
    *,
    lag: float = 1.0,
    step: float = 0.2,
    min_speed: float = 1.0,
    max_gap: float = 0.5,
) -> tuple[float, float]:
    """Time offset o such that source time t matches target time t + o.

    Compares ``lag``-second displacement vectors of the same identities (moving
    faster than ``min_speed``), so a constant position bias between the sources
    does not matter. Returns the offset minimising the mean vector difference,
    refined by a parabola through the grid minimum, and that mean (metres).
    """
    offsets = np.asarray(offsets, dtype=float)
    query = np.arange(window[0], window[1], step)
    scores = []
    for offset in offsets:
        errors = []
        for identity, (times, points) in source.items():
            if identity not in target:
                continue
            a0 = interpolate_series(times, points, query, max_gap)
            a1 = interpolate_series(times, points, query + lag, max_gap)
            b0 = interpolate_series(*target[identity], query + offset, max_gap)
            b1 = interpolate_series(*target[identity], query + offset + lag, max_gap)
            va, vb = a1 - a0, b1 - b0
            keep = (
                np.isfinite(va).all(axis=1)
                & np.isfinite(vb).all(axis=1)
                & (np.hypot(*va.T) > min_speed * lag)
            )
            errors.append(np.hypot(*(va[keep] - vb[keep]).T))
        values = np.concatenate(errors) if errors else np.empty(0)
        scores.append(float(values.mean()) if values.size else np.inf)
    scores = np.array(scores)
    if not np.isfinite(scores).any():
        raise ValueError("No overlapping movement to align")
    best = int(np.argmin(scores))
    refined = float(offsets[best])
    if 0 < best < len(offsets) - 1 and np.isfinite(scores[best - 1 : best + 2]).all():
        low, middle, high = scores[best - 1 : best + 2]
        curvature = low - 2 * middle + high
        if curvature > 0:
            refined += 0.5 * (offsets[1] - offsets[0]) * (low - high) / curvature
    return refined, float(scores[best])


def pair_events(
    predicted: Sequence[tuple[int | None, int, int]],
    reference: Sequence[tuple[int, int, int]],
    tolerance: int,
) -> list[tuple[int, int]]:
    """(predicted index, reference index) pairs of ``match_events`` after
    widening each reference event by ``tolerance`` frames on both sides: same
    identity, overlapping intervals, one-to-one, larger overlaps first."""
    if tolerance < 0:
        raise ValueError("The tolerance must be non-negative")
    candidates = []
    for i, (identity, first, last) in enumerate(predicted):
        if identity is None:
            continue
        for j, (other, start, end) in enumerate(reference):
            overlap = min(last, end + tolerance) - max(first, start - tolerance)
            if other == identity and overlap > 0:
                candidates.append((overlap, i, j))
    pairs, used_predicted, used_reference = [], set(), set()
    for _, i, j in sorted(candidates, key=lambda c: (-c[0], c[1], c[2])):
        if i not in used_predicted and j not in used_reference:
            used_predicted.add(i)
            used_reference.add(j)
            pairs.append((i, j))
    return pairs


def match_events_with_tolerance(
    predicted: Sequence[tuple[int | None, int, int]],
    reference: Sequence[tuple[int, int, int]],
    tolerance: int,
) -> dict:
    """``match_events`` after widening each reference event by ``tolerance``
    frames on both sides (same identity, overlapping intervals, one-to-one)."""
    if tolerance < 0:
        raise ValueError("The tolerance must be non-negative")
    widened = [(i, first - tolerance, last + tolerance) for i, first, last in reference]
    return match_events(predicted, widened)


def movement_windows(
    identity: int, times: np.ndarray, points: np.ndarray, minimum: float
) -> list[list[MovementWindow]]:
    """Production movement windows (``window_pairs``) over each run of finite,
    consecutive samples; frames are the sample indices."""
    finite = np.isfinite(np.asarray(points, dtype=float)).all(axis=1)
    runs, start = [], None
    for index, ok in enumerate([*finite, False]):
        if ok and start is None:
            start = index
        elif not ok and start is not None:
            runs.append(range(start, index))
            start = None
    result = []
    for run in runs:
        stamps = [float(times[i]) for i in run]
        windows = [
            MovementWindow(
                identity,
                run[a],
                run[b],
                stamps[a],
                stamps[b],
                float(math.dist(points[run[a]], points[run[b]])),
            )
            for a, b in window_pairs(stamps, minimum)
        ]
        if windows:
            result.append(windows)
    return result
