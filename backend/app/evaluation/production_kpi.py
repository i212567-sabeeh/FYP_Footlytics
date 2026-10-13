"""Production-configuration KPI validation: metric definitions.

Separate from the frozen Phase 15 evaluation. Box matching reuses Phase 15's
IoU assignment rule; movement KPIs reuse the production analytics' own window
and sustained-speed functions, so a reference trajectory is measured over
exactly the windows FOOTLYTICS used. Tracker fragments are mapped to reference
identities for measurement only; production outputs are never merged or
altered.
"""

import math
import warnings
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass

import motmetrics as mm
import numpy as np

from app.analytics.player import EPSILON, Window, run_metrics
from app.core.config import Settings
from app.evaluation.metrics import assign, iou_matrix

Box = tuple[float, float, float, float]
Point = tuple[float, float]
LIFESPAN_THRESHOLDS = (2.0, 5.0, 15.0)


def _finite(values: Iterable[float]) -> np.ndarray:
    data = np.asarray(list(values), dtype=float)
    if not np.isfinite(data).all():
        raise ValueError("Values must be finite")
    return data


def summarize(values: Iterable[float]) -> dict:
    """Distribution summary; an empty input reports only ``count: 0``."""
    data = _finite(values)
    if not data.size:
        return {"count": 0}
    return {
        "count": int(data.size),
        "mean": float(data.mean()),
        "min": float(data.min()),
        "p25": float(np.percentile(data, 25)),
        "median": float(np.median(data)),
        "p75": float(np.percentile(data, 75)),
        "p90": float(np.percentile(data, 90)),
        "max": float(data.max()),
    }


def error_summary(errors: Iterable[float]) -> dict:
    """Signed errors (prediction minus reference): bias and absolute statistics."""
    data = _finite(errors)
    if not data.size:
        return {"count": 0}
    absolute = np.abs(data)
    return {
        "count": int(data.size),
        "bias": float(data.mean()),
        "mae": float(absolute.mean()),
        "median_absolute": float(np.median(absolute)),
        "rmse": float(np.sqrt(np.mean(data**2))),
        "p90_absolute": float(np.percentile(absolute, 90)),
        "max_absolute": float(absolute.max()),
    }


def position_errors(pairs: Sequence[tuple[Point, Point]]) -> dict:
    """Euclidean and per-axis errors of (predicted, reference) positions, metres."""
    if not pairs:
        return {"count": 0}
    delta = _finite(p for pair in pairs for point in pair for p in point).reshape(
        -1, 2, 2
    )
    delta = delta[:, 0] - delta[:, 1]
    distance = np.hypot(delta[:, 0], delta[:, 1])
    return {
        "count": len(pairs),
        "mean": float(distance.mean()),
        "median": float(np.median(distance)),
        "rmse": float(np.sqrt(np.mean(distance**2))),
        "p90": float(np.percentile(distance, 90)),
        "max": float(distance.max()),
        "x": error_summary(delta[:, 0]),
        "y": error_summary(delta[:, 1]),
    }


def pitch_areas(
    point: Point, length: float, width: float, band: float = 5.0
) -> tuple[str, ...]:
    """Depth third of a reference position and touchline proximity.

    y grows towards the touchline nearer the camera, so the first third is the
    far side. ``near_touchline`` means within ``band`` metres of either touchline.
    """
    y = point[1]
    third = width / 3
    depth = "far_side" if y < third else "middle" if y < 2 * third else "near_camera"
    return (depth, "near_touchline") if y < band or y > width - band else (depth,)


def match_boxes(
    reference: Sequence[Box], predicted: Sequence[Box], threshold: float = 0.5
) -> list[tuple[int, int, float]]:
    """One-to-one IoU assignment (Phase 15 rule): most matches, then most IoU."""
    if not reference or not predicted:
        return []
    return assign(iou_matrix(reference, predicted), threshold)


