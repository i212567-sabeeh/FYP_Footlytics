"""Attempt-specific possession spells, events and team totals, as one CSV bundle."""

from app.schemas.events import MatchEvent, PossessionSpell, TeamEvents
from app.services.analytics_artifacts import AnalyticsArtifacts

MODELS = {
    "possession_spells": PossessionSpell,
    "match_events": MatchEvent,
    "team_events": TeamEvents,
}


class EventArtifacts(AnalyticsArtifacts):
    models = MODELS
    prefix = "events"
