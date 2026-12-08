"""Validated settings shared by the API and background workers."""

import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import make_url

PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "FOOTLYTICS"
    report_heatmap_limit: int = Field(default=4, ge=0, le=12)
    environment: Literal["development", "test", "production"] = "development"
    api_prefix: str = "/api"
    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        ]
    )
    database_url: str = "sqlite:///./storage/footlytics.db"
    storage_dir: Path = PROJECT_ROOT / "storage"

    jwt_secret: SecretStr | None = None
    jwt_algorithm: Literal["HS256"] = "HS256"
    access_token_expire_minutes: int = Field(default=60, gt=0)

    redis_url: str = "redis://localhost:6379/0"
    rq_queue_name: str = "video-processing"
    redis_connect_timeout_seconds: float = Field(default=2, gt=0, le=30)
    rq_job_timeout_seconds: int = Field(default=120, ge=30)
    rq_result_ttl_seconds: int = Field(default=86400, ge=60)
    # Stale-job detection (seconds). A queued job is stale after waiting this long
    # with no worker that could take it; a running job is stale after this long
    # without any progress update (workers report at least every few seconds).
    # Measured from the last state change, never from total job duration.
    job_queued_stale_seconds: int = Field(default=600, ge=30, le=86400)
    job_running_stale_seconds: int = Field(default=900, ge=60, le=86400)
    ffprobe_path: str = "ffprobe"
    # Annotated video export: H.264 needs ffmpeg with libx264; without it the
    # export falls back to OpenCV's MPEG-4 Part 2 encoder and warns.
    ffmpeg_path: str = "ffmpeg"
    # Wider sources are scaled down to this. At 1280 px the players in a
    # 4096 x 734 panorama were a few pixels high; 2560 doubles them and leaves
    # 1920 px broadcast video at its native size.
    video_export_max_width: int = Field(default=2560, ge=320, le=3840)
    video_inspection_timeout_seconds: float = Field(default=30, gt=0, le=120)
    yolo_model: str = "yolo11n.pt"
    yolo_confidence: float = Field(default=0.25, gt=0, le=1, allow_inf_nan=False)
    yolo_image_size: int = Field(default=640, ge=32, le=4096, multiple_of=32)
    detection_frame_stride: int = Field(default=1, ge=1, le=10000)
    detection_roi_enabled: bool = True
    detection_job_timeout_seconds: int = Field(default=21600, ge=60)
    # Warn when fewer confident players than this are found per sampled frame on
    # average: broadcast frames show far more, and wide footage at the default
    # inference size finds very few. 0 disables the warning.
    detection_low_count_warning: float = Field(
        default=3, ge=0, le=100, allow_inf_nan=False
    )
    # CV jobs may run this many seconds per second of video, never less than the
    # timeout above. YOLO11s at 2560 px on a laptop CPU took 0.35 s a frame, about
    # 9x real time at 25 fps; 20 leaves room for battery power or slower machines.
    cv_job_timeout_per_video_second: float = Field(
        default=20, gt=0, le=1000, allow_inf_nan=False
    )
    track_high_thresh: float = Field(default=0.25, gt=0, le=1, allow_inf_nan=False)
    # Also the detector's inference floor, so zero would store every candidate.
    track_low_thresh: float = Field(default=0.1, gt=0, lt=1, allow_inf_nan=False)
    track_match_thresh: float = Field(default=0.8, gt=0, le=1, allow_inf_nan=False)
    track_buffer: int = Field(default=30, ge=1, le=10000)
    team_sample_interval: int = Field(default=15, ge=1, le=10000)
    team_max_samples_per_track: int = Field(default=20, ge=3, le=200)
    team_min_samples: int = Field(default=3, ge=2, le=200)
    team_min_crop_width: int = Field(default=8, ge=1, le=512)
    team_min_crop_height: int = Field(default=8, ge=1, le=512)
    team_unknown_threshold: float = Field(default=0.6, gt=0, le=1, allow_inf_nan=False)
    trajectory_max_plausible_speed_mps: float = Field(
        default=12, gt=0, le=100, allow_inf_nan=False
    )
    trajectory_max_gap_seconds: float = Field(
        default=2, gt=0, le=60, allow_inf_nan=False
    )
    # Mapped positions up to this far outside the touch/goal lines stay usable
    # (classified "near boundary"; coordinates are never clamped). Box bottoms
    # and calibration error put on-pitch players just outside the lines: rows
    # rejected under the old zero tolerance lay 0.06 m (median) to 0.22 m (max)
    # outside, and four-point held-out error near the touchline was ~0.9 m.
    pitch_boundary_tolerance_metres: float = Field(
        default=1.0, ge=0, le=5, allow_inf_nan=False
    )
    trajectory_smoothing_window: int = Field(default=3, ge=1, le=11)
    trajectory_smoothing_max_shift_metres: float = Field(
        default=0.5, ge=0, le=5, allow_inf_nan=False
    )
    player_sprint_speed_threshold_mps: float = Field(
        default=7, gt=0, le=100, allow_inf_nan=False
    )
    player_sprint_min_duration_seconds: float = Field(
        default=1, gt=0, le=60, allow_inf_nan=False
    )
    # Minimum elapsed time of one movement measurement. Displacements over a
    # single 25 FPS frame are dominated by bounding-box jitter (docs/
    # KPI_QUALITY_REPORT.md); 0 measures every consecutive observation pair.
    player_speed_window_seconds: float = Field(
        default=0.2, ge=0, le=2, allow_inf_nan=False
    )
    # Peak speed and sprints use the mean speed over at least this much
    # continuous measured movement, so one noisy window cannot set a track's
    # maximum. Shorter runs give no peak and no sprint decision.
    player_peak_speed_window_seconds: float = Field(
        default=1.0, gt=0, le=10, allow_inf_nan=False
    )
    player_heatmap_bins_x: int = Field(default=20, ge=1, le=100)
    player_heatmap_bins_y: int = Field(default=12, ge=1, le=100)
    tactics_min_players_per_team: int = Field(default=3, ge=2, le=22)
    # Optional ball stage (Phase 16): pretrained COCO "sports ball" boxes from
    # YOLO_MODEL. The ball is a few pixels wide, so it needs a larger inference
    # size than players; "auto" tiling cuts frames wider than twice their height
    # into overlapping tiles of the frame height so the ball keeps its pixels.
    ball_image_size: int = Field(default=1280, ge=32, le=4096, multiple_of=32)
    ball_confidence: float = Field(default=0.1, gt=0, le=1, allow_inf_nan=False)
    ball_frame_stride: int = Field(default=2, ge=1, le=10000)
    ball_tiling: Literal["auto", "off"] = "auto"
    ball_max_candidates: int = Field(default=5, ge=1, le=50)
    # Ball path selection (app.cv.ball_tracker): candidates link across at most
    # BALL_MAX_GAP_SECONDS within jitter + speed x time. Speed is in frame widths
    # per second so the limit follows the image scale. The gap and restart
    # penalty were chosen by sweep on development clips and checked once on
    # held-out clips (docs/BALL_AND_EVENTS.md).
    ball_max_speed_widths_per_second: float = Field(
        default=1.0, gt=0, le=10, allow_inf_nan=False
    )
    ball_jitter_px: float = Field(default=10, ge=0, le=500, allow_inf_nan=False)
    ball_max_gap_seconds: float = Field(default=1.0, gt=0, le=5, allow_inf_nan=False)
    ball_restart_penalty: float = Field(default=2.0, ge=0, le=10, allow_inf_nan=False)
    ball_min_segment_detections: int = Field(default=3, ge=1, le=100)
    # Candidates whose ground point lies more than this outside the touch or goal
    # lines, or beyond the calibration's horizon, are dropped before the path is
    # chosen. On a live panorama a spare ball 5.8 m beyond the touchline was
    # detected in every frame and held the track; 2 m still keeps the goal mouth
    # and the ~0.9 m touchline calibration error noted above.
    ball_pitch_margin_metres: float = Field(
        default=2.0, ge=0, le=50, allow_inf_nan=False
    )
    # Candidates at a spot where candidates keep appearing for at least
    # BALL_STATIONARY_SECONDS are dropped before the path is chosen too: with a
    # fixed camera an object lying still stays on the same pixels, while the
    # match ball moves. On the same panorama an object 1.3 m beyond the
    # touchline, inside the margin above, was seen for the whole clip and held
    # 69% of the track. The match ball rests at set pieces, but rarely for a
    # minute, and then it is out of play. Positions within
    # BALL_STATIONARY_RADIUS_PX count as one spot (that object's detected
    # position moved by under 1 px); detection lapses up to
    # BALL_STATIONARY_GAP_SECONDS (a player walking past) do not end a stay.
    # 0 seconds turns the filter off.
    ball_stationary_seconds: float = Field(
        default=60, ge=0, le=3600, allow_inf_nan=False
    )
    ball_stationary_radius_px: float = Field(
        default=4, gt=0, le=100, allow_inf_nan=False
    )
    ball_stationary_gap_seconds: float = Field(
        default=10, gt=0, le=600, allow_inf_nan=False
    )
    # Warn when the tracked ball covers less than this share of sampled frames.
    ball_low_coverage_warning: float = Field(
        default=0.5, ge=0, le=1, allow_inf_nan=False
    )
    # Warn when less than this share of the located positions lies on the pitch
    # (inside the lines or within PITCH_BOUNDARY_TOLERANCE_METRES).
    ball_low_inside_warning: float = Field(default=0.5, ge=0, le=1, allow_inf_nan=False)
    # Phase 17 (experimental, unvalidated): possession, passes and shots from
    # the ball and player pitch positions. No event ground truth exists for this
    # footage, so these are documented heuristics, not tuned values.
    # A player controls the ball within this distance of their ground point.
    event_control_radius_metres: float = Field(
        default=2.0, gt=0, le=10, allow_inf_nan=False
    )
    # Both teams this close to equal distance: contested, nobody controls it.
    event_contest_margin_metres: float = Field(
        default=0.5, ge=0, le=5, allow_inf_nan=False
    )
    event_min_control_frames: int = Field(default=2, ge=1, le=100)
    # A player's spell survives control gaps up to this long.
    event_max_spell_gap_seconds: float = Field(
        default=1.0, gt=0, le=10, allow_inf_nan=False
    )
    # Spells further apart are not linked into a pass or turnover.
    event_max_link_seconds: float = Field(default=5.0, gt=0, le=30, allow_inf_nan=False)
    # Shorter same-team changes are more likely a track-identity switch.
    event_min_pass_distance_metres: float = Field(
        default=3.0, ge=0, le=50, allow_inf_nan=False
    )
    event_shot_min_speed_mps: float = Field(
        default=15.0, gt=0, le=60, allow_inf_nan=False
    )
    event_shot_max_distance_metres: float = Field(
        default=30.0, gt=0, le=120, allow_inf_nan=False
    )
    event_shot_window_seconds: float = Field(
        default=0.5, gt=0, le=5, allow_inf_nan=False
    )
    # Accepted miss beyond each goalpost, for calibration and airborne error.
    event_goal_margin_metres: float = Field(
        default=2.0, ge=0, le=20, allow_inf_nan=False
    )
    # Ball and player samples further apart in time are not compared.
    event_sync_tolerance_seconds: float = Field(
        default=0.1, gt=0, le=1, allow_inf_nan=False
    )
    device: str = "auto"
    max_upload_size: int = Field(default=2 * 1024**3, gt=0)
    # Every other request body is small JSON; refuse larger ones before reading.
    max_request_body_bytes: int = Field(default=1024**2, ge=1024)
    # Failed sign-ins per client address and email, failed sign-ins per client
    # address over all emails, and sign-up requests per client address, within
    # sliding windows. Counts live in the API process.
    login_failure_limit: int = Field(default=10, ge=1, le=1000)
    login_address_limit: int = Field(default=50, ge=1, le=10000)
    login_failure_window_seconds: int = Field(default=300, ge=1, le=86400)
    signup_rate_limit: int = Field(default=10, ge=1, le=1000)
    signup_rate_window_seconds: int = Field(default=3600, ge=1, le=86400)
    # Reserved: no processing profile is applied yet; the settings above apply.
    default_processing_profile: str = "balanced"

    @model_validator(mode="after")
    def validate_tracking_thresholds(self) -> "Settings":
        if self.track_low_thresh >= self.track_high_thresh:
            raise ValueError("TRACK_LOW_THRESH must be less than TRACK_HIGH_THRESH")
        # ByteTrack starts tracks at TRACK_HIGH_THRESH. Keeping it at or above
        # YOLO_CONFIDENCE means every track begins from a reported detection;
        # lower stored candidates can only extend existing tracks.
        if self.track_high_thresh < self.yolo_confidence:
            raise ValueError("TRACK_HIGH_THRESH must be at least YOLO_CONFIDENCE")
        if self.team_min_samples > self.team_max_samples_per_track:
            raise ValueError(
                "TEAM_MIN_SAMPLES must not exceed TEAM_MAX_SAMPLES_PER_TRACK"
            )
        if self.player_peak_speed_window_seconds < self.player_speed_window_seconds:
            raise ValueError(
                "PLAYER_PEAK_SPEED_WINDOW_SECONDS must be at least "
                "PLAYER_SPEED_WINDOW_SECONDS"
            )
        # Preparation may run ffprobe and then the OpenCV fallback, each bounded
        # by the inspection timeout; RQ must not stop the attempt before them.
        if self.rq_job_timeout_seconds <= 2 * self.video_inspection_timeout_seconds:
            raise ValueError(
                "RQ_JOB_TIMEOUT_SECONDS must exceed twice "
                "VIDEO_INSPECTION_TIMEOUT_SECONDS"
            )
        return self

    @property
    def detection_candidate_confidence(self) -> float:
        """Inference floor covering ByteTrack's low-score band.

        Boxes from here up to YOLO_CONFIDENCE are stored only as tracking
        candidates; detection counts and overlays still use YOLO_CONFIDENCE.
        """
        return min(self.yolo_confidence, self.track_low_thresh)

    @field_validator("device")
    @classmethod
    def validate_device(cls, value: str) -> str:
        value = value.strip().lower()
        if value not in {"auto", "cpu", "cuda"} and not re.fullmatch(
            r"cuda:\d+", value
        ):
            raise ValueError("DEVICE must be auto, cpu, cuda or cuda:<index>")
        return value

    @field_validator("trajectory_smoothing_window")
    @classmethod
    def validate_trajectory_window(cls, value: int) -> int:
        if value % 2 != 1:
            raise ValueError("TRAJECTORY_SMOOTHING_WINDOW must be odd")
        return value

    @field_validator("yolo_model")
    @classmethod
    def validate_yolo_model(cls, value: str) -> str:
        value = value.strip()
        if not value or "://" in value or Path(value).suffix.lower() != ".pt":
            raise ValueError(
                "YOLO_MODEL must name pretrained .pt weights or a local .pt file"
            )
        return value

    def require_jwt_secret(self) -> str:
        """Fail closed at server startup without blocking database-only commands."""
        secret = self.jwt_secret.get_secret_value() if self.jwt_secret else ""
        if (
            len(secret.encode("utf-8")) < 32
            or secret.startswith("replace-with-")
            or len(set(secret)) < 8
        ):
            raise ValueError(
                "Set JWT_SECRET to a random secret of at least 32 bytes in .env."
            )
        return secret

    @field_validator("api_prefix")
    @classmethod
    def validate_api_prefix(cls, value: str) -> str:
        if not value.startswith("/") or value.endswith("/"):
            raise ValueError("API_PREFIX must start with / and have no trailing /")
        return value

    @field_validator("storage_dir")
    @classmethod
    def resolve_storage_dir(cls, value: Path) -> Path:
        return (PROJECT_ROOT / value).resolve()

    @field_validator("database_url")
    @classmethod
    def resolve_database_url(cls, value: str) -> str:
        url = make_url(value)
        if url.get_backend_name() == "sqlite" and url.database not in (
            None,
            "",
            ":memory:",
        ):
            # CLI commands and servers must locate the same database from any cwd.
            database_path = (PROJECT_ROOT / url.database).resolve()
            url = url.set(database=database_path.as_posix())
            return url.render_as_string(hide_password=False)
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