def match_points(
    reference: Sequence[Point], predicted: Sequence[Point], threshold: float
) -> list[tuple[int, int, float]]:
    """One-to-one assignment of points within ``threshold`` (same rule as IoU:
    most matches first, then the least total distance). Returns distances."""
    if threshold <= 0:
        raise ValueError("The distance threshold must be positive")
    if not reference or not predicted:
        return []
    a = _finite(c for p in reference for c in p).reshape(-1, 2)
    b = _finite(c for p in predicted for c in p).reshape(-1, 2)
    distance = np.linalg.norm(a[:, None] - b[None], axis=2)
    # Similarity >= 0.5 exactly when distance <= threshold.
    return [
        (i, j, float(distance[i, j]))
        for i, j, _ in assign(1 - distance / (2 * threshold), 0.5)
    ]


def point_detection_counts(
    frames: Iterable[int],
    reference: Mapping[int, Sequence[Point]],
    predicted: Mapping[int, Sequence[Point]],
    threshold: float,
) -> dict:
    """Per-frame one-to-one matching of reference and predicted foot points."""
    tp = fp = fn = 0
    for frame in frames:
        gt, pred = reference.get(frame, ()), predicted.get(frame, ())
        matched = len(match_points(gt, pred, threshold))
        tp, fp, fn = tp + matched, fp + len(pred) - matched, fn + len(gt) - matched
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
        "f1": 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else None,
    }


TRACKING_METRICS = (
    "idf1",
    "idp",
    "idr",
    "mota",
    "motp",
    "recall",
    "precision",
    "num_switches",
    "num_false_positives",
    "num_misses",
    "num_fragmentations",
    "mostly_tracked",
    "partially_tracked",
    "mostly_lost",
    "num_frames",
    "num_objects",
    "num_predictions",
    "num_unique_objects",
)


def point_tracking_metrics(
    frames: Iterable[int],
    reference: Mapping[int, Sequence[tuple[int, Point]]],
    predicted: Mapping[int, Sequence[tuple[int, Point]]],
    threshold: float,
) -> dict:
    """CLEAR MOT and identity metrics (motmetrics) with distance gating.

    Pairs farther apart than ``threshold`` can never match; MOTP is then the
    mean matched distance in the points' units, not an IoU distance.
    """
    accumulator = mm.MOTAccumulator(auto_id=False)
    for frame in frames:
        gt, pred = reference.get(frame, ()), predicted.get(frame, ())
        distance = np.full((len(gt), len(pred)), np.nan)
        if gt and pred:
            a = np.asarray([p for _, p in gt], dtype=float)
            b = np.asarray([p for _, p in pred], dtype=float)
            values = np.linalg.norm(a[:, None] - b[None], axis=2)
            distance = np.where(values <= threshold, values, np.nan)
        accumulator.update(
            [identity for identity, _ in gt],
            [identity for identity, _ in pred],
            distance,
            frameid=frame,
        )
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=RuntimeWarning)
        row = mm.metrics.create().compute(
            accumulator, metrics=list(TRACKING_METRICS), name="points"
        )
    values = row.iloc[0]
    return {
        metric: None
        if not math.isfinite(float(values[metric]))
        else (
            float(values[metric])
            if metric in ("idf1", "idp", "idr", "mota", "motp", "recall", "precision")
            else int(values[metric])
        )
        for metric in TRACKING_METRICS
    }


def track_lifespans(observations: Iterable[tuple[int, float]]) -> dict[int, float]:
    """Seconds from each track's first to last observation (0 for one row)."""
    spans: dict[int, tuple[float, float]] = {}
    for track, timestamp in observations:
        low, high = spans.get(track, (timestamp, timestamp))
        spans[track] = (min(low, timestamp), max(high, timestamp))
    return {track: high - low for track, (low, high) in spans.items()}


def lifespan_summary(
    lifespans: Mapping[int, float], thresholds: Sequence[float] = LIFESPAN_THRESHOLDS
) -> dict:
    values = list(lifespans.values())
    result = summarize(values)
    if values:
        result["percent_shorter_than"] = {
            f"{limit:g}s": 100 * sum(value < limit for value in values) / len(values)
            for limit in thresholds
        }
    return result


