"""Optional pretrained ball candidates; never a dependency of core analytics.

The pretrained COCO weights named by YOLO_MODEL include a "sports ball" class. A
match ball is only a few pixels wide, so frames are inferred at BALL_IMAGE_SIZE,
and frames wider than twice their height (panoramas) are cut into overlapping
tiles of the frame height so the ball keeps its native pixels. Candidates are ball
centres and box sides in original image pixels; choosing the match ball among
them is the tracker's job (app.cv.ball_tracker).
"""

import logging
import math
from abc import ABC, abstractmethod
from pathlib import Path

import numpy as np

from app.core.config import Settings
from app.cv import detector
from app.cv.ball_tracker import BallCandidate
from app.cv.detector import DetectionError, Image, select_device

logger = logging.getLogger(__name__)
BALL_CLASS = "sports ball"
TILE_WIDTH = 1.1  # Tile width, as a share of the frame height.
TILE_OVERLAP = 0.1  # Overlap of neighbouring tiles, as a share of the frame height.


def tile_windows(
    width: int, height: int, tiling: str
) -> list[tuple[int, int, int, int]]:
    """Crop windows (x0, y0, x1, y1) that together cover the whole frame."""
    if tiling == "off" or width <= 2 * height:
        return [(0, 0, width, height)]
    tile = min(width, math.ceil(TILE_WIDTH * height))
    step = max(1, tile - math.ceil(TILE_OVERLAP * height))
    starts = list(range(0, width - tile + 1, step))
    if starts[-1] + tile < width:
        starts.append(width - tile)
    return [(x0, 0, x0 + tile, height) for x0 in starts]


class BaseBallDetector(ABC):
    @abstractmethod
    def detect(self, frame: Image) -> list[BallCandidate]:
        """Return ball candidates in the input frame's original pixel coordinates."""

    def detect_all(self, frame: Image) -> list[BallCandidate]:
        """Every candidate, most confident first, before any per-frame limit.

        Callers that drop some candidates first (the ball job drops those off
        the pitch) then apply the limit themselves. Without a limit of its own,
        a detector returns what detect() does.
        """
        return self.detect(frame)


class YoloBallDetector(BaseBallDetector):
    def __init__(self, settings: Settings):
        self.confidence = settings.ball_confidence
        self.image_size = settings.ball_image_size
        self.tiling = settings.ball_tiling
        self.max_candidates = settings.ball_max_candidates
        self.model_name = Path(settings.yolo_model).name
        try:
            import torch

            self.device = select_device(settings.device, torch.cuda.is_available())
            logger.info("YOLO ball detection selected device %s", self.device)
            self._model = detector._load_model(settings)
            if self._model.task != "detect":
                raise DetectionError("Configure pretrained object-detection weights.")
            names = self._model.names
            balls = [int(key) for key, value in names.items() if value == BALL_CLASS]
            if len(balls) != 1:
                raise DetectionError(
                    "The configured model must contain a sports ball class."
                )
            self.ball_class_id = balls[0]
        except DetectionError:
            raise
        except Exception as error:
            raise DetectionError(
                "The YOLO model could not be loaded. Check installed dependencies, "
                "weights and download access, then retry."
            ) from error

    def detect(self, frame: Image) -> list[BallCandidate]:
        """The BALL_MAX_CANDIDATES most confident candidates."""
        return self.detect_all(frame)[: self.max_candidates]

    def detect_all(self, frame: Image) -> list[BallCandidate]:
        if (
            frame.ndim != 3
            or frame.shape[2] != 3
            or not frame.size
            or frame.dtype != np.uint8
        ):
            raise DetectionError("Ball detection requires a nonempty BGR video frame.")
        height, width = frame.shape[:2]
        windows = tile_windows(width, height, self.tiling)
        try:
            results = self._model.predict(
                source=[frame[y0:y1, x0:x1] for x0, y0, x1, y1 in windows],
                classes=[self.ball_class_id],
                conf=self.confidence,
                imgsz=self.image_size,
                device=self.device,
                verbose=False,
                save=False,
            )
            if len(results) != len(windows):
                raise ValueError("Expected one detection result per window")
            found = []
            for window, result in zip(windows, results, strict=True):
                found += self._candidates(window, result)
        except Exception as error:
            raise DetectionError(
                "YOLO ball detection failed for a video frame. "
                "Check worker logs and retry."
            ) from error
        return strongest(found)

    def _candidates(self, window, result) -> list[BallCandidate]:
        x0, y0, x1, y1 = window
        if result.boxes is None:
            raise ValueError("Expected a detection result with boxes")
        boxes = result.boxes.cpu().numpy()
        found = []
        for xyxy, score, label in zip(boxes.xyxy, boxes.conf, boxes.cls, strict=True):
            score, label = float(score), float(label)
            if not math.isfinite(label) or not label.is_integer():
                raise ValueError("Invalid class ID")
            if int(label) != self.ball_class_id:
                continue
            if not math.isfinite(score) or not 0 <= score <= 1:
                raise ValueError("Invalid confidence")
            if score < self.confidence:
                continue
            if len(xyxy) != 4 or not np.isfinite(xyxy).all():
                raise ValueError("Invalid bounding box")
            # Ultralytics boxes are in the crop's own pixels: clip to the crop,
            # then shift by its origin into original-frame pixels.
            left, top, right, bottom = map(float, xyxy)
            left, right = max(0.0, left), min(float(x1 - x0), right)
            top, bottom = max(0.0, top), min(float(y1 - y0), bottom)
            if right <= left or bottom <= top:
                raise ValueError("Empty bounding box")
            found.append(
                BallCandidate(
                    x0 + (left + right) / 2,
                    y0 + (top + bottom) / 2,
                    score,
                    max(right - left, bottom - top),
                )
            )
        return found


def strongest(
    found: list[BallCandidate], limit: int | None = None
) -> list[BallCandidate]:
    """Most confident first, one candidate per ball seen by overlapping tiles.

    The first `limit` are the same with or without the limit, so a caller can
    cut the full list later.
    """
    kept: list[BallCandidate] = []
    for candidate in sorted(found, key=lambda item: -item.confidence):
        if len(kept) == limit:
            break
        if all(
            math.dist((candidate.x, candidate.y), (other.x, other.y))
            > max(4.0, other.size)
            for other in kept
        ):
            kept.append(candidate)
    return kept
