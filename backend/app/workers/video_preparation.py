"""Reopen and verify the stored source without performing football analysis."""

import logging
from dataclasses import asdict

from rq.utils import now as rq_now
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.jobs import JobStatus, JobType
from app.database.base import utc_now
from app.database.session import create_database_engine, create_session_factory
from app.models.media import MatchVideo, ProcessingJob
from app.services.domain_common import DomainError
from app.services.storage_service import StorageService
from app.services.video_inspection import inspect_video
from app.workers.state import TIME_LIMIT_MESSAGE
from app.workers.state import fail as _fail
from app.workers.state import transition as _transition

logger = logging.getLogger(__name__)


def prepare_video(processing_job_id: int, attempt: int) -> None:
    """RQ entrypoint: identifiers only; this process owns its database resources.

    Percentages denote verified preparation milestones, not frames analyzed:
    claimed (10), source exists (25), metadata/frame verified (80), saved (100).
    Conditional claims make duplicate and stale retry deliveries harmless.
    """
    settings = get_settings()
    engine = create_database_engine(settings.database_url)
    try:
        with create_session_factory(engine)() as session:
            if not _transition(
                session,
                processing_job_id,
                attempt,
                expected=(JobStatus.QUEUED,),
                job_type=JobType.VIDEO_PREPARATION,
                status=JobStatus.RUNNING,
                current_stage="checking_source",
                progress_percent=10,
                started_at=utc_now(),
                finished_at=None,
                error_message=None,
            ):
                return
            logger.info("Worker started processing job %s", processing_job_id)
            try:
                _prepare(session, processing_job_id, attempt, settings)
            except Exception as error:
                safe_message = (
                    error.detail
                    if isinstance(error, DomainError)
                    else (
                        "Video preparation failed. Retry, or contact an "
                        "administrator if it continues."
                    )
                )
                logger.exception(
                    "Video preparation failed for job %s", processing_job_id
                )
                _fail(session, processing_job_id, attempt, safe_message, error)
                raise
    finally:
        engine.dispose()


def _prepare(session: Session, job_id: int, attempt: int, settings) -> None:
    job = session.get(ProcessingJob, job_id)
    assert job is not None
    video = session.get(MatchVideo, job.video_id)
    if video is None or not video.is_active or video.match_id != job.match_id:
        raise DomainError(
            409, "The source video was replaced or is no longer available."
        )
    video_id, expected_size = video.id, video.file_size_bytes
    path = StorageService(settings).resolve(video.relative_storage_path)
    session.commit()  # Release the read transaction before filesystem/decoder work.
    if not path.is_file():
        raise DomainError(422, "The stored source video is missing. Upload it again.")
    if path.stat().st_size != expected_size:
        raise DomainError(422, "The stored source video changed. Upload it again.")
    if not _transition(
        session,
        job_id,
        attempt,
        expected=(JobStatus.RUNNING,),
        current_stage="validating_video",
        progress_percent=25,
    ):
        return
    metadata = inspect_video(path, settings)
    if not _transition(
        session,
        job_id,
        attempt,
        expected=(JobStatus.RUNNING,),
        current_stage="saving_metadata",
        progress_percent=80,
    ):
        return
    status = (
        JobStatus.COMPLETED_WITH_WARNINGS
        if metadata.warning_message
        else JobStatus.COMPLETED
    )
    # The job outcome and any metadata change commit together: an attempt that
    # was abandoned meanwhile must not write to the video row.
    if not _transition(
        session,
        job_id,
        attempt,
        expected=(JobStatus.RUNNING,),
        status=status,
        current_stage="completed",
        progress_percent=100,
        finished_at=utc_now(),
        warning_message=metadata.warning_message,
        error_message=None,
        commit=False,
    ):
        session.rollback()
        return
    # The active job blocks API replacement. Keep the row predicate as an extra
    # guard if a source is retired by a future internal maintenance operation.
    fields = asdict(metadata)
    stored = session.execute(
        select(*(getattr(MatchVideo, name) for name in fields)).where(
            MatchVideo.id == video_id, MatchVideo.is_active.is_(True)
        )
    ).one_or_none()
    if stored is None:
        raise DomainError(409, "The source video was replaced during preparation.")
    # Tracking-based result versions include video.updated_at, so only a real
    # metadata change may move it; identical re-inspection keeps results current.
    changes = {
        name: value for name, value in fields.items() if getattr(stored, name) != value
    }
    if changes:
        session.execute(
            update(MatchVideo)
            .where(MatchVideo.id == video_id)
            .values(**changes, updated_at=utc_now())
        )
    session.commit()
    logger.info("Processing job %s completed with status %s", job_id, status)


def _record_external_failure(
    job, error: BaseException | None = None, *, timed_out: bool = False
) -> None:
    """RQ timeout/worker-failure hook also creates its own database session."""
    job_id = job.kwargs.get("processing_job_id")
    attempt = job.kwargs.get("attempt")
    if not isinstance(job_id, int) or not isinstance(attempt, int):
        return
    message = (
        TIME_LIMIT_MESSAGE
        if timed_out
        else "The processing worker stopped before completion. Retry the job."
    )
    engine = create_database_engine(get_settings().database_url)
    try:
        with create_session_factory(engine)() as session:
            _fail(session, job_id, attempt, message, error)
    finally:
        engine.dispose()


def _past_time_limit(job) -> bool:
    """Whether the horse had run for its whole RQ time limit when it was lost.

    RQ's monitor stamps started_at and kills a horse 60 s past the limit, passing
    no exit status, so elapsed time is the only evidence of a time-limit stop.
    """
    timeout, started = getattr(job, "timeout", None), getattr(job, "started_at", None)
    if not isinstance(timeout, int | float) or timeout <= 0 or started is None:
        return False
    return (rq_now() - started).total_seconds() >= timeout


def record_rq_failure(
    job, connection, exception_type, exception_value, traceback
) -> None:
    # A time limit that fires outside the job's own handler reaches RQ instead.
    _record_external_failure(job, exception_value)


def record_workhorse_failure(job, retpid, ret_val, rusage) -> None:
    _record_external_failure(job, timed_out=_past_time_limit(job))