@dataclass(frozen=True)
class IdentityCoverage:
    """How one reference identity is represented by predicted tracks."""

    reference_id: int
    visible_frames: int
    matched_frames: int
    fragments: int
    best_track: int | None
    best_track_frames: int

    @property
    def best_track_share(self) -> float:
        return self.best_track_frames / self.visible_frames

    @property
    def matched_share(self) -> float:
        return self.matched_frames / self.visible_frames


def identity_coverage(
    visible: Mapping[int, int], matches: Iterable[tuple[int, int, int]]
) -> list[IdentityCoverage]:
    """Per reference identity: share of its visible frames represented by its
    best-matching track, by any track, and the number of distinct tracks.

    ``visible`` counts evaluated frames per identity; ``matches`` holds
    (frame, reference id, track id), at most one track per identity and frame.
    """
    counts: dict[int, Counter] = defaultdict(Counter)
    seen = set()
    for frame, reference, track in matches:
        if (frame, reference) in seen:
            raise ValueError("A reference identity matches one track per frame")
        seen.add((frame, reference))
        counts[reference][track] += 1
    if set(counts) - set(visible):
        raise ValueError("Matches refer to identities with no visible frames")
    result = []
    for reference, frames in sorted(visible.items()):
        tracks = counts.get(reference, Counter())
        matched = sum(tracks.values())
        if frames <= 0 or matched > frames:
            raise ValueError("Matched frames cannot exceed visible frames")
        best = (
            min(tracks, key=lambda track: (-tracks[track], track)) if tracks else None
        )
        result.append(
            IdentityCoverage(
                reference,
                frames,
                matched,
                len(tracks),
                best,
                tracks[best] if best is not None else 0,
            )
        )
    return result


def coverage_summary(items: Sequence[IdentityCoverage]) -> dict:
    return {
        "identities": len(items),
        "best_track_share_percent": summarize(100 * i.best_track_share for i in items),
        "any_track_share_percent": summarize(100 * i.matched_share for i in items),
        "fragments_per_identity": summarize(i.fragments for i in items),
        "total_fragments": sum(i.fragments for i in items),
    }


TRANSITION_TIMINGS = (
    "next_processed_frame",
    "within_track_buffer",
    "beyond_track_buffer",
)


@dataclass(frozen=True)
class IdentityTransition:
    """A reference identity matched to a different track than at its previous
    matched frame."""

    reference_id: int
    previous_frame: int
    frame: int
    previous_track: int
    track: int
    timing: str
    new_track: bool
    previous_track_continued: bool


def identity_transitions(
    matches: Iterable[tuple[int, int, int]],
    track_spans: Mapping[int, tuple[int, int]],
    stride: int,
    buffer_frames: int,
) -> list[IdentityTransition]:
    """Every change of track along each reference identity's matched frames.

    ``matches`` holds (frame, reference id, track id); ``track_spans`` the first
    and last frame each track was reported. Timing is the gap since the previous
    matched frame: the next processed frame (no gap), within the tracker's
    lost-track memory (``buffer_frames``), or beyond it. ``new_track`` means the
    track was first reported after the previous matched frame; otherwise an
    existing track took over. ``previous_track_continued`` means the previous
    track was still reported after it stopped matching this identity.
    """
    if stride < 1 or buffer_frames < 0:
        raise ValueError("Stride must be positive and the buffer non-negative")
    by_reference: dict[int, list[tuple[int, int]]] = defaultdict(list)
    for frame, reference, track in matches:
        by_reference[reference].append((frame, track))
    result = []
    for reference, items in sorted(by_reference.items()):
        items.sort()
        for (before, old), (after, new) in zip(items, items[1:], strict=False):
            if after == before:
                raise ValueError("A reference identity matches one track per frame")
            if old == new:
                continue
            gap = after - before
            timing = (
                "next_processed_frame"
                if gap <= stride
                else "within_track_buffer"
                if gap <= buffer_frames
                else "beyond_track_buffer"
            )
            result.append(
                IdentityTransition(
                    reference,
                    before,
                    after,
                    old,
                    new,
                    timing,
                    track_spans[new][0] > before,
                    track_spans[old][1] > before,
                )
            )
    return result


