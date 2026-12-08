"""Protected current annotated video: status and the file, never a stale one."""

import re
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.jobs import JobStatus, JobType
from app.models.football import Match
from app.models.media import ProcessingJob
from app.models.user import User
from app.schemas.video_export import VideoExportStatus, VideoExportSummary
from app.services.ball_service import current_ball
from app.services.domain_common import DomainError
from app.services.export_artifacts import export_location
from app.services.export_inputs import capture_export
from app.services.report_inputs import reader_match
from app.services.storage_service import StorageService
from app.services.tracking_inputs import file_version


def _artifact(
    job: ProcessingJob, settings: Settings
) -> tuple[Path, VideoExportSummary] | None:
    relative = job.artifact_relative_path or ""
    location = export_location(job.match_id, job.video_id, job.id)
    if not re.fullmatch(
        rf"{location}/attempt-{job.attempt}-[0-9a-f]{{32}}\.mp4", relative
    ):
        return None
    try:
        summary = VideoExportSummary.model_validate(job.export_summary)
        path = StorageService(settings).resolve(relative)
        if (
            not path.is_file()
            or file_version(path) != job.export_summary.get("artifact_version")
            or path.stat().st_size != summary.size_bytes
        ):
            return None
        return path, summary
    except (OSError, ValueError, ValidationError, DomainError):
        return None


def is_current(
    session: Session, match: Match, settings: Settings, job: ProcessingJob
) -> bool:
    """Whether the export still shows the current tracking result and labels."""
    snapshot = job.export_snapshot or {}
    try:
        current = capture_export(
            session, match, settings, bool(snapshot.get("ball_trail"))
        )
    except DomainError as error:
        if error.status_code != 409:
            raise
        return False  # The result it drew is no longer current.
    return current.snapshot == snapshot


def _ball_available(session: Session, match: Match, settings: Settings) -> bool:
    try:
        current_ball(session, match, settings)
    except DomainError as error:
        if error.status_code != 409:
            raise
        return False
    return True


def _status(
    session: Session, user: User, match_id: int, settings: Settings
) -> tuple[VideoExportStatus, Path | None]:
    match = reader_match(session, user, match_id)
    job = session.scalar(
        select(ProcessingJob)
        .where(
            ProcessingJob.match_id == match_id,
            ProcessingJob.job_type == JobType.VIDEO_EXPORT,
            ProcessingJob.status.in_(
                (JobStatus.COMPLETED, JobStatus.COMPLETED_WITH_WARNINGS)
            ),
        )
        .order_by(ProcessingJob.finished_at.desc(), ProcessingJob.id.desc())
    )
    ball = _ball_available(session, match, settings)
    if job is None:
        return VideoExportStatus(
            available=False, current=False, stale=False, ball_available=ball
        ), None
    artifact = _artifact(job, settings)
    current = artifact is not None and is_current(session, match, settings, job)
    return VideoExportStatus(
        available=artifact is not None,
        current=current,
        stale=not current,
        job_id=job.id,
        summary=artifact[1] if artifact else None,
        ball_available=ball,
    ), artifact[0] if current else None


def export_status(
    session: Session, user: User, match_id: int, settings: Settings
) -> VideoExportStatus:
    return _status(session, user, match_id, settings)[0]


def export_file(
    session: Session, user: User, match_id: int, settings: Settings
) -> Path:
    status, path = _status(session, user, match_id, settings)
    if path is None:
        if status.job_id is None:
            message = "Generate an annotated video before downloading it."
        elif not status.available:
            message = "The saved annotated video is missing or damaged. Regenerate it."
        else:
            message = (
                "The tracking result, team labels or player links have changed. "
                "Regenerate the annotated video to download it."
            )
        raise DomainError(409, message)
    return path
