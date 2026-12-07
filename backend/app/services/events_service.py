"""The current experimental match events: provenance checks, totals and pages."""

import csv
import re
from contextlib import closing
from dataclasses import dataclass
from itertools import islice
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth.club_access import STAFF_ROLES, has_roles
from app.core.config import Settings
from app.core.jobs import JobType
from app.models.media import ProcessingJob
from app.models.user import User
from app.schemas.events import (
    EventsRead,
    EventSummary,
    EventType,
    MatchEvent,
    PossessionSpell,
    TeamEvents,
)
from app.schemas.football import Page
from app.services.analytics_artifacts import read_rows
from app.services.domain_common import DomainError
from app.services.event_artifacts import MODELS, EventArtifacts
from app.services.event_inputs import current_event_inputs
from app.services.match_service import get_match
from app.services.result_inputs import SUCCESS
from app.services.storage_service import StorageService
from app.services.tracking_inputs import file_version

UNAVAILABLE = "The match-event result is invalid or unavailable."


@dataclass(frozen=True)
class EventSource:
    job: ProcessingJob
    summary: EventSummary
    paths: dict[str, Path]


def _current(
    session: Session, user: User, match_id: int, settings: Settings
) -> EventSource:
    if not user.is_active or not has_roles(user, STAFF_ROLES):
        raise DomainError(403, "Staff access is required for match events.")
    inputs = current_event_inputs(session, get_match(session, user, match_id), settings)
    job = session.scalar(
        select(ProcessingJob)
        .where(
            ProcessingJob.match_id == match_id,
            ProcessingJob.video_id == inputs.ball.job.video_id,
            ProcessingJob.job_type == JobType.MATCH_EVENTS,
            ProcessingJob.status.in_(SUCCESS),
        )
        .order_by(ProcessingJob.finished_at.desc(), ProcessingJob.id.desc())
    )
    if job is None:
        raise DomainError(409, "No match events are available yet.")
    if (
        job.ball_snapshot != inputs.ball.version
        or job.trajectory_snapshot != inputs.trajectories.version
        or job.assignment_snapshot != inputs.assignment_version
    ):
        raise DomainError(
            409,
            "Match events are stale. Infer them again from the current ball "
            "track, trajectories and team assignments.",
        )
    try:
        summary = EventSummary.model_validate(job.event_summary)
        if (
            summary.ball_job_id != inputs.ball.job.id
            or summary.ball_attempt != inputs.ball.job.attempt
            or summary.trajectory_job_id != inputs.trajectories.job.id
            or summary.trajectory_attempt != inputs.trajectories.job.attempt
            or summary.analysed_frames != inputs.ball.summary.processed_frames
        ):
            raise ValueError("Inconsistent event provenance")
        prefix = (
            f"{EventArtifacts.prefix}/matches/{match_id}/"
            f"videos/{job.video_id}/jobs/{job.id}/"
        )
        relative = job.artifact_relative_path or ""
        if not re.fullmatch(rf"{prefix}attempt-{job.attempt}-[0-9a-f]{{32}}", relative):
            raise ValueError("Invalid bundle location")
        versions = job.event_summary["artifact_versions"]
        if set(versions) != set(MODELS):
            raise ValueError("Incomplete artifact manifest")
        storage, paths = StorageService(settings), {}
        for name, model in MODELS.items():
            path = storage.resolve(f"{relative}/{name}.csv")
            if file_version(path) != versions[name]:
                raise ValueError("Changed artifact")
            with path.open(newline="", encoding="utf-8") as stream:
                if tuple(next(csv.reader([stream.readline(4096)]), ())) != tuple(
                    model.model_fields
                ):
                    raise ValueError("Invalid event columns")
            paths[name] = path
    except (OSError, ValueError, TypeError, KeyError, csv.Error):
        raise DomainError(409, UNAVAILABLE) from None
    return EventSource(job, summary, paths)


def _rows(source: EventSource, name: str):
    try:
        yield from read_rows(source.paths[name], name, MODELS)
    except (OSError, ValueError, TypeError, KeyError, csv.Error):
        raise DomainError(409, UNAVAILABLE) from None


def _teams(source: EventSource) -> list[TeamEvents]:
    with closing(_rows(source, "team_events")) as rows:
        teams = list(islice(rows, 3))
    summary = source.summary
    if (
        [row.team for row in teams] != ["team_a", "team_b"]
        or sum(row.spells for row in teams) != summary.spells
        or sum(row.passes for row in teams) != summary.passes
        or sum(row.turnovers_lost for row in teams) != summary.turnovers
        or sum(row.turnovers_won for row in teams) != summary.turnovers
        or sum(row.shots for row in teams) != summary.shots
    ):
        raise DomainError(409, UNAVAILABLE)
    return teams


def get_events(
    session: Session, user: User, match_id: int, settings: Settings
) -> EventsRead:
    source = _current(session, user, match_id, settings)
    return EventsRead(
        match_id=match_id,
        video_id=source.job.video_id,
        job_id=source.job.id,
        summary=source.summary,
        teams=_teams(source),
    )


def get_event_items(
    session: Session,
    user: User,
    match_id: int,
    settings: Settings,
    event_type: EventType | None,
    offset: int,
    limit: int,
) -> Page[MatchEvent]:
    source = _current(session, user, match_id, settings)
    summary = source.summary
    totals = {
        "pass": summary.passes,
        "turnover": summary.turnovers,
        "shot": summary.shots,
    }
    with closing(_rows(source, "match_events")) as rows:
        wanted = (
            row for row in rows if event_type is None or row.event_type == event_type
        )
        items = list(islice(wanted, offset, offset + limit))
    return Page[MatchEvent](
        items=items,
        total=totals[event_type] if event_type else sum(totals.values()),
        offset=offset,
        limit=limit,
    )


def get_spells(
    session: Session,
    user: User,
    match_id: int,
    settings: Settings,
    offset: int,
    limit: int,
) -> Page[PossessionSpell]:
    source = _current(session, user, match_id, settings)
    with closing(_rows(source, "possession_spells")) as rows:
        items = list(islice(rows, offset, offset + limit))
    return Page[PossessionSpell](
        items=items, total=source.summary.spells, offset=offset, limit=limit
    )