BREAK_SOURCES = (
    "A_detector_absence_beyond_memory",
    "B_association_failed_with_continuous_detections",
    "C_short_detection_gap_within_memory",
    "D_far_side_region",
    "E_previous_track_still_near_player",
)


def longest_absence(detected: Sequence[bool]) -> int:
    """Longest run of consecutive False values."""
    longest = current = 0
    for flag in detected:
        current = 0 if flag else current + 1
        longest = max(longest, current)
    return longest


def break_source(
    detected_between: Sequence[bool],
    memory_updates: int,
    far_side: bool,
    previous_track_on_player: bool,
) -> tuple[str, str]:
    """(exclusive source, mechanism) of one identity break.

    ``detected_between`` says, for each processed frame strictly between the
    two matched frames, whether a usable detection was on the player. ByteTrack
    keeps a lost track for ``memory_updates`` updates, so a longer run without
    detections removes it whatever the association does. The mechanism ignores
    the region; the exclusive source gives the far-side region precedence, then
    the previous track still within the foot threshold of the player (a close
    player or a duplicate box), then A, C and B.
    """
    if memory_updates < 1:
        raise ValueError("Tracker memory must be at least one update")
    absence = longest_absence(detected_between)
    if previous_track_on_player:
        mechanism = "E_previous_track_still_near_player"
    elif absence > memory_updates:
        mechanism = "A_detector_absence_beyond_memory"
    elif absence:
        mechanism = "C_short_detection_gap_within_memory"
    else:
        mechanism = "B_association_failed_with_continuous_detections"
    return ("D_far_side_region" if far_side else mechanism), mechanism


def transition_summary(
    transitions: Sequence[IdentityTransition], identities: Iterable[int], fps: float
) -> dict:
    """Shares of identity transitions by timing and by the tracks involved;
    ``identities`` includes those with no transition."""
    total = len(transitions)

    def percent(count: int) -> float | None:
        return 100 * count / total if total else None

    per_identity = Counter(t.reference_id for t in transitions)
    return {
        "transitions": total,
        "per_reference_identity": summarize(per_identity[i] for i in identities),
        "timing_percent": {
            name: percent(sum(t.timing == name for t in transitions))
            for name in TRANSITION_TIMINGS
        },
        "to_new_track_percent": percent(sum(t.new_track for t in transitions)),
        "to_existing_track_percent": percent(sum(not t.new_track for t in transitions)),
        "previous_track_continued_percent": percent(
            sum(t.previous_track_continued for t in transitions)
        ),
        "gap_seconds": summarize(
            (t.frame - t.previous_frame) / fps for t in transitions
        ),
    }


def window_pairs(timestamps: Sequence[float], minimum: float) -> list[tuple[int, int]]:
    """Index pairs of FOOTLYTICS movement windows over one continuous run.

    Mirrors ``app.analytics.player``: a window closes once it spans ``minimum``
    seconds (EPSILON tolerance) and the run's remainder extends the last window;
    a run shorter than ``minimum`` has none; 0 measures every consecutive pair.
    """
    pairs: list[tuple[int, int]] = []
    anchor, held = 0, None
    for index in range(1, len(timestamps)):
        if timestamps[index] - timestamps[anchor] + EPSILON >= minimum:
            if held is not None:
                pairs.append(held)
            held, anchor = (anchor, index), index
            if not minimum:
                pairs.append(held)
                held = None
    if held is not None:
        pairs.append((held[0], len(timestamps) - 1))
    return pairs


@dataclass(frozen=True)
class MovementWindow:
    """One movement window (production interval) of a track or reference id."""

    track_id: int
    start_frame: int
    end_frame: int
    start_time: float
    end_time: float
    distance: float

    @property
    def dt(self) -> float:
        return self.end_time - self.start_time


