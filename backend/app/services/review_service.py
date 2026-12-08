"""Protected, current detection/tracking summaries and bounded single-frame review."""

import csv
import math
import time
from collections.abc import Iterator
from dataclasses import replace
from datetime import datetime
from typing import TextIO

import cv2
from sqlalchemy.orm import Session

from app.auth.club_access import STAFF_ROLES, has_roles
from app.core.config import Settings
from app.cv.detector import is_reported
from app.cv.preview import PreviewBox, annotate_frame
from app.models.team_assignment import TrackTeamAssignment
from app.models.user import User
from app.schemas.review import (
    DetectionReviewSummary,
    ReviewBox,
    ReviewBoxes,
    TrackAppearances,
    TrackingReviewSummary,
)
from app.services.detection_artifacts import COLUMNS as DETECTION_COLUMNS
from app.services.domain_common import DomainError
from app.services.frame_service import CalibrationFrame, extract_frame
from app.services.match_service import get_match
from app.services.result_inputs import ResultKind as ReviewKind
from app.services.result_inputs import ResultSource as ReviewSource
from app.services.result_inputs import current_result
from app.services.team_assignment_service import assignment_query, tracking_version
from app.services.tracking_artifacts import COLUMNS as TRACKING_COLUMNS

INVALID_FRAME = "Choose a processed frame within the result range and sampling stride."
CHANGED = "The reviewed result changed. Refresh the review before loading a frame."


def _source(
    session: Session, user: User, match_id: int, kind: ReviewKind, settings: Settings
) -> ReviewSource:
    if not user.is_active or not has_roles(user, STAFF_ROLES):
        raise DomainError(403, "Staff access is required for computer vision review.")
    return current_result(session, get_match(session, user, match_id), kind, settings)


def get_summary(
    session: Session, user: User, match_id: int, kind: ReviewKind, settings: Settings
) -> DetectionReviewSummary | TrackingReviewSummary:
    source = _source(session, user, match_id, kind, settings)
    data = source.detection
    common = dict(
        job_id=source.job.id,
        job_updated_at=source.job.updated_at,
        status=source.job.status,
        video_id=source.video.id,
        processed_frames=data.processed_frames,
        frame_stride=data.frame_stride,
        first_frame=0,
        last_frame=(data.processed_frames - 1) * data.frame_stride,
        frame_width=data.frame_width,
        frame_height=data.frame_height,
    )
    if source.tracking:
        return TrackingReviewSummary(
            **common,
            unique_tracks=source.tracking.unique_tracks,
            tracked_rows=source.tracking.total_track_rows,
            average_visible_tracks_per_frame=source.tracking.total_track_rows
            / data.processed_frames,
        )
    return DetectionReviewSummary(
        **common,
        total_detections=data.total_detections,
        average_detections_per_processed_frame=data.total_detections
        / data.processed_frames,
    )


def _check_frame(source: ReviewSource, requested: int) -> None:
    data = source.detection
    if not 0 <= requested < data.decoded_frames or requested % data.frame_stride:
        raise DomainError(422, INVALID_FRAME)


def _rows(
    stream: TextIO, source: ReviewSource, timeout: float, slow: str
) -> Iterator[tuple[int, dict[str, str]]]:
    """Each saved row with its frame number, after the checks every review read
    shares. Reading to the end also checks that no summarized row is missing."""
    data = source.detection
    deadline = time.monotonic() + timeout
    reader = csv.DictReader(stream)
    expected = TRACKING_COLUMNS if source.tracking else DETECTION_COLUMNS
    if tuple(reader.fieldnames or ()) != expected:
        raise ValueError("Changed header")
    previous, timestamp, rows_seen = -1, -1.0, 0
    for row in reader:
        rows_seen += 1
        if time.monotonic() > deadline:
            raise DomainError(422, slow)
        if len(row) != len(expected) or any(value is None for value in row.values()):
            raise ValueError("Invalid row")
        number, seconds = int(row["frame_number"]), float(row["timestamp_seconds"])
        if (
            number < previous
            or not 0 <= number < data.decoded_frames
            or number % data.frame_stride
            or not math.isfinite(seconds)
            or seconds < 0
            or (number == previous and seconds != timestamp)
            or (number > previous and seconds < timestamp)
        ):
            raise ValueError("Invalid frame metadata")
        previous, timestamp = number, seconds
        yield number, row
    total = (
        source.tracking.total_track_rows if source.tracking else data.stored_detections
    )
    if rows_seen != total:
        raise ValueError("Incomplete artifact")


