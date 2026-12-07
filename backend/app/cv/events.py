"""Frame-level ball-control evidence from pitch positions (Phase 17).

For every sampled ball frame this finds the players nearest the ball at the
closest player sample in time, then states who, if anyone, controls it. The
rules are documented heuristics, not a validated model: positions inherit the
calibration error, and an airborne ball is mapped beyond its ground position.
"""

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from app.analytics.trajectory_rows import CleanObservation

ControlState = Literal[
    "no_ball",  # Missing, or beyond the calibration's horizon.
    "out_of_play",  # Mapped outside the pitch and its boundary tolerance.
    "unsynced",  # No player sample close enough in time.
    "loose",  # Nobody within the control radius.
    "contested",  # Both teams near-equally close.
    "unattributed",  # The nearest player has no team (Unknown/unassigned).
    "controlled",
]
UNASSIGNED = "unassigned"


@dataclass(frozen=True)
class EventParameters:
    control_radius_metres: float
    contest_margin_metres: float
    min_control_frames: int
    max_spell_gap_seconds: float
    max_link_seconds: float
    min_pass_distance_metres: float
    shot_min_speed_mps: float
    shot_max_distance_metres: float
    shot_window_seconds: float
    goal_margin_metres: float
    sync_tolerance_seconds: float

    def __post_init__(self) -> None:
        values = [getattr(self, name) for name in self.__dataclass_fields__]
        if (
            not all(math.isfinite(value) for value in values)
            or self.control_radius_metres <= 0
            or min(values) < 0
            or self.min_control_frames < 1
            or min(
                self.max_spell_gap_seconds,
                self.max_link_seconds,
                self.shot_min_speed_mps,
                self.shot_max_distance_metres,
                self.shot_window_seconds,
                self.sync_tolerance_seconds,
            )
            <= 0
        ):
            raise ValueError("Invalid event parameters")


@dataclass(frozen=True)
class BallSample:
    """One analysed ball row: a pitch position, or None when unavailable."""

    frame: int
    timestamp: float
    position: tuple[float, float] | None
    out_of_play: bool = False


@dataclass(frozen=True)
class Nearest:
    distance: float
    track_id: int


@dataclass(frozen=True)
class ControlFrame:
    frame: int
    timestamp: float
    state: ControlState
    position: tuple[float, float] | None  # Kept out of play too, for shots.
    track_id: int | None = None
    team: str | None = None


def nearest_players(
    samples: Sequence[BallSample],
    rows: Iterable[CleanObservation],
    assignments: Mapping[int, str],
    frame_stride: int,
    tolerance_seconds: float,
) -> tuple[dict[int, dict[str, Nearest]], set[int]]:
    """The nearest player per team, and without one, for each positioned sample.

    Player rows are streamed once. Each ball sample is compared with the player
    sample frame nearest to it (player frames are multiples of their stride),
    and only when the two are within the tolerance in time. Returns that per
    sample index, and the indices whose player frame exists in time.
    """
    if frame_stride < 1:
        raise ValueError("Frame stride must be positive")
    wanted: dict[int, list[int]] = {}
    for index, sample in enumerate(samples):
        if sample.position is not None:
            frame = round(sample.frame / frame_stride) * frame_stride
            wanted.setdefault(frame, []).append(index)
    nearest: dict[int, dict[str, Nearest]] = {}
    synced: set[int] = set()
    for row in rows:
        if row.clean is None:
            continue
        for index in wanted.get(row.frame, ()):
            sample = samples[index]
            if abs(row.timestamp - sample.timestamp) > tolerance_seconds:
                continue
            synced.add(index)
            assert sample.position is not None
            distance = math.dist(row.clean, sample.position)
            group = assignments.get(row.track_id, UNASSIGNED)
            best = nearest.setdefault(index, {})
            current = best.get(group)
            if current is None or (distance, row.track_id) < (
                current.distance,
                current.track_id,
            ):
                best[group] = Nearest(distance, row.track_id)
    return nearest, synced


def classify(
    samples: Sequence[BallSample],
    nearest: Mapping[int, Mapping[str, Nearest]],
    synced: set[int],
    parameters: EventParameters,
) -> list[ControlFrame]:
    frames = []
    for index, sample in enumerate(samples):
        base = dict(
            frame=sample.frame, timestamp=sample.timestamp, position=sample.position
        )
        if sample.position is None:
            frames.append(ControlFrame(state="no_ball", **base))
            continue
        if sample.out_of_play:
            frames.append(ControlFrame(state="out_of_play", **base))
            continue
        if index not in synced:
            frames.append(ControlFrame(state="unsynced", **base))
            continue
        close = {
            group: item
            for group, item in nearest.get(index, {}).items()
            if item.distance <= parameters.control_radius_metres
        }
        if not close:
            frames.append(ControlFrame(state="loose", **base))
            continue
        group, item = min(
            close.items(), key=lambda pair: (pair[1].distance, pair[1].track_id)
        )
        if group == UNASSIGNED:
            frames.append(ControlFrame(state="unattributed", **base))
        elif (
            "team_a" in close
            and "team_b" in close
            and abs(close["team_a"].distance - close["team_b"].distance)
            <= parameters.contest_margin_metres
        ):
            frames.append(ControlFrame(state="contested", **base))
        else:
            frames.append(
                ControlFrame(
                    state="controlled", track_id=item.track_id, team=group, **base
                )
            )
    return frames
