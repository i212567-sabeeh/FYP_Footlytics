"""Experimental, unvalidated possession, pass and shot inference (Phase 17).

Every value is a heuristic reading of the experimental ball track and the
cleaned player trajectories in pitch metres. No event ground truth exists for
this footage, so none of it is a validated statistic.
"""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from app.schemas.football import Identifier, ReadModel
from app.schemas.player_analytics import Count, Finite, Nonnegative, Positive

EventTeam = Literal["team_a", "team_b"]
EventType = Literal["pass", "turnover", "shot"]
Share = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
# Goals sit on the lines x = 0 and x = pitch length.
TargetGoal = Literal["x_min", "x_max"]


class PossessionSpell(ReadModel):
    """Consecutive sampled frames in which one player controlled the ball."""

    spell_id: Count
    track_id: Count
    team: EventTeam
    start_frame: Count
    end_frame: Count
    start_seconds: Nonnegative
    end_seconds: Nonnegative
    control_frames: Annotated[int, Field(ge=1)]
    start_x: Finite
    start_y: Finite
    end_x: Finite
    end_y: Finite

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.end_frame < self.start_frame or self.end_seconds < self.start_seconds:
            raise ValueError("A spell cannot end before it starts")
        return self


class MatchEvent(ReadModel):
    event_id: Count
    event_type: EventType
    team: EventTeam  # The passer's, shooter's or losing team.
    from_track_id: Count
    to_track_id: Count | None = None  # Receiver (pass) or winner (turnover).
    to_team: EventTeam | None = None
    start_frame: Count
    end_frame: Count
    start_seconds: Nonnegative
    end_seconds: Nonnegative
    start_x: Finite
    start_y: Finite
    end_x: Finite
    end_y: Finite
    distance_metres: Nonnegative  # Ball travel from start to end.
    ball_observed_share: Share  # Sampled frames in between with a ball position.
    ball_speed_mps: Nonnegative | None = None  # Shots only.
    target_goal: TargetGoal | None = None  # Shots only.
    goal_distance_metres: Nonnegative | None = None  # Shots only.

    @model_validator(mode="after")
    def consistent(self) -> Self:
        shot = self.event_type == "shot"
        receiver = (self.to_track_id, self.to_team)
        shot_fields = (self.ball_speed_mps, self.target_goal, self.goal_distance_metres)
        # Shots, and only shots, have shot fields; every other event a receiver.
        expected_shape = (
            all(value is not None for value in shot_fields)
            and all(value is None for value in receiver)
            if shot
            else all(value is None for value in shot_fields)
            and all(value is not None for value in receiver)
        )
        if (
            not expected_shape
            or self.end_frame < self.start_frame
            or self.end_seconds < self.start_seconds
            or (self.event_type == "pass" and self.to_team != self.team)
            or (self.event_type == "turnover" and self.to_team == self.team)
        ):
            raise ValueError("Inconsistent match event")
        return self


class TeamEvents(ReadModel):
    team: EventTeam
    spells: Count
    control_seconds: Nonnegative
    possession_seconds: Nonnegative
    possession_share: Share | None  # Of the attributed time; None if there was none.
    passes: Count
    turnovers_lost: Count
    turnovers_won: Count
    shots: Count


class EventSummary(ReadModel):
    ball_job_id: Identifier
    ball_attempt: Count
    trajectory_job_id: Identifier
    trajectory_attempt: Count
    # Every ball row is analysed once and falls in exactly one state.
    analysed_frames: Count
    no_ball_frames: Count
    out_of_play_frames: Count
    unsynced_frames: Count  # Ball seen but no player sample close enough in time.
    loose_frames: Count
    contested_frames: Count
    unattributed_frames: Count  # Nearest player has no team (Unknown/unassigned).
    controlled_frames: Count
    spells: Count
    passes: Count
    turnovers: Count
    shots: Count
    analysed_seconds: Nonnegative
    attributed_seconds: Nonnegative
    possession_coverage: Share  # Attributed share of the analysed time.
    control_radius_metres: Positive
    contest_margin_metres: Nonnegative
    min_control_frames: Annotated[int, Field(ge=1)]
    max_spell_gap_seconds: Positive
    max_link_seconds: Positive
    min_pass_distance_metres: Nonnegative
    shot_min_speed_mps: Positive
    shot_max_distance_metres: Positive
    shot_window_seconds: Positive
    goal_margin_metres: Nonnegative
    sync_tolerance_seconds: Positive
    pitch_length_metres: Positive
    pitch_width_metres: Positive
    validation: Literal["experimental_unvalidated"] = "experimental_unvalidated"
    artifact_format: Literal["csv_bundle"] = "csv_bundle"

    @model_validator(mode="after")
    def consistent(self) -> Self:
        states = (
            self.no_ball_frames
            + self.out_of_play_frames
            + self.unsynced_frames
            + self.loose_frames
            + self.contested_frames
            + self.unattributed_frames
            + self.controlled_frames
        )
        if (
            states != self.analysed_frames
            or self.spells * self.min_control_frames > self.controlled_frames
            or self.passes + self.turnovers > max(0, self.spells - 1)
            or self.shots > self.spells
            or self.attributed_seconds > self.analysed_seconds + 1e-6
            or self.pitch_width_metres > self.pitch_length_metres
        ):
            raise ValueError("Inconsistent event summary")
        return self


class EventsRead(ReadModel):
    match_id: int
    video_id: int
    job_id: int
    summary: EventSummary
    teams: list[TeamEvents]
