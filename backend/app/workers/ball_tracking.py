"""Experimental ball tracking (Phase 16) on the existing durable job queue.

Pretrained COCO "sports ball" candidates are sampled at BALL_FRAME_STRIDE.
Those well outside the calibrated pitch, or at a spot where something stayed
still for a minute, are dropped; the rest are linked into one physically
plausible path and mapped to pitch metres with the saved calibration. Core
player analytics never depend on this job.
"""

import logging
import time

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.jobs import JobStatus, JobType
from app.cv.ball_detector import YoloBallDetector, tile_windows
from app.cv.ball_pipeline import (
    PitchFilter,
    StationaryFilter,
    map_ball,
    sample_ball_candidates,
)
from app.cv.ball_tracker import BallTrackParameters, track_ball
from app.cv.detector import DetectionError
from app.database.base import utc_now
from app.database.session import create_database_engine, create_session_factory
from app.models.football import Match
from app.models.media import MatchVideo, ProcessingJob
from app.schemas.ball import (
    STATIONARY_SPOTS_SHOWN,
    BallPosition,
    BallStationarySpot,
    BallSummary,
)
from app.services.ball_artifacts import BallArtifacts
from app.services.detection_inputs import current_calibration, snapshot
from app.services.domain_common import DomainError
from app.services.storage_service import StorageService
from app.workers.state import fail, transition

logger = logging.getLogger(__name__)
SAMPLING_SHARE = 90  # Progress percent reserved for decoding and detection.
UNSAFE_MAPPING = "Ball positions could not be mapped safely. Check the calibration."


class SupersededAttempt(Exception):
    pass


def track_match_ball(processing_job_id: int, attempt: int) -> None:
    settings = get_settings()
    engine = create_database_engine(settings.database_url)
    try:
        with create_session_factory(engine)() as session:
            if not transition(
                session,
                processing_job_id,
                attempt,
                expected=(JobStatus.QUEUED,),
                job_type=JobType.BALL_TRACKING,
                status=JobStatus.RUNNING,
                current_stage="loading_model",
                progress_percent=0,
                started_at=utc_now(),
                finished_at=None,
                error_message=None,
            ):
                return
            try:
                _track(session, processing_job_id, attempt, settings)
            except SupersededAttempt:
                session.rollback()
                logger.info(
                    "Ball-tracking attempt %s/%s is no longer active",
                    processing_job_id,
                    attempt,
                )
            except Exception as error:
                logger.exception("Ball tracking failed for job %s", processing_job_id)
                message = (
                    str(error)
                    if isinstance(error, DetectionError)
                    else error.detail
                    if isinstance(error, DomainError)
                    else "Ball tracking failed. Check worker logs and output "
                    "storage, then retry."
                )
                fail(session, processing_job_id, attempt, message, error)
                raise
    finally:
        engine.dispose()


def _inputs(session: Session, job_id: int):
    session.expire_all()
    job = session.get(ProcessingJob, job_id)
    assert job is not None
    match = session.get(Match, job.match_id)
    video = session.get(MatchVideo, job.video_id)
    if (
        match is None
        or video is None
        or not video.is_active
        or video.match_id != match.id
    ):
        raise DomainError(
            409, "The source video was replaced or is no longer available."
        )
    if match.is_archived or not match.club.is_active:
        raise DomainError(
            409, "Ball tracking requires an unarchived match in an active club."
        )
    calibration = current_calibration(session, match, video)
    if snapshot(calibration) != job.calibration_snapshot:
        raise DomainError(
            409,
            "The calibration changed after this job was queued. "
            "Retry with the current calibration.",
        )
    return job, video, calibration


def _running(session: Session, job_id: int, attempt: int, **values) -> None:
    if not transition(
        session, job_id, attempt, expected=(JobStatus.RUNNING,), **values
    ):
        raise SupersededAttempt


def parameters(settings: Settings, frame_width: int) -> BallTrackParameters:
    return BallTrackParameters(
        max_speed_px_per_second=settings.ball_max_speed_widths_per_second * frame_width,
        jitter_px=settings.ball_jitter_px,
        max_gap_seconds=settings.ball_max_gap_seconds,
        restart_penalty=settings.ball_restart_penalty,
        min_segment_detections=settings.ball_min_segment_detections,
    )


