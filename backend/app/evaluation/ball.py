"""Ball ground truth readers and scoring for the optional ball stage (Phase 16).

Ground truth is the labelled ball box in image pixels: SoccerNet GSR category 4
(broadcast) and the SoccerTrack (2022) wide-view ``BALL`` columns (panorama).
A predicted ball position is correct when its centre lies within
``max(8 px, labelled box side)`` of the labelled centre, so a few pixels of box
jitter on a tiny ball are not counted as errors.
"""

import csv
import json
import math
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from app.cv.ball_tracker import BallCandidate, BallObservation
from app.evaluation.adapters.soccernet_gsr import source_frame_number
from app.evaluation.soccertrack2022 import BALL_TEAM, _header

MIN_MATCH_RADIUS_PX = 8.0
SOCCERNET_BALL = 4


@dataclass(frozen=True)
class BallTruth:
    x: float
    y: float
    size: float  # Longer side of the labelled box.

    def matches(self, x: float, y: float) -> bool:
        return math.dist((x, y), (self.x, self.y)) <= max(
            MIN_MATCH_RADIUS_PX, self.size
        )


def read_soccertrack_balls(path: Path) -> dict[int, BallTruth]:
    """1-based frame number -> ball; frames without a complete ball box skipped."""
    with path.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.reader(stream))
    columns = _header(rows)
    balls = {}
    for row in rows[3:]:
        if not row or not row[0].replace(".", "", 1).isdigit():
            continue
        box = {
            attribute: float(cell)
            for (team, _player, attribute), cell in zip(columns, row[1:], strict=True)
            if team == BALL_TEAM and cell not in ("", "nan", "NaN")
        }
        if {"bb_left", "bb_top", "bb_width", "bb_height"} <= set(box):
            width, height = box["bb_width"], box["bb_height"]
            balls[int(float(row[0]))] = BallTruth(
                box["bb_left"] + width / 2,
                box["bb_top"] + height / 2,
                max(width, height),
            )
    return balls


def read_soccernet_balls(path: Path) -> dict[int, BallTruth]:
    """Zero-based frame number -> ball, from a GSR Labels-GameState.json.

    Frames with more than one ball label are ambiguous and left out."""
    data = json.loads(path.read_text(encoding="utf-8"))
    frames = {
        image["image_id"]: source_frame_number(image["file_name"])
        for image in data["images"]
    }
    found: dict[int, list[BallTruth]] = {}
    for annotation in data["annotations"]:
        box = annotation.get("bbox_image")
        if annotation.get("category_id") != SOCCERNET_BALL or not box:
            continue
        width, height = float(box["w"]), float(box["h"])
        found.setdefault(frames[annotation["image_id"]], []).append(
            BallTruth(
                float(box["x"]) + width / 2,
                float(box["y"]) + height / 2,
                max(width, height),
            )
        )
    return {frame: balls[0] for frame, balls in found.items() if len(balls) == 1}


def _ratio(part: int, whole: int) -> float | None:
    return part / whole if whole else None


@dataclass(frozen=True)
class DetectionScore:
    frames: int
    labelled_frames: int
    found: int  # Labelled frames with any candidate on the ball.
    top_found: int  # ... whose most confident candidate is on the ball.
    candidates: int
    false_candidates: int

    @property
    def recall(self) -> float | None:
        return _ratio(self.found, self.labelled_frames)

    @property
    def top_recall(self) -> float | None:
        return _ratio(self.top_found, self.labelled_frames)

    @property
    def precision(self) -> float | None:
        return _ratio(self.candidates - self.false_candidates, self.candidates)


def score_detection(
    truth: Mapping[int, BallTruth], candidates: Mapping[int, Sequence[BallCandidate]]
) -> DetectionScore:
    """Score the candidates of every processed frame (the keys of candidates).

    One candidate per frame can be true: the most confident one on the ball."""
    labelled = found = top_found = total = false = 0
    for frame, items in candidates.items():
        ranked = sorted(items, key=lambda item: -item.confidence)
        total += len(ranked)
        ball = truth.get(frame)
        hits = [ball is not None and ball.matches(c.x, c.y) for c in ranked]
        if ball is not None:
            labelled += 1
            found += any(hits)
            top_found += bool(hits) and hits[0]
        false += len(ranked) - (1 if any(hits) else 0)
    return DetectionScore(len(candidates), labelled, found, top_found, total, false)


@dataclass(frozen=True)
class TrackScore:
    frames: int
    labelled_frames: int
    correct: int
    wrong: int  # Tracked, but away from the labelled ball.
    missing: int  # Labelled ball, no tracked position.
    detected: int
    interpolated: int
    unlabelled_tracked: int  # Tracked where no ball is labelled.
    median_error_px: float | None

    @property
    def recall(self) -> float | None:
        return _ratio(self.correct, self.labelled_frames)

    @property
    def precision(self) -> float | None:
        return _ratio(self.correct, self.correct + self.wrong)

    @property
    def coverage(self) -> float | None:
        return _ratio(self.detected + self.interpolated, self.frames)


def score_track(
    truth: Mapping[int, BallTruth], track: Sequence[BallObservation]
) -> TrackScore:
    labelled = correct = wrong = missing = unlabelled = 0
    errors = []
    for item in track:
        ball = truth.get(item.frame_number)
        tracked = item.state != "missing"
        if ball is None:
            unlabelled += tracked
            continue
        labelled += 1
        if not tracked:
            missing += 1
        elif ball.matches(item.x, item.y):
            correct += 1
            errors.append(math.dist((item.x, item.y), (ball.x, ball.y)))
        else:
            wrong += 1
    return TrackScore(
        frames=len(track),
        labelled_frames=labelled,
        correct=correct,
        wrong=wrong,
        missing=missing,
        detected=sum(item.state == "detected" for item in track),
        interpolated=sum(item.state == "interpolated" for item in track),
        unlabelled_tracked=unlabelled,
        median_error_px=statistics.median(errors) if errors else None,
    )