@dataclass(frozen=True)
class MatchedRun:
    """Adjacent production windows whose endpoints all match one identity."""

    track_id: int
    reference_id: int
    windows: tuple[MovementWindow, ...]

    @property
    def duration(self) -> float:
        return sum(window.dt for window in self.windows)


def matched_runs(
    windows: Iterable[MovementWindow], identity: Mapping[tuple[int, int], int]
) -> list[MatchedRun]:
    """Split production windows into confidently matched observed sections.

    ``identity`` maps (frame, track id) to the reference identity matched at
    that frame. A window qualifies when both endpoints map to the same identity;
    a section continues while qualifying windows of one track stay adjacent and
    keep that identity. Unmatched or switched windows end it.
    """
    runs: list[MatchedRun] = []
    current: list[MovementWindow] = []
    reference = None
    for window in sorted(windows, key=lambda w: (w.track_id, w.start_frame)):
        start = identity.get((window.start_frame, window.track_id))
        valid = (
            start is not None
            and identity.get((window.end_frame, window.track_id)) == start
        )
        if (
            valid
            and current
            and start == reference
            and current[-1].track_id == window.track_id
            and current[-1].end_frame == window.start_frame
        ):
            current.append(window)
            continue
        if current:
            runs.append(MatchedRun(current[0].track_id, reference, tuple(current)))
        current, reference = ([window], start) if valid else ([], None)
    if current:
        runs.append(MatchedRun(current[0].track_id, reference, tuple(current)))
    return runs


@dataclass(frozen=True)
class RunKpis:
    duration: float
    distance: float
    average_speed: float | None
    peak_speed: float | None
    sprints: tuple[tuple[int, int], ...]


def run_kpis(windows: Sequence[MovementWindow], settings: Settings) -> RunKpis:
    """Distance, average speed, sustained peak and sprint events of one
    continuous run, from the production analytics function itself."""
    if not windows:
        raise ValueError("A run needs at least one window")
    production = [
        Window(
            1, w.start_frame, w.end_frame, w.start_time, w.end_time, w.dt, w.distance
        )
        for w in windows
    ]
    metrics = run_metrics(windows[0].track_id, production, settings)
    distance = sum(w.distance for w in windows)
    return RunKpis(
        metrics.duration,
        distance,
        distance / metrics.duration if metrics.duration else None,
        metrics.peak,
        tuple((event.start_frame, event.end_frame) for event in metrics.sprints),
    )


def reference_windows(
    run: MatchedRun, distance: Callable[[int, int, int], float | None]
) -> tuple[MovementWindow, ...] | None:
    """The run's windows with reference distances over the same frames.

    ``distance(reference_id, start_frame, end_frame)`` returns metres, or None
    when the reference lacks either frame; then the run is not comparable.
    """
    windows = []
    for window in run.windows:
        value = distance(run.reference_id, window.start_frame, window.end_frame)
        if value is None:
            return None
        windows.append(
            MovementWindow(
                run.reference_id,
                window.start_frame,
                window.end_frame,
                window.start_time,
                window.end_time,
                value,
            )
        )
    return tuple(windows)


@dataclass(frozen=True)
class RunComparison:
    track_id: int
    reference_id: int
    first_frame: int
    last_frame: int
    predicted: RunKpis
    reference: RunKpis


def compare_runs(
    runs: Iterable[MatchedRun],
    distance: Callable[[int, int, int], float | None],
    settings: Settings,
) -> list[RunComparison]:
    result = []
    for run in runs:
        reference = reference_windows(run, distance)
        if reference is not None:
            result.append(
                RunComparison(
                    run.track_id,
                    run.reference_id,
                    run.windows[0].start_frame,
                    run.windows[-1].end_frame,
                    run_kpis(run.windows, settings),
                    run_kpis(reference, settings),
                )
            )
    return result