def _box(source: ReviewSource, row: dict[str, str]) -> PreviewBox:
    data = source.detection
    box = tuple(float(row[name]) for name in ("x1", "y1", "x2", "y2"))
    confidence = float(row["confidence"])
    x1, y1, x2, y2 = box
    if (
        not all(math.isfinite(value) for value in (*box, confidence))
        or not 0 <= confidence <= 1
        or not 0 <= x1 < x2 <= data.frame_width
        or not 0 <= y1 < y2 <= data.frame_height
    ):
        raise ValueError("Invalid box")
    track_id = int(row["track_id"]) if source.tracking else None
    if track_id is not None and track_id < 1:
        raise ValueError("Invalid track ID")
    if not source.tracking and (
        row["class_name"] != "person"
        or int(row["class_id"]) < 0
        or int(row["frame_width"]) != data.frame_width
        or int(row["frame_height"]) != data.frame_height
    ):
        raise ValueError("Invalid detection metadata")
    return PreviewBox(box, confidence, track_id)


def saved_boxes(source: ReviewSource) -> Iterator[tuple[int, PreviewBox]]:
    """Every saved box with its frame number, checked as each review read is.
    Invalid rows raise ValueError; so does a missing row, at the end."""
    with source.path.open(encoding="utf-8", newline="") as stream:
        for number, row in _rows(stream, source, math.inf, INVALID_FRAME):
            yield number, _box(source, row)


def _observations(
    source: ReviewSource, requested: int | None, timeout: float
) -> tuple[int, list[PreviewBox]]:
    data = source.detection
    if requested is not None:
        _check_frame(source, requested)
    target = requested
    boxes: list[PreviewBox] = []
    slow = "Preview lookup timed out. Choose an earlier processed frame."
    try:
        with source.path.open(encoding="utf-8", newline="") as stream:
            for number, row in _rows(stream, source, timeout, slow):
                if target is None and (
                    source.tracking
                    or is_reported(float(row["confidence"]), data.confidence_threshold)
                ):
                    # Default to the first reported frame rather than a blank one.
                    target = number
                if target is None or number < target:
                    continue
                if number > target:
                    break
                box = _box(source, row)
                if not source.tracking and not is_reported(
                    box.confidence, data.confidence_threshold
                ):
                    if box.confidence < data.stored_confidence_threshold:
                        raise ValueError("Invalid detection confidence")
                    continue  # A ByteTrack-only candidate is never drawn as detected.
                boxes.append(box)
                # Existing YOLO caps output at 300 per image. Bound corrupted CSV
                # memory use generously without changing valid detector output.
                if len(boxes) > 10000:
                    raise ValueError("Too many observations in one frame")
    except (OSError, ValueError, TypeError, KeyError, csv.Error):
        raise DomainError(
            409, "The saved preview observations are invalid or unavailable."
        ) from None
    return target if target is not None else 0, boxes


def _appearances(
    source: ReviewSource, track_id: int, timeout: float
) -> list[tuple[int, int]]:
    """Runs of consecutive processed frames that show one track, in frame order."""
    stride = source.detection.frame_stride
    runs: list[list[int]] = []
    slow = "Track lookup timed out. Use the frame controls to follow this track."
    try:
        with source.path.open(encoding="utf-8", newline="") as stream:
            for number, row in _rows(stream, source, timeout, slow):
                if _box(source, row).track_id != track_id:
                    continue
                if runs and number == runs[-1][1]:
                    raise ValueError("One track observed twice in a frame")
                if runs and number == runs[-1][1] + stride:
                    runs[-1][1] = number
                else:
                    runs.append([number, number])
    except (OSError, ValueError, TypeError, KeyError, csv.Error):
        raise DomainError(
            409, "The saved track observations are invalid or unavailable."
        ) from None
    return [(first, last) for first, last in runs]


def _checked_source(
    session: Session,
    user: User,
    match_id: int,
    kind: ReviewKind,
    settings: Settings,
    job_id: int | None,
    job_updated_at: datetime | None,
) -> ReviewSource:
    """The current result, refused if the browser asked for another version."""
    source = _source(session, user, match_id, kind, settings)
    if (job_id is not None and job_id != source.job.id) or (
        job_updated_at is not None and job_updated_at != source.job.updated_at
    ):
        raise DomainError(409, CHANGED)
    session.commit()  # No read transaction spans CSV I/O or native video seeking.
    return source


def _ensure_unchanged(
    session: Session,
    user: User,
    match_id: int,
    kind: ReviewKind,
    settings: Settings,
    source: ReviewSource,
) -> None:
    session.expire_all()
    current = _source(session, user, match_id, kind, settings)
    if source.version != current.version:
        raise DomainError(
            409, "The source or results changed during review. Refresh and try again."
        )


def _decoded(source: ReviewSource, number: int, settings: Settings) -> CalibrationFrame:
    frame = extract_frame(source.video, 0, settings, frame_number=number)
    if (frame.width, frame.height) != (
        source.detection.frame_width,
        source.detection.frame_height,
    ):
        raise DomainError(
            409, "The frame dimensions do not match the saved observations."
        )
    return frame


