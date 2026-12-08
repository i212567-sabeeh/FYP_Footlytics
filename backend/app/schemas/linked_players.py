"""Staff-linked players: totals over the CV tracks staff named, nothing inferred."""

from typing import Annotated, Literal

from pydantic import Field

from app.core.teams import TrackTeam
from app.schemas.football import Identifier, ReadModel
from app.schemas.player_analytics import (
    Count,
    Nonnegative,
    ObservationCoverage,
    PathInterval,
    Positive,
)


class LinkablePlayer(ReadModel):
    """An active club player in Team A's or Team B's active squad."""

    player_id: Identifier
    player_name: str
    # Squad teams of this match the player belongs to, Team A first.
    teams: list[TrackTeam]
    shirt_number: Annotated[int, Field(ge=1, le=99)] | None


class LinkedPlayerAnalytics(LinkablePlayer, ObservationCoverage):
    # Every current track linked to the player, and those in the analytics.
    track_ids: list[Identifier]
    analyzed_track_ids: list[Identifier]
    active_duration_seconds: Nonnegative
    total_distance_metres: Nonnegative
    average_speed_kmh: Nonnegative | None
    max_speed_kmh: Nonnegative | None
    peak_speed_kmh: Nonnegative | None
    sprint_count: Count
    sprint_distance_metres: Nonnegative
    # Linked tracks with a run long enough to decide whether a sprint occurred.
    sprint_eligible_tracks: Count
    first_timestamp: Nonnegative | None
    last_timestamp: Nonnegative | None
    # Linked tracks measured at the same moment; at most one can be this player.
    simultaneous_track_pairs: list[tuple[Identifier, Identifier]]


class LinkedPlayersRead(ReadModel):
    match_id: int
    video_id: int
    job_id: int
    trajectory_job_id: int
    video_duration_seconds: Positive | None
    items: list[LinkedPlayerAnalytics]


class OccupancyCell(ReadModel):
    x_bin: Count
    y_bin: Count
    x_min: Nonnegative
    x_max: Positive
    y_min: Nonnegative
    y_max: Positive
    occupancy_seconds: Positive
    occupancy_fraction: Annotated[float, Field(gt=0, le=1, allow_inf_nan=False)]


class LinkedPlayerResult(ObservationCoverage):
    match_id: int
    video_id: int
    job_id: int
    trajectory_job_id: int
    player_id: Identifier
    player_name: str
    track_ids: list[Identifier]
    pitch_length_metres: Positive
    pitch_width_metres: Positive


class PlayerHeatmapRead(LinkedPlayerResult):
    bins_x: int
    bins_y: int
    method: Literal["interval_start_time_weighted"] = "interval_start_time_weighted"
    total_occupancy_seconds: Nonnegative
    # Linked tracks' occupancy added per cell; omitted cells have zero occupancy.
    cells: list[OccupancyCell]


class PlayerPathRead(LinkedPlayerResult):
    sprint_speed_threshold_mps: Positive
    measured_interval_count: Count
    total_distance_metres: Nonnegative
    active_duration_seconds: Nonnegative
    method: Literal["measured_intervals_v1"] = "measured_intervals_v1"
    # Every linked track's measured intervals, in time order.
    intervals: list[PathInterval]
