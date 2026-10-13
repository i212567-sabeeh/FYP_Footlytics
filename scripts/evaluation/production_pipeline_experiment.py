"""Run the production detection -> tracking -> mapping stages offline with named
setting changes, for controlled experiments on the five-minute example clip.

The stages are the production functions and artifact writers themselves
(app.cv.pipeline.detect_video, app.cv.tracking_pipeline.track_detections,
app.cv.coordinate_pipeline.map_tracking with Detection/Tracking/
CoordinateArtifact), called with a copy of the live settings in which only the
--set overrides differ. Artifacts go to a git-ignored experiment folder; the
live database is read only for the match's video and calibration, and nothing
is written to it or to live storage. Weights are the live file, by path, with
its SHA-256 recorded.

    python scripts/evaluation/production_pipeline_experiment.py --name 2560-s2 \
        --set yolo_image_size=2560 --set detection_frame_stride=2

A tracker-only experiment reuses another experiment's detection CSV (hash-checked)
and may change only ByteTrack settings, plus the experiment-only --fuse-score:

    python scripts/evaluation/production_pipeline_experiment.py --name t-nofuse \
        --detections-from 2560-s1 --fuse-score false

Score the result with:

    python scripts/evaluation/production_kpi_validation.py \
        --experiment storage/evaluation/production-kpi/experiments/2560-s2
"""

import argparse
import hashlib
import json
import os
import platform
import re
import resource
import shutil
import sqlite3
import subprocess
import sys
import time
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.config import Settings  # noqa: E402
from app.cv.coordinate_pipeline import map_tracking  # noqa: E402
from app.cv.detector import YoloPlayerDetector  # noqa: E402
from app.cv.pipeline import detect_video  # noqa: E402
from app.cv.player_position import PITCH_TOLERANCE_METRES  # noqa: E402
from app.cv.roi import build_pitch_roi  # noqa: E402
from app.cv.tracker import ByteTrackTracker  # noqa: E402
from app.cv.tracking_pipeline import track_detections  # noqa: E402
from app.schemas.coordinates import CoordinateSummary  # noqa: E402
from app.schemas.detection import DetectionSummary  # noqa: E402
from app.schemas.tracking import TrackingSummary  # noqa: E402
from app.services.coordinate_artifacts import CoordinateArtifact  # noqa: E402
from app.services.detection_artifacts import DetectionArtifact  # noqa: E402
from app.services.tracking_artifacts import TrackingArtifact  # noqa: E402

EXPERIMENTS = ROOT / "storage/evaluation/production-kpi/experiments"
# Only settings of the measured stages may change; everything else stays live.
ALLOWED = {
    "yolo_image_size": int,
    "detection_frame_stride": int,
    "yolo_confidence": float,
    "track_high_thresh": float,
    "track_low_thresh": float,
    "track_match_thresh": float,
    "track_buffer": int,
}
TRACKER_KEYS = {
    "track_high_thresh",
    "track_low_thresh",
    "track_match_thresh",
    "track_buffer",
}
RECORDED = (
    "yolo_model",
    "yolo_confidence",
    "yolo_image_size",
    "detection_frame_stride",
    "detection_roi_enabled",
    "device",
    "track_high_thresh",
    "track_low_thresh",
    "track_match_thresh",
    "track_buffer",
)
DETECTION_JOB, TRACKING_JOB, COORDINATE_JOB = 1, 2, 3


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def usage() -> tuple[float, float]:
    """CPU seconds and peak resident memory (MB) of this process so far."""
    used = resource.getrusage(resource.RUSAGE_SELF)
    return used.ru_utime + used.ru_stime, used.ru_maxrss / 1024


def parse_overrides(items: list[str]) -> dict:
    overrides = {}
    for item in items:
        key, _, value = item.partition("=")
        if key not in ALLOWED or not value:
            raise SystemExit(f"--set accepts {sorted(ALLOWED)} as key=value")
        overrides[key] = ALLOWED[key](value)
    return overrides


