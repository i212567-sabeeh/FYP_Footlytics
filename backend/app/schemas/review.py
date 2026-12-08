"""Small current-result summaries; artifact rows and storage paths stay private."""

from datetime import datetime

from pydantic import Field

from app.core.jobs import JobStatus
from app.core.teams import TrackTeam
from app.schemas.football import ReadModel


class ReviewSummary(ReadModel):
    job_id: int
    job_updated_at: datetime
    status: JobStatus
    video_id: int
    processed_frames: int
    frame_stride: int
    # Sampling bounds include empty frames, rather than only visible observations.
    first_frame: int = Field(
        description="First processed frame, including empty frames"
    )
    last_frame: int = Field(description="Last processed frame, including empty frames")
    frame_width: int
    frame_height: int


class DetectionReviewSummary(ReviewSummary):
    total_detections: int
    average_detections_per_processed_frame: float


class TrackingReviewSummary(ReviewSummary):
    unique_tracks: int
    tracked_rows: int
    average_visible_tracks_per_frame: float


class ReviewBox(ReadModel):
    """One saved observation in frame pixels. Only tracks carry an ID, and the
    team and player staff gave that track of this tracking result."""

    x1: float
    y1: float
    x2: float
    y2: float
    confidence: float
    track_id: int | None = None
    team: TrackTeam | None = None
    player_name: str | None = None


class ReviewBoxes(ReadModel):
    job_id: int
    job_updated_at: datetime
    video_id: int
    frame_number: int
    frame_width: int
    frame_height: int
    boxes: list[ReviewBox]


class TrackAppearances(ReadModel):
    job_id: int
    job_updated_at: datetime
    track_id: int
    observations: int
    first_frame: int
    last_frame: int
    segments: list[tuple[int, int]] = Field(
        description="First and last frame of each run of consecutive processed "
        "frames that show the track"
    )
    team: TrackTeam | None = None
    player_name: str | None = None