def _track(session: Session, job_id: int, attempt: int, settings: Settings) -> None:
    job, video, calibration = _inputs(session, job_id)
    match_id, video_id = job.match_id, video.id
    width, height = calibration.image_width, calibration.image_height
    provenance = snapshot(calibration)
    matrix = calibration.homography_matrix
    image_points = [(point["x"], point["y"]) for point in calibration.image_points]
    length = calibration.pitch_length_metres
    pitch_width = calibration.pitch_width_metres
    path = StorageService(settings).resolve(video.relative_storage_path)
    expected_size = video.file_size_bytes
    session.commit()  # Never hold a transaction across model download/inference.
    if not path.is_file() or path.stat().st_size != expected_size:
        raise DetectionError(
            "The stored source video is missing or changed. Upload it again."
        )
    margin = settings.ball_pitch_margin_metres
    try:  # Before the model loads, so a bad calibration fails at once.
        on_pitch = PitchFilter(matrix, image_points, length, pitch_width, margin)
    except ValueError as error:
        raise DetectionError(UNSAFE_MAPPING) from error
    stationary = StationaryFilter(
        settings.ball_stationary_seconds,
        settings.ball_stationary_radius_px,
        settings.ball_stationary_gap_seconds,
    )
    detector = YoloBallDetector(settings)
    _running(session, job_id, attempt, current_stage="detecting_ball")
    last_percent, last_update = -5, time.monotonic()

    def progress(decoded: int, total: int | None) -> None:
        nonlocal last_percent, last_update
        percent = (
            min(SAMPLING_SHARE, int(SAMPLING_SHARE * decoded / total)) if total else 0
        )
        now = time.monotonic()
        # At most one update per 5% or five seconds, also checking retry ownership.
        if percent >= last_percent + 5 or now - last_update >= 5:
            _running(session, job_id, attempt, progress_percent=percent)
            last_percent, last_update = percent, now

    sampling = sample_ball_candidates(
        path,
        detector,
        stride=settings.ball_frame_stride,
        image_width=width,
        image_height=height,
        pitch=on_pitch,
        stationary=stationary,
        limit=settings.ball_max_candidates,
        progress=progress,
    )
    _running(
        session,
        job_id,
        attempt,
        current_stage="tracking_ball",
        progress_percent=SAMPLING_SHARE,
    )
    tracker = parameters(settings, width)
    track = track_ball(sampling.frames, tracker)
    try:
        pitch = map_ball(
            track,
            matrix,
            image_points,
            length,
            pitch_width,
            settings.pitch_boundary_tolerance_metres,
        )
    except ValueError as error:
        raise DetectionError(UNSAFE_MAPPING) from error
    with BallArtifacts(settings, match_id, video_id, job_id, attempt) as artifact:
        counts = {"detected": 0, "interpolated": 0, "missing": 0}
        segments, mapped, inside = set(), 0, 0
        for observation, point in zip(track, pitch, strict=True):
            counts[observation.state] += 1
            if point is not None:
                segments.add(observation.segment)
                mapped += point.status != "unmapped"
                inside += point.status in ("inside", "near_boundary")
            artifact.write(
                "ball_positions",
                BallPosition(
                    frame_number=observation.frame_number,
                    timestamp_seconds=observation.timestamp_seconds,
                    state=observation.state,
                    pixel_x=observation.x,
                    pixel_y=observation.y,
                    pixel_size=observation.size,
                    confidence=observation.confidence,
                    segment=observation.segment,
                    pitch_x=point.x if point else None,
                    pitch_y=point.y if point else None,
                    pitch_status=point.status if point else None,
                ),
            )
        _running(session, job_id, attempt, current_stage="saving_ball")
        processed = len(track)
        located = counts["detected"] + counts["interpolated"]
        summary = BallSummary(
            processed_frames=processed,
            decoded_frames=sampling.decoded_frames,
            frame_stride=settings.ball_frame_stride,
            frame_width=width,
            frame_height=height,
            candidate_frames=sum(bool(frame.candidates) for frame in sampling.frames),
            total_candidates=sum(len(frame.candidates) for frame in sampling.frames),
            detected_frames=counts["detected"],
            interpolated_frames=counts["interpolated"],
            missing_frames=counts["missing"],
            segments=len(segments),
            mapped_frames=mapped,
            inside_frames=inside,
            timestamp_fallback_frames=sampling.timestamp_fallback_frames,
            coverage=located / processed if processed else 0,
            tiles_per_frame=len(tile_windows(width, height, settings.ball_tiling)),
            model=detector.model_name,
            device=detector.device,
            inference_image_size=settings.ball_image_size,
            confidence_threshold=settings.ball_confidence,
            max_candidates_per_frame=settings.ball_max_candidates,
            max_speed_px_per_second=tracker.max_speed_px_per_second,
            jitter_px=tracker.jitter_px,
            max_gap_seconds=tracker.max_gap_seconds,
            restart_penalty=tracker.restart_penalty,
            min_segment_detections=tracker.min_segment_detections,
            calibration_id=provenance["id"],
            calibration_updated_at=provenance["updated_at"],
            pitch_length_metres=length,
            pitch_width_metres=pitch_width,
            boundary_tolerance_metres=settings.pitch_boundary_tolerance_metres,
            pitch_margin_metres=margin,
            off_pitch_candidates=sampling.off_pitch_candidates,
            stationary_seconds=stationary.seconds,
            stationary_radius_px=stationary.radius_px,
            stationary_gap_seconds=stationary.gap_seconds,
            stationary_candidates=sum(
                spot.candidates for spot in sampling.stationary_spots
            ),
            stationary_spots=[
                BallStationarySpot.model_validate(spot)
                for spot in sampling.stationary_spots[:STATIONARY_SPOTS_SHOWN]
            ],
        )
        relative_path = artifact.publish()
        stored = {
            **summary.model_dump(mode="json"),
            "artifact_versions": artifact.versions(),
        }
        # The same Match lock used by calibration/video writes makes validation
        # and final job publication atomic with respect to those mutations.
        session.execute(
            update(Match)
            .where(Match.id == match_id)
            .values(id=Match.id, updated_at=Match.updated_at)
        )
        _inputs(session, job_id)
        if not path.is_file() or path.stat().st_size != expected_size:
            raise DetectionError("The stored source video changed during tracking.")
        warnings = [
            text
            for text in (
                "Nominal-FPS timestamps were used for some sampled frames."
                if sampling.timestamp_fallback_frames
                else None,
                f"The ball was located in {summary.coverage:.0%} of sampled frames. "
                "Small or distant balls are often missed; the result is partial."
                if summary.coverage < settings.ball_low_coverage_warning
                else None,
                # Full coverage alone does not show a correct track.
                f"Only {inside / mapped:.0%} of located ball positions are on the "
                "pitch; the track may follow another object. Check it before use."
                if mapped and inside < settings.ball_low_inside_warning * mapped
                else None,
            )
            if text
        ]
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
            ball_summary=stored,
            artifact_relative_path=relative_path,
            warning_message=" ".join(warnings) or None,
        )
        artifact.keep()
    logger.info(
        "Ball-tracking job %s completed: %s sampled frames, coverage %.2f",
        job_id,
        processed,
        summary.coverage,
    )
