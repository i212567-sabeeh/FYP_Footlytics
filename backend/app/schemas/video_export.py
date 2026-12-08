from datetime import datetime
from typing import Literal

from pydantic import Field

from app.schemas.football import ReadModel
from app.schemas.player_analytics import Count, Positive


class VideoExportSummary(ReadModel):
    generated_at: datetime
    frame_count: int = Field(ge=1)
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    fps: Positive
    duration_seconds: Positive
    # "h264" plays in browsers; "mpeg4" (MPEG-4 Part 2) is the fallback when
    # ffmpeg with libx264 is unavailable, and some players cannot open it.
    codec: Literal["h264", "mpeg4"]
    size_bytes: int = Field(gt=0)
    tracking_job_id: int
    tracks_drawn: Count
    labelled_tracks: Count  # Drawn tracks with a current team assignment.
    named_tracks: Count  # Drawn tracks linked to a squad player.
    held_frames: Count  # Unprocessed frames showing the last processed boxes.
    ball_trail: bool
    ball_job_id: int | None = None
    ball_frames: Count = 0  # Frames showing a tracked ball (experimental).


class VideoExportStatus(ReadModel):
    available: bool
    current: bool
    stale: bool
    job_id: int | None = None
    summary: VideoExportSummary | None = None
    # Whether a current experimental ball track exists for the ball-trail option.
    ball_available: bool = False
