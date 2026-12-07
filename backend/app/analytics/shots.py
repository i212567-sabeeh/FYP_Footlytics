"""Shot candidates: fast ball travel towards a goal mouth after a spell (Phase 17).

After a spell that does not start a pass, the ball's mean velocity over the
first SHOT_WINDOW seconds is projected to the goal line it heads for. A shot
candidate is fast enough, released close enough to that goal, and crosses the
line within the goal mouth widened by a margin. Outcomes are unknown and no xG
is estimated. Heuristic and unvalidated: no event ground truth exists here.
"""

import math
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from app.analytics.possession import Spell
from app.cv.events import ControlFrame, EventParameters

GOAL_HALF_WIDTH_METRES = 7.32 / 2
MIN_WINDOW_SECONDS = 0.1  # Shorter spans give no usable velocity.


@dataclass(frozen=True)
class Shot:
    spell: Spell
    end: ControlFrame
    speed_mps: float
    target_goal: Literal["x_min", "x_max"]
    goal_distance_metres: float
    ball_observed_share: float


def shot_candidates(
    frames: Sequence[ControlFrame],
    spells: Sequence[Spell],
    passers: set[int],
    parameters: EventParameters,
    length_metres: float,
    width_metres: float,
) -> list[Shot]:
    """Spells whose index is in ``passers`` already start a pass: never a shot."""
    times = [frame.timestamp for frame in frames]
    shots = []
    for index, spell in enumerate(spells):
        if index in passers:
            continue
        release = spell.end
        assert release.position is not None
        limit = release.timestamp + parameters.shot_window_seconds
        if index + 1 < len(spells):
            limit = min(limit, spells[index + 1].start.timestamp)
        start = bisect_right(times, release.timestamp)
        window = [
            frame
            for frame in frames[start : bisect_right(times, limit)]
            if frame.state != "controlled" or frame.track_id != spell.track_id
        ]
        if not window:
            continue
        seen = [frame for frame in window if frame.position is not None]
        if not seen or seen[-1].timestamp - release.timestamp < MIN_WINDOW_SECONDS:
            continue
        end = seen[-1]
        assert end.position is not None
        elapsed = end.timestamp - release.timestamp
        (x0, y0), (x1, y1) = release.position, end.position
        vx, vy = (x1 - x0) / elapsed, (y1 - y0) / elapsed
        speed = math.hypot(vx, vy)
        if speed < parameters.shot_min_speed_mps or vx == 0:
            continue
        goal_x, goal = (length_metres, "x_max") if vx > 0 else (0.0, "x_min")
        centre = (goal_x, width_metres / 2)
        distance = math.dist(release.position, centre)
        if distance > parameters.shot_max_distance_metres:
            continue
        crossing = y0 + vy * (goal_x - x0) / vx
        if (
            abs(crossing - width_metres / 2)
            > GOAL_HALF_WIDTH_METRES + parameters.goal_margin_metres
        ):
            continue
        shots.append(Shot(spell, end, speed, goal, distance, len(seen) / len(window)))
    return shots
