"""Experimental ball positions (Phase 16); a value of None means unavailable.

Pitch positions assume the ball touches the ground: an airborne ball is mapped
beyond its true ground position, with the error growing with its height.
"""

from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from app.schemas.football import Identifier, ReadModel
from app.schemas.player_analytics import Count, Finite, Nonnegative, Positive

BallState = Literal["detected", "interpolated", "missing"]
# "unmapped": the image point lies beyond the calibration's horizon, so the
# homography gives no meaningful pitch position.
PitchStatus = Literal["inside", "near_boundary", "outside", "unmapped"]
Confidence = Annotated[float, Field(gt=0, le=1, allow_inf_nan=False)]
Share = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class BallPosition(ReadModel):
    """The tracked ball in one sampled frame."""

    frame_number: Count
    timestamp_seconds: Nonnegative
    state: BallState
    pixel_x: Finite | None = None
    pixel_y: Finite | None = None
    pixel_size: Nonnegative | None = None
    confidence: Confidence | None = None  # Detected positions only.
    segment: Count | None = None
    pitch_x: Finite | None = None
    pitch_y: Finite | None = None
    pitch_status: PitchStatus | None = None

    @model_validator(mode="after")
    def consistent(self) -> Self:
        located = (
            self.pixel_x,
            self.pixel_y,
            self.pixel_size,
            self.segment,
            self.pitch_status,
        )
        if self.state == "missing":
            if any(
                value is not None
                for value in (*located, self.confidence, self.pitch_x, self.pitch_y)
            ):
                raise ValueError("A missing ball has no position")
            return self
        if any(value is None for value in located):
            raise ValueError("A located ball needs an image position and segment")
        if (self.confidence is None) != (self.state == "interpolated"):
            raise ValueError("Only detected positions carry a confidence")
        mapped = self.pitch_status != "unmapped"
        if (self.pitch_x is not None) != mapped or (self.pitch_y is not None) != mapped:
            raise ValueError("Mapped positions, and only those, have pitch coordinates")
        return self


STATIONARY_SPOTS_SHOWN = 10  # Job lists carry the summary: keep it small.


class BallStationarySpot(ReadModel):
    """Where the stationary filter dropped candidates: their median image
    position, the first and last time one was dropped there, and how many."""

    pixel_x: Finite
    pixel_y: Finite
    first_seconds: Nonnegative
    last_seconds: Nonnegative
    candidates: Annotated[int, Field(ge=1)]

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if self.last_seconds < self.first_seconds:
            raise ValueError("A stationary spot cannot end before it starts")
        return self


class BallSummary(ReadModel):
    processed_frames: Count  # Sampled frames: one position row each.
    decoded_frames: Count
    frame_stride: Annotated[int, Field(ge=1)]
    frame_width: Annotated[int, Field(gt=0)]
    frame_height: Annotated[int, Field(gt=0)]
    # Candidates the tracker could choose from: on the pitch (or within the margin),
    # not at a stationary spot, and within the per-frame limit.
    candidate_frames: Count  # Sampled frames with at least one candidate.
    total_candidates: Count
    detected_frames: Count
    interpolated_frames: Count
    missing_frames: Count
    segments: Count
    mapped_frames: Count  # Located frames with a pitch position.
    inside_frames: Count  # Mapped inside the lines or within the tolerance.
    timestamp_fallback_frames: Count
    coverage: Share  # (detected + interpolated) / processed frames.
    tiles_per_frame: Annotated[int, Field(ge=1)]
    model: str
    device: str
    inference_image_size: Annotated[int, Field(gt=0)]
    confidence_threshold: Confidence
    max_candidates_per_frame: Annotated[int, Field(ge=1)]
    max_speed_px_per_second: Positive
    jitter_px: Nonnegative
    max_gap_seconds: Positive
    restart_penalty: Nonnegative
    min_segment_detections: Annotated[int, Field(ge=1)]
    calibration_id: Identifier
    calibration_updated_at: str
    pitch_length_metres: Positive
    pitch_width_metres: Positive
    boundary_tolerance_metres: Nonnegative
    # Candidates further than the margin outside the lines (or beyond the
    # horizon) are dropped before the per-frame limit, so they are not in
    # total_candidates. None: a job from before this filter.
    pitch_margin_metres: Nonnegative | None = None
    off_pitch_candidates: Count | None = None
    # Candidates at a spot where something stayed still for stationary_seconds
    # (0: the filter was off) are dropped before the limit too. The spots list
    # holds the (at most STATIONARY_SPOTS_SHOWN) spots with the most of them.
    # None: a job from before this filter.
    stationary_seconds: Nonnegative | None = None
    stationary_radius_px: Positive | None = None
    stationary_gap_seconds: Positive | None = None
    stationary_candidates: Count | None = None
    stationary_spots: (
        Annotated[list[BallStationarySpot], Field(max_length=STATIONARY_SPOTS_SHOWN)]
        | None
    ) = None
    ground_assumption: Literal["ball_on_ground"] = "ball_on_ground"
    validation: Literal["experimental"] = "experimental"
    artifact_format: Literal["csv_bundle"] = "csv_bundle"

    @model_validator(mode="after")
    def consistent(self) -> Self:
        located = self.detected_frames + self.interpolated_frames
        if (
            self.processed_frames != located + self.missing_frames
            or self.processed_frames > self.decoded_frames
            or self.detected_frames > self.candidate_frames
            or self.candidate_frames > self.processed_frames
            or self.candidate_frames > self.total_candidates
            or self.total_candidates
            > self.candidate_frames * self.max_candidates_per_frame
            or self.segments > self.detected_frames
            or (self.detected_frames and not self.segments)
            or self.mapped_frames > located
            or self.inside_frames > self.mapped_frames
            or self.timestamp_fallback_frames > self.processed_frames
            or abs(
                self.coverage
                - (located / self.processed_frames if self.processed_frames else 0)
            )
            > 1e-9
            or self.pitch_width_metres > self.pitch_length_metres
            or sum(spot.candidates for spot in self.stationary_spots or ())
            > (self.stationary_candidates or 0)
        ):
            raise ValueError("Inconsistent ball-tracking summary")
        return self


class BallRead(ReadModel):
    match_id: int
    video_id: int
    job_id: int
    summary: BallSummary
