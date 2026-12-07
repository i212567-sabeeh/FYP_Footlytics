"""Exact ball, trajectory and effective assignment inputs for Phase 17 events."""

from dataclasses import dataclass

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.football import Match
from app.services.ball_service import BallSource, current_ball
from app.services.domain_common import DomainError
from app.services.tactics_inputs import current_tactics_inputs
from app.services.trajectory_service import TrajectorySource


@dataclass(frozen=True)
class EventInputs:
    ball: BallSource
    trajectories: TrajectorySource
    assignments: dict[int, str]
    assignment_version: dict


def current_event_inputs(
    session: Session, match: Match, settings: Settings
) -> EventInputs:
    """Validate current provenance; callers enforce access before using this helper."""
    tactics = current_tactics_inputs(session, match, settings)
    ball = current_ball(session, match, settings)
    trajectories = tactics.trajectories
    if (
        ball.job.video_id != trajectories.job.video_id
        or ball.summary.pitch_length_metres != trajectories.summary.pitch_length_metres
        or ball.summary.pitch_width_metres != trajectories.summary.pitch_width_metres
    ):
        raise DomainError(
            409,
            "The ball track and the player trajectories do not share one video "
            "and pitch. Track the ball and clean trajectories again.",
        )
    return EventInputs(
        ball, trajectories, tactics.assignments, tactics.assignment_version
    )
