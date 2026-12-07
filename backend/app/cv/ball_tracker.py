"""Optional ball path from per-frame ball candidates; separate from player tracking.

A detector may report several "sports ball" candidates in a frame, and false ones
(heads, penalty spots, spare balls) rarely move like the match ball. The tracker
keeps at most one candidate per frame and chooses them in one global pass, so a
later frame can still correct an early choice:

* a chosen candidate earns its detector confidence;
* two consecutive choices are *linked* when the time between them is at most
  ``max_gap_seconds`` and the distance is within ``jitter_px +
  max_speed_px_per_second * time``. A link costs a little in proportion to the
  share of that allowance it uses, so nearer candidates win close calls;
* any other step starts a new segment and costs ``restart_penalty``, so a group
  of detections is kept only when its confidences outweigh the penalty.

Segments with fewer than ``min_segment_detections`` detections are dropped as
unconfirmed. Frames between linked detections are interpolated linearly in time
and marked ``interpolated``; all other frames are ``missing``. Nothing is
extrapolated beyond an observed detection.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import Literal

BallState = Literal["detected", "interpolated", "missing"]
# Weight of the used share of the motion allowance; below the smallest useful
# confidence difference, it only separates otherwise similar choices.
LINK_COST = 0.05


@dataclass(frozen=True)
class BallCandidate:
    """A possible ball centre and box side in original image pixels."""

    x: float
    y: float
    confidence: float
    size: float = 0.0

    def __post_init__(self) -> None:
        if not all(math.isfinite(v) for v in (self.x, self.y, self.size)):
            raise ValueError("Ball candidate coordinates must be finite")
        if self.size < 0:
            raise ValueError("Ball candidate size must not be negative")
        if not (math.isfinite(self.confidence) and 0 < self.confidence <= 1):
            raise ValueError("Ball candidate confidence must be in (0, 1]")


@dataclass(frozen=True)
class BallFrame:
    frame_number: int
    timestamp_seconds: float
    candidates: tuple[BallCandidate, ...]


@dataclass(frozen=True)
class BallTrackParameters:
    max_speed_px_per_second: float
    jitter_px: float
    max_gap_seconds: float
    restart_penalty: float
    min_segment_detections: int

    def __post_init__(self) -> None:
        positive = (self.max_speed_px_per_second, self.max_gap_seconds)
        if not all(math.isfinite(v) and v > 0 for v in positive):
            raise ValueError("Ball speed and gap limits must be positive")
        if not all(
            math.isfinite(v) and v >= 0 for v in (self.jitter_px, self.restart_penalty)
        ):
            raise ValueError("Ball jitter and restart penalty must not be negative")
        if self.min_segment_detections < 1:
            raise ValueError("A ball segment needs at least one detection")


@dataclass(frozen=True)
class BallObservation:
    frame_number: int
    timestamp_seconds: float
    state: BallState
    x: float | None = None
    y: float | None = None
    confidence: float | None = None  # Detected frames only.
    segment: int | None = None
    size: float | None = None


def _choose(frames: Sequence[BallFrame], p: BallTrackParameters) -> list[tuple]:
    """Best path as (frame index, candidate, linked to the previous choice)."""
    nodes = [
        (index, candidate)
        for index, frame in enumerate(frames)
        for candidate in frame.candidates
    ]
    starts, position = [], 0
    for frame in frames:  # First node of every frame, for the look-back window.
        starts.append(position)
        position += len(frame.candidates)
    starts.append(position)
    score = [0.0] * len(nodes)
    parent: list[tuple[int, bool] | None] = [None] * len(nodes)
    best_earlier: tuple[float, int] | None = None  # Over all earlier frames.
    for index, frame in enumerate(frames):
        now = frame.timestamp_seconds
        for j in range(starts[index], starts[index + 1]):
            candidate = nodes[j][1]
            base, link = -p.restart_penalty, None
            if best_earlier is not None and best_earlier[0] > 0:
                base, link = (
                    best_earlier[0] - p.restart_penalty,
                    (best_earlier[1], False),
                )
            earlier = index - 1
            while (
                earlier >= 0
                and now - frames[earlier].timestamp_seconds <= p.max_gap_seconds
            ):
                gap = now - frames[earlier].timestamp_seconds
                allowance = p.jitter_px + p.max_speed_px_per_second * gap
                for i in range(starts[earlier], starts[earlier + 1]):
                    previous = nodes[i][1]
                    distance = math.dist(
                        (previous.x, previous.y), (candidate.x, candidate.y)
                    )
                    if distance <= allowance:
                        value = score[i] - LINK_COST * distance / allowance
                        if value > base:
                            base, link = value, (i, True)
                earlier -= 1
            score[j], parent[j] = candidate.confidence + base, link
        for j in range(starts[index], starts[index + 1]):
            if best_earlier is None or score[j] > best_earlier[0]:
                best_earlier = (score[j], j)
    if best_earlier is None or best_earlier[0] <= 0:
        return []
    path, j, linked = [], best_earlier[1], False
    while True:
        step = parent[j]
        linked = step is not None and step[1]
        path.append((nodes[j][0], nodes[j][1], linked))
        if step is None:
            break
        j = step[0]
    return path[::-1]


def track_ball(
    frames: Sequence[BallFrame], parameters: BallTrackParameters
) -> list[BallObservation]:
    """One observation per input frame, in input order."""
    times = [frame.timestamp_seconds for frame in frames]
    if not all(math.isfinite(t) for t in times) or any(
        later <= earlier for earlier, later in pairwise(times)
    ):
        raise ValueError("Frame timestamps must increase")
    segments: list[list[tuple[int, BallCandidate]]] = []
    for index, candidate, linked in _choose(frames, parameters):
        if not linked:
            segments.append([])
        segments[-1].append((index, candidate))
    kept = [s for s in segments if len(s) >= parameters.min_segment_detections]
    output = [
        BallObservation(frame.frame_number, frame.timestamp_seconds, "missing")
        for frame in frames
    ]
    for number, segment in enumerate(kept):
        for (a, first), (b, second) in pairwise(segment):
            span = times[b] - times[a]
            for k in range(a + 1, b):
                share = (times[k] - times[a]) / span
                output[k] = BallObservation(
                    frames[k].frame_number,
                    times[k],
                    "interpolated",
                    first.x + (second.x - first.x) * share,
                    first.y + (second.y - first.y) * share,
                    None,
                    number,
                    first.size + (second.size - first.size) * share,
                )
        for index, candidate in segment:
            output[index] = BallObservation(
                frames[index].frame_number,
                times[index],
                "detected",
                candidate.x,
                candidate.y,
                candidate.confidence,
                number,
                candidate.size,
            )
    return output
