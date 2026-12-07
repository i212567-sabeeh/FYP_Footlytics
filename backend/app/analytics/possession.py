"""Possession spells and team possession time from frame-level control (Phase 17).

A spell is one player's run of controlled frames, surviving short gaps. Team
possession follows the last spell's team until the next spell starts, the ball
leaves the pitch, or the link time runs out; everything else is unattributed.
These are heuristics on an experimental ball track, not validated statistics.
"""

from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass

from app.cv.events import ControlFrame, EventParameters

TEAMS = ("team_a", "team_b")


@dataclass(frozen=True)
class Spell:
    track_id: int
    team: str
    start: ControlFrame
    end: ControlFrame
    control_frames: int


def find_spells(
    frames: Sequence[ControlFrame], parameters: EventParameters
) -> list[Spell]:
    spells: list[Spell] = []
    current: list[ControlFrame] = []

    def close() -> None:
        if len(current) >= parameters.min_control_frames:
            first, last = current[0], current[-1]
            assert first.track_id is not None and first.team is not None
            spells.append(Spell(first.track_id, first.team, first, last, len(current)))
        current.clear()

    for frame in frames:
        gap = frame.timestamp - current[-1].timestamp if current else 0.0
        if frame.state == "controlled":
            if current and (
                frame.track_id != current[-1].track_id
                or gap > parameters.max_spell_gap_seconds
            ):
                close()
            current.append(frame)
        elif frame.state == "out_of_play" or (
            current and gap > parameters.max_spell_gap_seconds
        ):
            close()
    close()
    return spells


@dataclass(frozen=True)
class Possession:
    control_seconds: dict[str, float]
    possession_seconds: dict[str, float]
    analysed_seconds: float

    @property
    def attributed_seconds(self) -> float:
        return sum(self.possession_seconds.values())


def possession_time(
    frames: Sequence[ControlFrame],
    spells: Sequence[Spell],
    parameters: EventParameters,
) -> Possession:
    control = dict.fromkeys(TEAMS, 0.0)
    held = dict.fromkeys(TEAMS, 0.0)
    if not frames:
        return Possession(control, held, 0.0)
    end_of_video = frames[-1].timestamp
    out_times = [frame.timestamp for frame in frames if frame.state == "out_of_play"]
    for index, spell in enumerate(spells):
        control[spell.team] += spell.end.timestamp - spell.start.timestamp
        until = min(
            spells[index + 1].start.timestamp
            if index + 1 < len(spells)
            else end_of_video,
            spell.end.timestamp + parameters.max_link_seconds,
            end_of_video,
        )
        # The ball leaving the pitch ends the possession there.
        out = bisect_right(out_times, spell.end.timestamp)
        if out < len(out_times):
            until = min(until, out_times[out])
        held[spell.team] += max(0.0, until - spell.start.timestamp)
    return Possession(control, held, end_of_video - frames[0].timestamp)