def match_inputs(live: Settings, match_id: int) -> dict:
    """The match's active video and calibration (read-only database access)."""
    path = Path(live.database_url.removeprefix("sqlite:///")).resolve()
    db = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    video = db.execute(
        "SELECT * FROM match_videos WHERE match_id = ? AND is_active = 1", (match_id,)
    ).fetchone()
    calibration = db.execute(
        "SELECT * FROM pitch_calibrations WHERE match_id = ?", (match_id,)
    ).fetchone()
    if video is None or calibration is None:
        raise SystemExit(f"Match {match_id} needs an active video and a calibration")
    updated = datetime.fromisoformat(calibration["updated_at"]).replace(tzinfo=UTC)
    return {
        "video_id": video["id"],
        "video_path": live.storage_dir / video["relative_storage_path"],
        "video_sha256": video["sha256"],
        "calibration": {
            "id": calibration["id"],
            "updated_at": updated.isoformat(),
            "image_points": json.loads(calibration["image_points"]),
            "pitch_points": json.loads(calibration["pitch_points"]),
            "homography_matrix": json.loads(calibration["homography_matrix"]),
            "pitch_length_metres": calibration["pitch_length_metres"],
            "pitch_width_metres": calibration["pitch_width_metres"],
            "image_width": calibration["image_width"],
            "image_height": calibration["image_height"],
        },
    }


def video_facts(path: Path) -> dict:
    capture = cv2.VideoCapture(str(path))
    try:
        if not capture.isOpened():
            raise SystemExit("The experiment video cannot be opened")
        frames = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
        fps = float(capture.get(cv2.CAP_PROP_FPS))
        return {
            "width": int(capture.get(cv2.CAP_PROP_FRAME_WIDTH)),
            "height": int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT)),
            "fps": fps,
            "frames": frames,
            "duration_seconds": frames / fps,
        }
    finally:
        capture.release()


def progress_printer(stage: str):
    shown = {"percent": -10}

    def report(done: int, total: int | None) -> None:
        percent = int(100 * done / total) if total else 0
        if percent >= shown["percent"] + 10:
            shown["percent"] = percent
            print(json.dumps({"stage": stage, "percent": percent}), flush=True)

    return report


