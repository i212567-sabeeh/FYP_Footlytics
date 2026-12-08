"""Queued annotated MP4: saved tracking boxes and labels drawn on the source frames."""

import csv
import logging
import time
from collections.abc import Iterator

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.jobs import JobStatus, JobType
from app.cv.annotated_video import (
    BallPoint,
    ExportError,
    FrameBox,
    group_frames,
    render,
    validate_mp4,
)
from app.cv.detector import DetectionError
from app.database.base import utc_now
from app.database.session import create_database_engine, create_session_factory
from app.models.football import Match
from app.models.media import ProcessingJob
from app.schemas.video_export import VideoExportSummary
from app.services.ball_service import BallSource, ball_rows
from app.services.domain_common import DomainError
from app.services.export_artifacts import VideoExportArtifact
from app.services.export_inputs import ExportInputs, capture_export
from app.services.result_inputs import ResultSource
from app.services.review_service import saved_boxes
from app.services.storage_service import StorageService
from app.services.tracking_inputs import file_version
from app.workers.state import fail, transition

logger = logging.getLogger(__name__)
CHANGED = (
    "The tracking result, team labels, player links or ball track changed after "
    "the export was queued. Retry to export the current results."
)
INVALID_TRACKS = "The saved tracking result is invalid or unavailable."
PROGRESS_SECONDS = 2.0
H264_WARNING = (
    "ffmpeg with H.264 (libx264) is unavailable, so the video uses MPEG-4 Part 2, "
    "which some players and browsers cannot open. Install ffmpeg with libx264 "
    "and regenerate for the widest support."
)
UNLABELLED_WARNING = (
    "Some drawn tracks have no current team assignment and use the neutral colour."
)


class SupersededAttempt(Exception):
    pass


def _running(session: Session, job_id: int, attempt: int, **values) -> None:
    if not transition(
        session,
        job_id,
        attempt,
        expected=(JobStatus.RUNNING,),
        job_type=JobType.VIDEO_EXPORT,
        **values,
    ):
        raise SupersededAttempt


def _progress(session: Session, job_id: int, attempt: int, **values) -> None:
    # End the read transaction first; a progress write needs none of its reads.
    session.commit()
    _running(session, job_id, attempt, **values)


def _inputs(
    session: Session, job_id: int, attempt: int, settings: Settings
) -> ExportInputs:
    session.expire_all()
    job = session.get(ProcessingJob, job_id)
    if job is None or job.attempt != attempt or job.status != JobStatus.RUNNING:
        raise SupersededAttempt
    match = session.get(Match, job.match_id)
    if match is None or match.is_archived or not match.club.is_active:
        raise DomainError(409, "Video export requires an active club and match.")
    snapshot = job.export_snapshot or {}
    inputs = capture_export(session, match, settings, bool(snapshot.get("ball_trail")))
    if inputs.tracking.video.id != job.video_id or inputs.snapshot != snapshot:
        raise DomainError(409, CHANGED)
    return inputs


def _boxes(source: ResultSource) -> Iterator[tuple[int, list[FrameBox]]]:
    try:
        yield from group_frames(
            (number, FrameBox(box.track_id, *box.bbox))
            for number, box in saved_boxes(source)
        )
    except (OSError, ValueError, TypeError, csv.Error):
        raise DomainError(409, INVALID_TRACKS) from None


def _balls(source: BallSource) -> Iterator[tuple[int, list[BallPoint]]]:
    # Missing positions are left out: their frames show no ball.
    for position in ball_rows(source):
        if position.state != "missing":
            yield (
                position.frame_number,
                [
                    BallPoint(
                        position.pixel_x,
                        position.pixel_y,
                        position.state == "interpolated",
                        position.segment,
                    )
                ],
            )


