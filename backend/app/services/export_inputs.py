"""What an annotated video export draws, and the snapshot that keeps it current."""

from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.cv.annotated_video import TrackLabel
from app.models.football import Match
from app.services.ball_service import BallSource, current_ball
from app.services.result_inputs import ResultSource, current_result
from app.services.team_assignment_service import assignment_query, tracking_version


@dataclass(frozen=True)
class ExportInputs:
    snapshot: dict
    tracking: ResultSource
    labels: dict[int, TrackLabel]
    ball: BallSource | None


def capture_export(
    session: Session, match: Match, settings: Settings, ball_trail: bool
) -> ExportInputs:
    """The current tracking result, its team labels and player links, and, for a
    ball trail, the current experimental ball track. Callers enforce access."""
    tracking = current_result(session, match, "tracking", settings)
    rows = session.scalars(
        assignment_query(match.id, tracking_version(tracking.version))
    ).all()
    labels = {
        row.track_id: TrackLabel(str(row.effective_team), row.player_name)
        for row in rows
    }
    ball = current_ball(session, match, settings) if ball_trail else None
    snapshot = {
        "format": "annotated_video_v1",
        "tracking": tracking.version,
        "labels": tracking_version(
            {
                str(track_id): [label.team, label.player_name]
                for track_id, label in labels.items()
            }
        ),
        "ball_trail": ball_trail,
        "ball": ball.version if ball else None,
    }
    return ExportInputs(snapshot, tracking, labels, ball)
