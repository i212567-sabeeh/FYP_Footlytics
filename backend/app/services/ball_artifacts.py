"""Attempt-specific ball positions, published as one immutable CSV bundle."""

from app.schemas.ball import BallPosition
from app.services.analytics_artifacts import AnalyticsArtifacts

MODELS = {"ball_positions": BallPosition}


class BallArtifacts(AnalyticsArtifacts):
    models = MODELS
    prefix = "ball"
