"""Passes and turnovers linked from consecutive possession spells (Phase 17).

Two consecutive spells close enough in time, with no out-of-play frame between
them, become a pass when two different players of one team hold them and the
ball travelled far enough, or a turnover when the teams differ. A same-team
change over a short distance is more likely a track-identity switch, so it is
not counted. Heuristic and unvalidated: no event ground truth exists here.
"""

import math
from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise
from typing import Literal

from app.analytics.possession import Spell
from app.cv.events import ControlFrame, EventParameters


@dataclass(frozen=True)
class Link:
    kind: Literal["pass", "turnover"]
    source: Spell
    target: Spell
    distance_metres: float
    ball_observed_share: float


def observed_share(
    frames: Sequence[ControlFrame], times: Sequence[float], start: float, end: float
) -> float:
    """Share of sampled frames strictly between two times with a ball position."""
    inside = frames[bisect_right(times, start) : bisect_left(times, end)]
    if not inside:
        return 1.0  # Adjacent samples: nothing between them went unobserved.
    return sum(frame.position is not None for frame in inside) / len(inside)


def link_spells(
    frames: Sequence[ControlFrame],
    spells: Sequence[Spell],
    parameters: EventParameters,
) -> list[Link]:
    times = [frame.timestamp for frame in frames]
    out_times = [frame.timestamp for frame in frames if frame.state == "out_of_play"]
    links = []
    for source, target in pairwise(spells):
        start, end = source.end.timestamp, target.start.timestamp
        if source.track_id == target.track_id or end - start > (
            parameters.max_link_seconds
        ):
            continue
        out = bisect_right(out_times, start)
        if out < len(out_times) and out_times[out] < end:
            continue  # A restart, not a pass or a turnover.
        assert source.end.position is not None and target.start.position is not None
        distance = math.dist(source.end.position, target.start.position)
        if source.team == target.team:
            if distance < parameters.min_pass_distance_metres:
                continue
            kind = "pass"
        else:
            kind = "turnover"
        links.append(
            Link(
                kind,
                source,
                target,
                distance,
                observed_share(frames, times, start, end),
            )
        )
    return links