def run_detection(settings, args, inputs, video_path, roi, width, height):
    """Detection, exactly as the detection worker runs it."""
    calibration = inputs["calibration"]
    detector = YoloPlayerDetector(settings)
    with DetectionArtifact(
        settings, args.match_id, inputs["video_id"], DETECTION_JOB, 0
    ) as artifact:
        run = detect_video(
            video_path,
            detector,
            stride=settings.detection_frame_stride,
            image_width=width,
            image_height=height,
            roi=roi,
            confidence_threshold=settings.yolo_confidence,
            write_frame=artifact.write_frame,
            progress=progress_printer("detection"),
        )
        detection = {
            **asdict(run),
            "average_detections_per_processed_frame": run.total_detections
            / run.processed_frames,
            "frame_stride": settings.detection_frame_stride,
            "frame_width": width,
            "frame_height": height,
            "model": detector.model_name,
            "device": detector.device,
            "confidence_threshold": settings.yolo_confidence,
            "candidate_confidence_threshold": settings.detection_candidate_confidence,
            "inference_image_size": settings.yolo_image_size,
            "roi_filter_applied": roi is not None,
            "roi_skip_reason": None if roi else "ROI unavailable or disabled",
            "calibration_id": calibration["id"],
            "calibration_updated_at": calibration["updated_at"],
            "artifact_format": "csv",
        }
        detection_path = artifact.publish()
        artifact.keep()
    return detection_path, detection, detector.device


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--name", required=True, help="experiment folder name")
    parser.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    parser.add_argument("--match-id", type=int, default=5)
    parser.add_argument(
        "--video",
        default=None,
        help="Alternative clip on the same canvas (default: the match video)",
    )
    parser.add_argument(
        "--raw-start",
        type=int,
        default=0,
        help="Raw first-half frame shown as clip frame 0 (evaluation alignment)",
    )
    parser.add_argument(
        "--detections-from",
        default=None,
        help="Reuse another experiment's detections (tracker-only experiment)",
    )
    parser.add_argument(
        "--fuse-score",
        choices=["true", "false"],
        default=None,
        help="Experiment-only ByteTrack override (production fixes it to true)",
    )
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", args.name):
        raise SystemExit("Use a short folder-safe experiment name")
    folder = EXPERIMENTS / args.name
    if folder.exists():
        raise SystemExit(f"{folder} exists; choose a new name (results are kept)")
    overrides = parse_overrides(args.set)
    source = None
    if args.detections_from:
        if set(overrides) - TRACKER_KEYS or args.video or args.raw_start:
            raise SystemExit("Reused detections allow only tracker settings to change")
        source = json.loads(
            (EXPERIMENTS / args.detections_from / "experiment.json").read_text(
                encoding="utf-8"
            )
        )
        overrides = {**source["overrides"], **overrides}
        args.video, args.raw_start = (
            str(ROOT / source["video"]["path"]),
            source["video"]["raw_start_frame"],
        )
    live = Settings()
    inputs = match_inputs(live, args.match_id)
    weights = live.storage_dir / "models" / Path(live.yolo_model).name
    if not weights.is_file():
        raise SystemExit("The live model weights are missing; nothing is downloaded")
    settings = Settings(
        storage_dir=folder / "storage",
        # The live weights by path: a bare name would resolve (and download)
        # inside the experiment storage instead.
        yolo_model=str(weights.relative_to(ROOT)),
        **overrides,
    )
    video_path = Path(args.video).resolve() if args.video else inputs["video_path"]
    facts = video_facts(video_path)
    calibration = inputs["calibration"]
    width, height = calibration["image_width"], calibration["image_height"]
    if (facts["width"], facts["height"]) != (width, height):
        raise SystemExit("The clip does not match the calibration canvas")
    folder.mkdir(parents=True)
    started = time.monotonic()
    timings = {}

    # Detection, exactly as the detection worker runs it.
    roi = (
        build_pitch_roi(
            calibration["image_points"],
            calibration["pitch_points"],
            calibration["pitch_length_metres"],
            calibration["pitch_width_metres"],
            width,
            height,
        )
        if settings.detection_roi_enabled
        else None
    )
    stage_start, cpu_start = time.monotonic(), usage()[0]
    if source:
        # Tracker-only experiment: the identical detection CSV (hash-checked).
        source_path = (
            EXPERIMENTS
            / args.detections_from
            / "storage"
            / source["detection"]["artifact"]
        )
        if sha256(source_path) != source["detection"]["sha256"]:
            raise SystemExit("The reused detections changed")
        detection_path = source["detection"]["artifact"]
        (settings.storage_dir / detection_path).parent.mkdir(parents=True)
        shutil.copy2(source_path, settings.storage_dir / detection_path)
        detection = source["detection"]["summary"]
        device = detection["device"]
        timings["detection"] = {
            **source["timings"]["detection"],
            "reused_from": args.detections_from,
        }
    else:
        detection_path, detection, device = run_detection(
            settings, args, inputs, video_path, roi, width, height
        )
        timings["detection"] = {
            "seconds": time.monotonic() - stage_start,
            "cpu_seconds": usage()[0] - cpu_start,
        }
    detection_summary = DetectionSummary.model_validate(detection)

    # Tracking, exactly as the tracking worker runs it.
    stage_start, cpu_start = time.monotonic(), usage()[0]
    tracker = ByteTrackTracker(
        settings,
        match_id=args.match_id,
        image_width=width,
        image_height=height,
        frame_stride=detection_summary.frame_stride,
    )
    tracker_overrides = {}
    if args.fuse_score is not None:
        # Experiment-only: production fixes fuse_score=True (app.cv.tracker).
        tracker._tracker.args.fuse_score = args.fuse_score == "true"
        tracker_overrides["fuse_score"] = tracker._tracker.args.fuse_score
    with TrackingArtifact(
        settings, args.match_id, inputs["video_id"], TRACKING_JOB, 0
    ) as artifact:
        run = track_detections(
            settings.storage_dir / detection_path,
            detection_summary,
            tracker,
            duration=facts["duration_seconds"],
            write_frame=artifact.write_tracks,
            progress=progress_printer("tracking"),
        )
        tracking = {
            **asdict(run),
            "frame_stride": detection_summary.frame_stride,
            "frame_width": width,
            "frame_height": height,
            "detection_job_id": DETECTION_JOB,
            "detection_attempt": 0,
            "tracker": "bytetrack",
            "artifact_format": "csv",
            "track_high_thresh": settings.track_high_thresh,
            "track_low_thresh": settings.track_low_thresh,
            "track_match_thresh": settings.track_match_thresh,
            "track_buffer": settings.track_buffer,
            "track_buffer_updates": tracker.track_buffer_updates,
            "track_buffer_seconds": tracker.track_buffer_updates
            * detection_summary.frame_stride
            / facts["fps"],
            "low_confidence_association": detection_summary.stored_confidence_threshold
            <= settings.track_low_thresh,
        }
        tracks_path = artifact.publish()
        artifact.keep()
    timings["tracking"] = {
        "seconds": time.monotonic() - stage_start,
        "cpu_seconds": usage()[0] - cpu_start,
    }
    tracking_summary = TrackingSummary.model_validate(tracking)

    # Coordinate mapping, exactly as the mapping worker runs it.
    stage_start, cpu_start = time.monotonic(), usage()[0]
    with CoordinateArtifact(
        settings, args.match_id, inputs["video_id"], COORDINATE_JOB, 0
    ) as artifact:
        run = map_tracking(
            settings.storage_dir / tracks_path,
            detection_summary,
            tracking_summary,
            facts["duration_seconds"],
            calibration["homography_matrix"],
            calibration["pitch_length_metres"],
            calibration["pitch_width_metres"],
            write_position=artifact.write_position,
            progress=progress_printer("mapping"),
        )
        coordinates = CoordinateSummary(
            **asdict(run),
            tracking_job_id=TRACKING_JOB,
            tracking_attempt=0,
            calibration_id=calibration["id"],
            calibration_updated_at=calibration["updated_at"],
            pitch_length_metres=calibration["pitch_length_metres"],
            pitch_width_metres=calibration["pitch_width_metres"],
            bounds_tolerance_metres=PITCH_TOLERANCE_METRES,
        ).model_dump(mode="json")
        coordinates_path = artifact.publish()
        artifact.keep()
    timings["mapping"] = {
        "seconds": time.monotonic() - stage_start,
        "cpu_seconds": usage()[0] - cpu_start,
    }
    import torch

    record = {
        "name": args.name,
        "created_at": datetime.now(UTC).isoformat(),
        "code_revision": subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True
        ).stdout.strip(),
        "match_id": args.match_id,
        "overrides": overrides,
        "detections_from": args.detections_from,
        "tracker_overrides": tracker_overrides,
        "settings": {name: getattr(settings, name) for name in RECORDED}
        | {"detection_candidate_confidence": settings.detection_candidate_confidence},
        "weights": {"path": str(weights.relative_to(ROOT)), "sha256": sha256(weights)},
        "video": {
            "path": str(video_path.relative_to(ROOT))
            if video_path.is_relative_to(ROOT)
            else str(video_path),
            "sha256": sha256(video_path),
            "raw_start_frame": args.raw_start,
            **facts,
        },
        "calibration": calibration,
        "detection": {"summary": detection, "artifact": detection_path},
        "tracking": {"summary": tracking, "artifact": tracks_path},
        "coordinates": {"summary": coordinates, "artifact": coordinates_path},
        "timings": timings,
        "total_seconds": time.monotonic() - started,
        "peak_rss_mb": usage()[1],
        "hardware": {
            "processor": platform.processor() or platform.machine(),
            "logical_cpus": os.cpu_count(),
            "torch_threads": torch.get_num_threads(),
            "device": device,
        },
    }
    for stage, key in (
        ("detection", detection_path),
        ("tracking", tracks_path),
        ("coordinates", coordinates_path),
    ):
        record[stage]["sha256"] = sha256(settings.storage_dir / key)
    (folder / "experiment.json").write_text(
        json.dumps(record, indent=2, default=lambda v: np.asarray(v).tolist()) + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "name": args.name,
                "overrides": overrides,
                "timings": timings,
                "peak_rss_mb": record["peak_rss_mb"],
                "tracks": tracking["unique_tracks"],
                "track_rows": tracking["total_track_rows"],
            }
        ),
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