def _labels(
    session: Session, match_id: int, source: ReviewSource, track_ids: set[int]
) -> dict[int, TrackTeamAssignment]:
    """Team and linked player staff gave these tracks of this tracking result."""
    if not source.tracking or not track_ids:
        return {}
    rows = session.scalars(
        assignment_query(match_id, tracking_version(source.version)).where(
            TrackTeamAssignment.track_id.in_(track_ids)
        )
    )
    return {row.track_id: row for row in rows}


def _label_fields(row: TrackTeamAssignment | None) -> dict:
    if row is None:
        return {}
    return {"team": row.effective_team, "player_name": row.player_name}


def get_preview(
    session: Session,
    user: User,
    match_id: int,
    kind: ReviewKind,
    settings: Settings,
    frame_number: int | None,
    job_id: int | None,
    job_updated_at: datetime | None,
) -> tuple[CalibrationFrame, int, str]:
    source = _checked_source(
        session, user, match_id, kind, settings, job_id, job_updated_at
    )
    result_job_id, updated_at = source.job.id, source.job.updated_at
    number, boxes = _observations(
        source, frame_number, settings.video_inspection_timeout_seconds
    )
    frame = _decoded(source, number, settings)
    try:
        frame = replace(frame, jpeg=annotate_frame(frame.jpeg, boxes))
    except (ValueError, cv2.error):
        raise DomainError(422, "The preview image could not be generated.") from None
    _ensure_unchanged(session, user, match_id, kind, settings, source)
    return frame, result_job_id, updated_at.isoformat()


def get_frame(
    session: Session,
    user: User,
    match_id: int,
    kind: ReviewKind,
    settings: Settings,
    frame_number: int,
    job_id: int | None,
    job_updated_at: datetime | None,
) -> tuple[CalibrationFrame, int, str]:
    """One processed frame as decoded, with nothing drawn: the browser draws the
    saved boxes from get_boxes."""
    source = _checked_source(
        session, user, match_id, kind, settings, job_id, job_updated_at
    )
    result_job_id, updated_at = source.job.id, source.job.updated_at
    _check_frame(source, frame_number)
    frame = _decoded(source, frame_number, settings)
    _ensure_unchanged(session, user, match_id, kind, settings, source)
    return frame, result_job_id, updated_at.isoformat()


def get_boxes(
    session: Session,
    user: User,
    match_id: int,
    kind: ReviewKind,
    settings: Settings,
    frame_number: int | None,
    job_id: int | None,
    job_updated_at: datetime | None,
) -> ReviewBoxes:
    """The saved boxes of one processed frame, exactly those the preview draws."""
    source = _checked_source(
        session, user, match_id, kind, settings, job_id, job_updated_at
    )
    number, boxes = _observations(
        source, frame_number, settings.video_inspection_timeout_seconds
    )
    labels = _labels(
        session, match_id, source, {box.track_id for box in boxes if box.track_id}
    )
    result = ReviewBoxes(
        job_id=source.job.id,
        job_updated_at=source.job.updated_at,
        video_id=source.video.id,
        frame_number=number,
        frame_width=source.detection.frame_width,
        frame_height=source.detection.frame_height,
        boxes=[
            ReviewBox(
                x1=box.bbox[0],
                y1=box.bbox[1],
                x2=box.bbox[2],
                y2=box.bbox[3],
                confidence=box.confidence,
                track_id=box.track_id,
                **_label_fields(labels.get(box.track_id)),
            )
            for box in boxes
        ],
    )
    _ensure_unchanged(session, user, match_id, kind, settings, source)
    return result


def get_track(
    session: Session,
    user: User,
    match_id: int,
    track_id: int,
    settings: Settings,
    job_id: int | None,
    job_updated_at: datetime | None,
) -> TrackAppearances:
    """Where one track appears in the saved tracking result, for following it."""
    source = _checked_source(
        session, user, match_id, "tracking", settings, job_id, job_updated_at
    )
    runs = _appearances(source, track_id, settings.video_inspection_timeout_seconds)
    if not runs:
        raise DomainError(
            404, f"Track {track_id} has no saved observations in this tracking result."
        )
    stride = source.detection.frame_stride
    result = TrackAppearances(
        job_id=source.job.id,
        job_updated_at=source.job.updated_at,
        track_id=track_id,
        observations=sum((last - first) // stride + 1 for first, last in runs),
        first_frame=runs[0][0],
        last_frame=runs[-1][1],
        segments=runs,
        **_label_fields(_labels(session, match_id, source, {track_id}).get(track_id)),
    )
    _ensure_unchanged(session, user, match_id, "tracking", settings, source)
    return result