def movement_errors(
    comparisons: Sequence[RunComparison],
    reference_seconds: float,
    minimum_percent_distance: float = 10.0,
) -> dict:
    """Errors over matched observed segments (never a full-match distance).

    ``reference_seconds`` is the reference identities' total evaluated time,
    the denominator of the share of reference movement represented.
    """
    if not comparisons:
        return {"segments": 0}
    duration = sum(c.predicted.duration for c in comparisons)
    predicted = sum(c.predicted.distance for c in comparisons)
    reference = sum(c.reference.distance for c in comparisons)
    speeds = [
        (c.predicted.average_speed, c.reference.average_speed)
        for c in comparisons
        if c.predicted.average_speed is not None
        and c.reference.average_speed is not None
    ]
    peaks = [
        (c.predicted.peak_speed, c.reference.peak_speed)
        for c in comparisons
        if c.predicted.peak_speed is not None and c.reference.peak_speed is not None
    ]
    long = [c for c in comparisons if c.reference.distance >= minimum_percent_distance]
    return {
        "segments": len(comparisons),
        "duration_seconds": duration,
        "segment_duration_seconds": summarize(
            c.predicted.duration for c in comparisons
        ),
        "share_of_reference_time_percent": 100 * duration / reference_seconds
        if reference_seconds
        else None,
        "distance": {
            "predicted_metres": predicted,
            "reference_metres": reference,
            "pooled_relative_error_percent": 100 * (predicted - reference) / reference
            if reference
            else None,
            "per_segment_metres": error_summary(
                c.predicted.distance - c.reference.distance for c in comparisons
            ),
            f"per_segment_percent_reference_at_least_{minimum_percent_distance:g}m": (
                error_summary(
                    100
                    * (c.predicted.distance - c.reference.distance)
                    / c.reference.distance
                    for c in long
                )
            ),
        },
        "average_speed_mps": error_summary(p - r for p, r in speeds),
        "peak_speed_mps": error_summary(p - r for p, r in peaks)
        | {"segments_with_peak": len(peaks)},
    }


def event_identity(
    track_id: int,
    start_frame: int,
    end_frame: int,
    identity: Mapping[tuple[int, int], int],
    frames: Sequence[int],
) -> int | None:
    """The identity a track matches on most evaluated frames of an event,
    provided that is more than half of those frames; otherwise None."""
    votes = Counter(
        identity.get((frame, track_id))
        for frame in frames
        if start_frame <= frame <= end_frame
    )
    total = sum(votes.values())
    votes.pop(None, None)
    if not votes:
        return None
    best = min(votes, key=lambda reference: (-votes[reference], reference))
    return best if 2 * votes[best] > total else None


def match_events(
    predicted: Sequence[tuple[int | None, int, int]],
    reference: Sequence[tuple[int, int, int]],
) -> dict:
    """One-to-one matching of (identity, first frame, last frame) events.

    A predicted event matches a reference event of the same identity whose frame
    interval overlaps it; larger overlaps match first. Predicted events without
    an identity (their track matched no reference) are false positives.
    """
    candidates = []
    for i, (identity, first, last) in enumerate(predicted):
        if identity is None:
            continue
        for j, (other, start, end) in enumerate(reference):
            overlap = min(last, end) - max(first, start)
            if other == identity and overlap > 0:
                candidates.append((overlap, i, j))
    used_predicted, used_reference = set(), set()
    for _, i, j in sorted(candidates, key=lambda c: (-c[0], c[1], c[2])):
        if i not in used_predicted and j not in used_reference:
            used_predicted.add(i)
            used_reference.add(j)
    tp = len(used_predicted)
    fp, fn = len(predicted) - tp, len(reference) - tp
    return {
        "predicted_events": len(predicted),
        "reference_events": len(reference),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
        "f1": 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else None,
    }


def integrate_speed(
    speeds: Mapping[int, float], start: int, end: int, fps: float
) -> float | None:
    """Trapezoidal distance (m) from per-frame speeds (m/s) between two frames,
    or None when any frame in between is missing."""
    if end <= start:
        return None
    values = [speeds.get(frame) for frame in range(start, end + 1)]
    if any(value is None for value in values):
        return None
    return sum((a + b) / 2 for a, b in zip(values, values[1:], strict=False)) / fps
