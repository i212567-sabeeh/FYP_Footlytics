"""Presentation data read from already published analytics; no metric calculations."""

from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.user import User
from app.schemas.calibration import CalibrationQualityRead
from app.schemas.linked_players import LinkedPlayerAnalytics
from app.schemas.player_analytics import (
    TrackAnalytics,
    TrackCoverageSummary,
    TrackHeatmapRead,
)
from app.schemas.team_analytics import TeamTacticalSummary
from app.services import calibration_service, linked_player_service
from app.services import player_analytics_service as player_service
from app.services import team_analytics_service as team_service
from app.services.domain_common import DomainError
from app.services.report_inputs import ReportInputs

# The track table lists tracks observed at least SHORT_FRAGMENT_SECONDS (up to
# TRACK_TABLE_LIMIT, longest first). If fewer qualify, the longest
# TRACK_TABLE_MINIMUM tracks are listed so a poor result is still shown. Every
# track stays in the CSV export and in the coverage counts.
TRACK_TABLE_LIMIT = 50
TRACK_TABLE_MINIMUM = 10


@dataclass(frozen=True)
class ReportData:
    metadata: dict
    generated_at: datetime
    assignments: dict[int, str] | None
    players: list[TrackAnalytics] | None
    teams: list[TeamTacticalSummary] | None
    heatmaps: list[TrackHeatmapRead]
    unavailable: dict[str, str]
    source_jobs: dict[str, int]
    sprint_threshold_mps: float | None
    sprint_min_duration_seconds: float | None
    heatmap_limit: int
    # From the saved analytics summary; 0 means every consecutive observation.
    speed_window_seconds: float | None = None
    coverage: TrackCoverageSummary | None = None
    calibration: CalibrationQualityRead | None = None
    # Usable positions on Team A/B tracks vs all usable positions (tactics input).
    assigned_positions: tuple[int, int] | None = None
    # Track ID to "manual", "user_seeded" or "automatic" label provenance.
    label_sources: dict[int, str] | None = None
    # Staff links: Track ID to player name, and per-player totals.
    player_names: dict[int, str] | None = None
    linked_players: list[LinkedPlayerAnalytics] | None = None


def longest_observed(rows: list[TrackAnalytics]) -> list[TrackAnalytics]:
    """Tracks by observed (active) duration, longest first; ties by Track ID.
    A presentation order for coverage, never a performance ranking."""
    return sorted(rows, key=lambda row: (-row.active_duration_seconds, row.track_id))


def table_selection(rows: list[TrackAnalytics]) -> list[TrackAnalytics]:
    ordered = longest_observed(rows)
    long_enough = [
        row
        for row in ordered
        if row.active_duration_seconds >= player_service.SHORT_FRAGMENT_SECONDS
    ]
    if len(long_enough) >= TRACK_TABLE_MINIMUM:
        return long_enough[:TRACK_TABLE_LIMIT]
    return ordered[:TRACK_TABLE_MINIMUM]


def read_players(inputs: ReportInputs) -> list[TrackAnalytics] | None:
    if inputs.players is None:
        return None
    with closing(player_service._rows(inputs.players, "players")) as rows:
        result = list(rows)
    ids = [row.track_id for row in result]
    if len(result) != inputs.players.summary.unique_tracks or ids != sorted(set(ids)):
        raise DomainError(
            409, "The player analytics summary is invalid or unavailable."
        )
    return result


def load_report_data(
    inputs: ReportInputs,
    generated_at: datetime,
    session: Session,
    user: User,
    settings: Settings,
    progress: Callable[[int, int], None],
) -> ReportData:
    players = read_players(inputs)
    teams = team_service._summaries(inputs.tactics) if inputs.tactics else None
    heatmaps = []
    # The longest-observed tracks: meaningful coverage, not early Track IDs.
    selected = [
        row
        for row in longest_observed(players or [])
        if row.active_duration_seconds > 0
    ][: settings.report_heatmap_limit]
    for index, row in enumerate(selected, 1):
        heatmaps.append(
            player_service.get_heatmap(
                session, user, inputs.metadata["match_id"], row.track_id, settings
            )
        )
        progress(index, len(selected))
    summary = inputs.players.summary if inputs.players else None
    coverage = (
        player_service.summarize_coverage(players, inputs.players)
        if players is not None and inputs.players is not None
        else None
    )
    calibration = calibration_service.get_calibration(
        session, user, inputs.metadata["match_id"]
    )
    tactics = inputs.tactics.summary if inputs.tactics else None
    linked = (
        linked_player_service.summarize(
            inputs.players,
            inputs.links,
            inputs.people,
            {
                row.track_id: row
                for row in players
                if row.track_id in inputs.player_names
            },
        )
        if inputs.links and inputs.players is not None and players is not None
        else None
    )
    return ReportData(
        inputs.metadata,
        generated_at,
        inputs.assignments,
        players,
        teams,
        heatmaps,
        inputs.unavailable,
        {
            name: source.job.id
            for name, source in (
                ("Player analytics", inputs.players),
                ("Team tactics", inputs.tactics),
            )
            if source
        },
        summary.sprint_speed_threshold_mps if summary else None,
        summary.sprint_min_duration_seconds if summary else None,
        settings.report_heatmap_limit,
        summary.speed_window_seconds if summary else None,
        coverage,
        calibration_service.calibration_quality(calibration) if calibration else None,
        (tactics.assigned_rows, tactics.usable_rows) if tactics else None,
        inputs.label_sources,
        inputs.player_names or None,
        linked,
    )
