"""The current experimental ball track: provenance checks, summary and pages."""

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
from app.models.football import Match
from app.models.media import MatchVideo, ProcessingJob
from app.models.user import User
from app.schemas.ball import BallPosition, BallRead, BallSummary
from app.schemas.football import Page
from app.services.analytics_artifacts import read_rows
from app.services.ball_artifacts import MODELS, BallArtifacts
from app.services.detection_inputs import current_calibration, snapshot
from app.services.domain_common import DomainError
from app.services.match_service import get_match
from app.services.result_inputs import SUCCESS
from app.services.storage_service import StorageService
from app.services.tracking_inputs import file_version

UNAVAILABLE = "The ball-tracking result is invalid or unavailable."


@dataclass(frozen=True)
class BallSource:
    job: ProcessingJob
    summary: BallSummary
    path: Path
    version: dict


def current_ball(session: Session, match: Match, settings: Settings) -> BallSource:
    """Validate the current ball track; callers enforce access first."""
    video = session.scalar(
        select(MatchVideo).where(
            MatchVideo.match_id == match.id, MatchVideo.is_active.is_(True)
        )
    )
    if video is None:
        raise DomainError(409, "No active match video is available.")
    calibration = snapshot(current_calibration(session, match, video))
    job = session.scalar(
        select(ProcessingJob)
        .where(
            ProcessingJob.match_id == match.id,
            ProcessingJob.video_id == video.id,
            ProcessingJob.job_type == JobType.BALL_TRACKING,
            ProcessingJob.status.in_(SUCCESS),
        )
        .order_by(ProcessingJob.finished_at.desc(), ProcessingJob.id.desc())
    )
    if job is None:
        raise DomainError(409, "No ball tracking results are available yet.")
    if job.calibration_snapshot != calibration:
        raise DomainError(
            409, "Ball tracking is stale. Track the ball with the current calibration."
        )
    try:
        summary = BallSummary.model_validate(job.ball_summary)
        if (
            summary.calibration_id != calibration["id"]
            or summary.calibration_updated_at != calibration["updated_at"]
            or (summary.frame_width, summary.frame_height)
            != (calibration["image_width"], calibration["image_height"])
        ):
            raise ValueError("Inconsistent ball provenance")
        prefix = (
            f"{BallArtifacts.prefix}/matches/{match.id}/"
            f"videos/{job.video_id}/jobs/{job.id}/"
        )
        relative = job.artifact_relative_path or ""
        if not re.fullmatch(rf"{prefix}attempt-{job.attempt}-[0-9a-f]{{32}}", relative):
            raise ValueError("Invalid bundle location")
        versions = job.ball_summary["artifact_versions"]
        if set(versions) != set(MODELS):
            raise ValueError("Incomplete artifact manifest")
        path = StorageService(settings).resolve(f"{relative}/ball_positions.csv")
        if file_version(path) != versions["ball_positions"]:
            raise ValueError("Changed artifact")
        with path.open(newline="", encoding="utf-8") as stream:
            if tuple(next(csv.reader([stream.readline(4096)]), ())) != tuple(
                BallPosition.model_fields
            ):
                raise ValueError("Invalid ball columns")
    except (OSError, ValueError, TypeError, KeyError, csv.Error):
        raise DomainError(409, UNAVAILABLE) from None
    version = {
        "job_id": job.id,
        "attempt": job.attempt,
        "artifact": relative,
        "artifact_versions": versions,
        "calibration": calibration,
    }
    return BallSource(job, summary, path, version)


def ball_rows(source: BallSource):
    """Every stored position, in frame order; damaged rows make it unavailable."""
    try:
        yield from read_rows(source.path, "ball_positions", MODELS)
    except (OSError, ValueError, TypeError, KeyError, csv.Error):
        raise DomainError(409, UNAVAILABLE) from None


def _readable(session: Session, user: User, match_id: int, settings: Settings):
    if not user.is_active or not has_roles(user, STAFF_ROLES):
        raise DomainError(403, "Staff access is required for ball tracking.")
    return current_ball(session, get_match(session, user, match_id), settings)


def get_ball(
    session: Session, user: User, match_id: int, settings: Settings
) -> BallRead:
    source = _readable(session, user, match_id, settings)
    return BallRead(
        match_id=match_id,
        video_id=source.job.video_id,
        job_id=source.job.id,
        summary=source.summary,
    )


def get_positions(
    session: Session,
    user: User,
    match_id: int,
    settings: Settings,
    offset: int,
    limit: int,
) -> Page[BallPosition]:
    source = _readable(session, user, match_id, settings)
    with closing(ball_rows(source)) as rows:
        items = list(islice(rows, offset, offset + limit))
    return Page[BallPosition](
        items=items,
        total=source.summary.processed_frames,
        offset=offset,
        limit=limit,
    )
