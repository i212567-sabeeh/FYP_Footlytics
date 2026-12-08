from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_validator

from app.core.jobs import JobStatus, JobType
from app.schemas.ball import BallSummary
from app.schemas.coordinates import CoordinateSummary
from app.schemas.detection import DetectionSummary
from app.schemas.events import EventSummary
from app.schemas.football import ReadModel, RequestModel
from app.schemas.player_analytics import AnalyticsSummary
from app.schemas.reports import ReportSummary
from app.schemas.team_analytics import TacticsSummary
from app.schemas.team_assignment import ClassificationSummary
from app.schemas.tracking import TrackingSummary
from app.schemas.trajectories import TrajectorySummary
from app.schemas.video_export import VideoExportSummary


class MatchVideoRead(ReadModel):
    id: int
    match_id: int
    original_filename: str
    file_size_bytes: int
    mime_type: str
    container_format: str | None
    codec: str | None
    width: int
    height: int
    fps: float
    duration_seconds: float
    frame_count: int | None
    uploaded_by_user_id: int
    sha256: str | None
    warning_message: str | None
    created_at: datetime
    updated_at: datetime


class JobHealthRead(BaseModel):
    """Whether an active job is plausibly progressing. Stable between polls:
    elapsed time is derived by clients from ``waiting_since``."""

    # ok: normal; delayed: queued behind other work on a busy worker;
    # stale: no evidence it will progress (no worker, lost queue entry,
    # unreachable queue, or no progress report within the running threshold).
    state: Literal["ok", "delayed", "stale"]
    reason: (
        Literal[
            "no_worker",
            "worker_busy",
            "not_claimed",
            "queue_unreachable",
            "no_progress",
        ]
        | None
    ) = None
    # Queued: when it was queued (or re-queued). Running: its last progress report.
    waiting_since: datetime
    stale_after_seconds: int
    can_cancel: bool
    recovery_action: Literal["cancel", "abandon"] | None = None


class ProcessingJobRead(ReadModel):
    id: int
    match_id: int
    video_id: int
    job_type: JobType
    status: JobStatus
    progress_percent: int
    current_stage: str
    created_by_user_id: int
    started_at: datetime | None
    finished_at: datetime | None
    error_message: str | None
    warning_message: str | None
    retry_count: int
    detection_summary: DetectionSummary | None
    tracking_summary: TrackingSummary | None
    classification_summary: ClassificationSummary | None
    coordinate_summary: CoordinateSummary | None
    trajectory_summary: TrajectorySummary | None
    analytics_summary: AnalyticsSummary | None
    tactics_summary: TacticsSummary | None
    report_summary: ReportSummary | None
    ball_summary: BallSummary | None = None
    event_summary: EventSummary | None = None
    export_summary: VideoExportSummary | None = None
    created_at: datetime
    updated_at: datetime
    # Present only for queued or running jobs.
    health: JobHealthRead | None = None


class JobCancel(RequestModel):
    reason: Annotated[str, Field(max_length=500)] | None = None

    @field_validator("reason")
    @classmethod
    def blank_is_none(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return value.strip() or None


class ProcessingJobEventRead(ReadModel):
    id: int
    job_id: int
    match_id: int
    attempt: int
    action: Literal["cancel", "abandon", "retry"]
    from_status: JobStatus
    to_status: JobStatus
    reason: str | None
    details: dict | None
    actor_user_id: int
    created_at: datetime