def _export(session: Session, job_id: int, attempt: int, settings: Settings) -> None:
    inputs = _inputs(session, job_id, attempt, settings)
    tracking, ball = inputs.tracking, inputs.ball
    assert tracking.tracking is not None
    match_id, video_id = tracking.job.match_id, tracking.video.id
    video_path = StorageService(settings).resolve(tracking.video.relative_storage_path)
    total = tracking.detection.decoded_frames
    frame_size = (tracking.tracking.frame_width, tracking.tracking.frame_height)
    stride = tracking.tracking.frame_stride
    tracking_job_id = tracking.job.id
    ball_job_id = ball.job.id if ball else None
    ball_stride = ball.summary.frame_stride if ball else 1
    _progress(
        session, job_id, attempt, current_stage="drawing_video", progress_percent=2
    )
    reported = time.monotonic()

    def progress(number: int) -> None:
        nonlocal reported
        if time.monotonic() - reported >= PROGRESS_SECONDS:
            reported = time.monotonic()
            _progress(
                session,
                job_id,
                attempt,
                current_stage="drawing_video",
                # Bounded: a longer decode than recorded fails after the loop.
                progress_percent=min(90, 2 + int(88 * (number + 1) / total)),
            )

    with VideoExportArtifact(settings, match_id, video_id, job_id, attempt) as artifact:
        result = render(
            video_path,
            artifact.temporary,
            expected_frames=total,
            frame_size=frame_size,
            observations=_boxes(tracking),
            stride=stride,
            labels=inputs.labels,
            ball=_balls(ball) if ball else None,
            ball_stride=ball_stride,
            max_width=settings.video_export_max_width,
            ffmpeg=settings.ffmpeg_path,
            progress=progress,
        )
        _progress(
            session,
            job_id,
            attempt,
            current_stage="validating_video",
            progress_percent=92,
        )
        size_bytes = validate_mp4(artifact.temporary, result.frame_count, result.size)
        drawn = result.tracks
        named = {track for track, label in inputs.labels.items() if label.player_name}
        summary = VideoExportSummary(
            generated_at=utc_now(),
            frame_count=result.frame_count,
            width=result.size[0],
            height=result.size[1],
            fps=result.fps,
            duration_seconds=result.frame_count / result.fps,
            codec=result.codec,
            size_bytes=size_bytes,
            tracking_job_id=tracking_job_id,
            tracks_drawn=len(drawn),
            labelled_tracks=len(drawn & inputs.labels.keys()),
            named_tracks=len(drawn & named),
            held_frames=result.held_frames,
            ball_trail=ball is not None,
            ball_job_id=ball_job_id,
            ball_frames=result.ball_frames,
        )
        warnings = []
        if result.codec != "h264":
            warnings.append(H264_WARNING)
        if summary.labelled_tracks < summary.tracks_drawn:
            warnings.append(UNLABELLED_WARNING)
        _progress(
            session,
            job_id,
            attempt,
            current_stage="publishing_video",
            progress_percent=96,
        )
        # Replacement, assignment correction, retries and publication share this lock.
        session.execute(
            update(Match)
            .where(Match.id == match_id)
            .values(id=Match.id, updated_at=Match.updated_at)
        )
        _inputs(session, job_id, attempt, settings)
        relative = artifact.publish()
        _inputs(session, job_id, attempt, settings)
        _running(
            session,
            job_id,
            attempt,
            status=JobStatus.COMPLETED_WITH_WARNINGS
            if warnings
            else JobStatus.COMPLETED,
            current_stage="completed",
            progress_percent=100,
            finished_at=utc_now(),
            export_summary={
                **summary.model_dump(mode="json"),
                "artifact_version": file_version(artifact.path),
            },
            artifact_relative_path=relative,
            warning_message=" ".join(warnings) or None,
        )
        artifact.keep()


def export_video(processing_job_id: int, attempt: int) -> None:
    settings = get_settings()
    engine = create_database_engine(settings.database_url)
    try:
        with create_session_factory(engine)() as session:
            if not transition(
                session,
                processing_job_id,
                attempt,
                expected=(JobStatus.QUEUED,),
                job_type=JobType.VIDEO_EXPORT,
                status=JobStatus.RUNNING,
                current_stage="loading_export_inputs",
                progress_percent=0,
                started_at=utc_now(),
                finished_at=None,
                error_message=None,
            ):
                return
            try:
                _export(session, processing_job_id, attempt, settings)
            except SupersededAttempt:
                session.rollback()
                logger.info(
                    "Video export attempt %s/%s superseded", processing_job_id, attempt
                )
            except Exception as error:
                logger.exception("Video export failed for job %s", processing_job_id)
                if isinstance(error, DomainError):
                    message = error.detail
                elif isinstance(error, (ExportError, DetectionError)):
                    # Curated messages, safe to show as they are.
                    message = str(error)
                else:
                    message = (
                        "Video export failed. Check the worker log, storage and "
                        "ffmpeg, then retry."
                    )
                fail(session, processing_job_id, attempt, message, error)
                raise
    finally:
        engine.dispose()
