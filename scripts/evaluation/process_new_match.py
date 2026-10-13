"""Run the FOOTLYTICS production stages on footage that has no FOOTLYTICS match
record (new-match application test), isolated from the live application.

Stages are the production functions and artifact writers: detect_video,
track_detections (ByteTrack) and classify_tracking (automatic team colours).
Track-level continuity KPIs are computed in image space with the production
coverage rule. No calibration is invented: without a pitch calibration there is
no detection ROI, and coordinate mapping, trajectory cleaning, movement KPIs,
heatmaps and team tactics are reported as unavailable.

    python scripts/evaluation/process_new_match.py --name pilot-2560-s2 \\
        --video storage/evaluation/soccernet-match/pilot.mp4 \\
        --set yolo_image_size=2560 --set detection_frame_stride=2 \\
        --set track_match_thresh=0.9 --output docs/soccernet_match_run
"""

import argparse
import csv
import hashlib
import json
import os
import platform
import re
import resource
import statistics
import subprocess
import sys
import time
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.config import Settings  # noqa: E402
from app.core.teams import TrackTeam  # noqa: E402
from app.cv.detector import YoloPlayerDetector  # noqa: E402
from app.cv.pipeline import detect_video  # noqa: E402
from app.cv.team_pipeline import classify_tracking  # noqa: E402
from app.cv.tracker import ByteTrackTracker  # noqa: E402
from app.cv.tracking_pipeline import track_detections  # noqa: E402
from app.cv.tracking_rows import tracking_rows  # noqa: E402
from app.evaluation.production_kpi import (  # noqa: E402
    lifespan_summary,
    match_boxes,
    summarize,
)
from app.schemas.detection import DetectionSummary  # noqa: E402
from app.schemas.tracking import TrackingSummary  # noqa: E402
from app.services.detection_artifacts import DetectionArtifact  # noqa: E402
from app.services.player_analytics_service import (  # noqa: E402
    LOW_COVERAGE_PERCENT,
    SHORT_FRAGMENT_SECONDS,
    observation_coverage,
)
from app.services.tracking_artifacts import TrackingArtifact  # noqa: E402

WORK = ROOT / "storage/evaluation/soccernet-match"
ALLOWED = {
    "yolo_image_size": int,
    "detection_frame_stride": int,
    "yolo_confidence": float,
    "detection_candidate_confidence": float,
    "track_high_thresh": float,
    "track_low_thresh": float,
    "track_match_thresh": float,
    "track_buffer": int,
}
# Artifact paths need positive identifiers; nothing is written to the database.
MATCH_ID, VIDEO_ID, DETECTION_JOB, TRACKING_JOB = 1, 1, 1, 2
UNAVAILABLE = "unavailable: no pitch calibration for this footage"


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def usage() -> tuple[float, float]:
    used = resource.getrusage(resource.RUSAGE_SELF)
    return used.ru_utime + used.ru_stime, used.ru_maxrss / 1024


def progress_printer(stage: str):
    shown = {"percent": -10}

    def report(done: int, total: int | None) -> None:
        percent = int(100 * done / total) if total else 0
        if percent >= shown["percent"] + 10:
            shown["percent"] = percent
            print(json.dumps({"stage": stage, "percent": percent}), flush=True)

    return report


class FrameReader:
    """Sequential decoder for increasing frame numbers (team colour sampling)."""

    def __init__(self, path: Path):
        self.capture = cv2.VideoCapture(str(path))
        self.position = -1

    def __call__(self, number: int):
        if number <= self.position:
            raise ValueError("Frames must be requested in increasing order")
        while self.position < number - 1:
            self.capture.grab()
            self.position += 1
        ok, frame = self.capture.read()
        self.position += 1
        return frame if ok else None


def video_facts(path: Path) -> dict:
    """Container facts from ffprobe. Broadcast recordings can drop frames, so the
    duration comes from the container and frames are counted, not inferred."""
    probe = json.loads(
        subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-count_packets",
                "-show_entries",
                "stream=width,height,r_frame_rate,nb_read_packets",
                "-show_entries",
                "format=duration",
                "-of",
                "json",
                str(path),
            ],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    )
    stream, duration = probe["streams"][0], float(probe["format"]["duration"])
    frames = int(stream["nb_read_packets"])
    return {
        "width": int(stream["width"]),
        "height": int(stream["height"]),
        "fps": float(Fraction(stream["r_frame_rate"])),
        "measured_fps": frames / duration,
        "frames": frames,
        "duration_seconds": duration,
    }


def coverage_flag(observed: float, percent: float | None) -> str:
    """The production coverage caution as a short flag (player_analytics_service)."""
    if observed <= 0:
        return "single_observation"
    if percent is None:
        return "coverage_unavailable"
    if observed < SHORT_FRAGMENT_SECONDS:
        return "short_fragment"
    return "low_coverage" if percent < LOW_COVERAGE_PERCENT else ""


def detection_rows(path: Path) -> dict[int, list[tuple]]:
    frames: dict[int, list[tuple]] = defaultdict(list)
    with path.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            box = tuple(float(row[k]) for k in ("x1", "y1", "x2", "y2"))
            frames[int(row["frame_number"])].append((box, float(row["confidence"])))
    return frames


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--name", required=True)
    parser.add_argument("--video", required=True)
    parser.add_argument("--set", action="append", default=[], metavar="KEY=VALUE")
    parser.add_argument("--output", required=True, help="small results folder")
    parser.add_argument("--source-note", default="", help="provenance of the clip")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", args.name):
        raise SystemExit("Use a short folder-safe name")
    overrides = {}
    for item in args.set:
        key, _, value = item.partition("=")
        if key not in ALLOWED or not value:
            raise SystemExit(f"--set accepts {sorted(ALLOWED)} as key=value")
        overrides[key] = ALLOWED[key](value)
    folder, output = WORK / args.name, ROOT / args.output / args.name
    if folder.exists():
        raise SystemExit(f"{folder} exists; choose a new name (results are kept)")
    live = Settings()
    weights = live.storage_dir / "models" / Path(live.yolo_model).name
    settings = Settings(
        storage_dir=folder / "storage",
        yolo_model=str(weights.relative_to(ROOT)),
        **overrides,
    )
    video = (ROOT / args.video).resolve()
    facts = video_facts(video)
    folder.mkdir(parents=True)
    output.mkdir(parents=True, exist_ok=True)
    timings, started = {}, time.monotonic()

    # Detection (production detector and writer; no calibration, so no ROI).
    stage, cpu = time.monotonic(), usage()[0]
    detector = YoloPlayerDetector(settings)
    with DetectionArtifact(settings, MATCH_ID, VIDEO_ID, DETECTION_JOB, 0) as artifact:
        run = detect_video(
            video,
            detector,
            stride=settings.detection_frame_stride,
            image_width=facts["width"],
            image_height=facts["height"],
            roi=None,
            confidence_threshold=settings.yolo_confidence,
            write_frame=artifact.write_frame,
            progress=progress_printer("detection"),
        )
        detection = {
            **asdict(run),
            "average_detections_per_processed_frame": run.total_detections
            / run.processed_frames,
            "frame_stride": settings.detection_frame_stride,
            "frame_width": facts["width"],
            "frame_height": facts["height"],
            "model": detector.model_name,
            "device": detector.device,
            "confidence_threshold": settings.yolo_confidence,
            "candidate_confidence_threshold": settings.detection_candidate_confidence,
            "inference_image_size": settings.yolo_image_size,
            "roi_filter_applied": False,
            "roi_skip_reason": "No pitch calibration exists for this footage.",
            # Placeholders required by the production summary schema; no
            # calibration exists and none is used.
            "calibration_id": 0,
            "calibration_updated_at": datetime.now(UTC).isoformat(),
            "artifact_format": "csv",
        }
        detection_path = artifact.publish()
        artifact.keep()
    timings["detection"] = {
        "seconds": time.monotonic() - stage,
        "cpu_seconds": usage()[0] - cpu,
    }
    detection_summary = DetectionSummary.model_validate(detection)

    # Tracking (production ByteTrack wrapper and writer).
    stage, cpu = time.monotonic(), usage()[0]
    tracker = ByteTrackTracker(
        settings,
        match_id=MATCH_ID,
        image_width=facts["width"],
        image_height=facts["height"],
        frame_stride=detection_summary.frame_stride,
    )
    with TrackingArtifact(settings, MATCH_ID, VIDEO_ID, TRACKING_JOB, 0) as artifact:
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
            "frame_width": facts["width"],
            "frame_height": facts["height"],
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
        "seconds": time.monotonic() - stage,
        "cpu_seconds": usage()[0] - cpu,
    }
    tracking_summary = TrackingSummary.model_validate(tracking)

    # Team classification (production automatic mode; no user-seeded colours).
    stage, cpu = time.monotonic(), usage()[0]
    reader = FrameReader(video)
    classification = classify_tracking(
        settings.storage_dir / tracks_path,
        detection_summary,
        tracking_summary,
        facts["duration_seconds"],
        settings,
        load_frame=reader,
        progress=progress_printer("teams"),
    )
    reader.capture.release()
    timings["team_classification"] = {
        "seconds": time.monotonic() - stage,
        "cpu_seconds": usage()[0] - cpu,
    }

    # Image-space statistics and track-level continuity KPIs.
    detections = detection_rows(settings.storage_dir / detection_path)
    tracks: dict[int, list] = defaultdict(list)
    by_frame: dict[int, list] = defaultdict(list)
    for row in tracking_rows(
        settings.storage_dir / tracks_path, detection_summary, facts["duration_seconds"]
    ):
        tracks[row.track_id].append(row)
        by_frame[row.frame].append(row.box)
    processed = range(
        0, detection_summary.decoded_frames, settings.detection_frame_stride
    )
    reported_total = assigned = candidates = 0
    heights = []
    for f in processed:
        reported = [
            b for b, c in detections.get(f, []) if c >= settings.yolo_confidence
        ]
        candidates += sum(
            c < settings.yolo_confidence for _, c in detections.get(f, [])
        )
        heights += [b[3] - b[1] for b in reported]
        reported_total += len(reported)
        assigned += len(match_boxes(reported, by_frame.get(f, [])))
    teams = {p.track_id: p for p in classification.predictions}
    duration = facts["duration_seconds"]
    lifespans, rows = {}, []
    for track_id, observations in sorted(tracks.items()):
        first, last = observations[0], observations[-1]
        lifespan = last.timestamp - first.timestamp
        lifespans[track_id] = lifespan
        coverage = observation_coverage(lifespan, duration)
        prediction = teams.get(track_id)
        rows.append(
            {
                "track_id": track_id,
                "first_frame": first.frame,
                "last_frame": last.frame,
                "first_seconds": round(first.timestamp, 3),
                "last_seconds": round(last.timestamp, 3),
                "observed_duration_seconds": round(lifespan, 3),
                "observations": len(observations),
                "video_coverage_percent": round(
                    coverage["observed_coverage_percent"], 3
                )
                if coverage["observed_coverage_percent"] is not None
                else None,
                "coverage_flag": coverage_flag(
                    lifespan, coverage["observed_coverage_percent"]
                ),
                "median_box_height_px": round(
                    statistics.median(o.box[3] - o.box[1] for o in observations), 1
                ),
                "team": prediction.team.value
                if prediction
                else TrackTeam.UNKNOWN.value,
                "team_confidence": round(prediction.confidence, 3) if prediction else 0,
                "team_unknown_reason": prediction.rejection_reason
                if prediction
                else None,
                # Metric KPIs need pitch coordinates (see summary.json).
                "distance_m": "n/a",
                "average_speed_mps": "n/a",
                "sustained_1s_peak_mps": "n/a",
                "sprint_eligible": "n/a",
                "sprint_count": "n/a",
            }
        )
    longest = sorted(
        rows, key=lambda r: (-r["observed_duration_seconds"], r["track_id"])
    )
    observations_total = sum(r["observations"] for r in rows)
    long_rows = sum(
        r["observations"]
        for r in rows
        if r["observed_duration_seconds"] >= SHORT_FRAGMENT_SECONDS
    )
    team_counts = Counter(r["team"] for r in rows)
    summary = {
        "generated_at": datetime.now(UTC).isoformat(),
        "name": args.name,
        "video": {
            "path": str(video.relative_to(ROOT)),
            "sha256": sha256(video),
            "source": args.source_note,
            **facts,
        },
        "detection": {
            "total_video_frames": detection_summary.decoded_frames,
            "processed_frames": detection_summary.processed_frames,
            "reported_detections": reported_total,
            "candidate_detections_below_reported_threshold": candidates,
            "stored_detections": reported_total + candidates,
            "average_reported_per_processed_frame": reported_total
            / detection_summary.processed_frames,
            "reported_box_height_px": summarize(heights),
            "accuracy": "No detection accuracy ground truth available for this run.",
        },
        "tracking": {
            "unique_track_ids": len(tracks),
            "total_track_observations": observations_total,
            "reported_detections_entering_tracks_percent": 100
            * assigned
            / max(1, reported_total),
            "track_duration_seconds": lifespan_summary(lifespans),
            "longest_tracks": [
                {
                    k: r[k]
                    for k in (
                        "track_id",
                        "observed_duration_seconds",
                        "video_coverage_percent",
                        "observations",
                        "team",
                    )
                }
                for r in longest[:10]
            ],
            "accuracy": "No persistent ground-truth identities: IDF1, MOTA and ID "
            "switches cannot be measured.",
        },
        "team_classification": {
            "mode": "automatic (median Lab k-means); no user-seeded colours",
            "team_a_tracks": team_counts[TrackTeam.TEAM_A.value],
            "team_b_tracks": team_counts[TrackTeam.TEAM_B.value],
            "unknown_tracks": team_counts[TrackTeam.UNKNOWN.value],
            "classified_percent": 100
            * (len(rows) - team_counts[TrackTeam.UNKNOWN.value])
            / max(1, len(rows)),
            "sampled_frames": classification.sampled_frames,
            "valid_samples": classification.valid_samples,
            "diagnostics": classification.diagnostics,
        },
        "track_kpis": {
            "basis": "image-space track-level KPIs; Track ID is not a footballer",
            "total_tracks": len(rows),
            "tracks_at_least_15_s": sum(
                r["observed_duration_seconds"] >= 15 for r in rows
            ),
            "tracks_at_least_30_s": sum(
                r["observed_duration_seconds"] >= 30 for r in rows
            ),
            "longest_track_seconds": longest[0]["observed_duration_seconds"]
            if rows
            else None,
            "median_observed_seconds": statistics.median(lifespans.values())
            if rows
            else None,
            "useful_coverage_percent": 100 * long_rows / max(1, observations_total),
            "useful_coverage_definition": "share of track observations in tracks "
            f"observed at least {SHORT_FRAGMENT_SECONDS:g} s (the production report's "
            "track-table threshold)",
            "distance_speed_peak_sprints": UNAVAILABLE,
            "csv_na_columns": "distance_m, average_speed_mps, sustained_1s_peak_mps, "
            "sprint_eligible and sprint_count are n/a: they need pitch coordinates",
            "coverage_flag": "production cautions: single_observation, "
            f"short_fragment (< {SHORT_FRAGMENT_SECONDS:g} s), low_coverage "
            f"(< {LOW_COVERAGE_PERCENT:g} % of the video)",
        },
        "unavailable_stages": {
            "coordinate_mapping": UNAVAILABLE,
            "trajectory_cleaning": UNAVAILABLE,
            "movement_kpis": UNAVAILABLE,
            "heatmaps": UNAVAILABLE,
            "team_tactics": UNAVAILABLE + " (and team labels are insufficient)",
            "pdf_report": "unavailable: the production report needs movement analytics",
        },
        "timings": timings,
        "total_seconds": time.monotonic() - started,
        "peak_rss_mb": usage()[1],
    }
    import torch

    config = {
        "settings": {
            key: getattr(settings, key)
            for key in (
                "yolo_model",
                "yolo_image_size",
                "detection_frame_stride",
                "yolo_confidence",
                "detection_candidate_confidence",
                "device",
                "track_high_thresh",
                "track_low_thresh",
                "track_match_thresh",
                "track_buffer",
                "team_sample_interval",
                "team_max_samples_per_track",
                "team_min_samples",
                "team_min_crop_width",
                "team_min_crop_height",
                "team_unknown_threshold",
            )
        },
        "overrides_of_live_defaults": overrides,
        "derived": {
            "fuse_score": True,
            "new_track_thresh": settings.track_high_thresh,
            "track_buffer_updates": tracker.track_buffer_updates,
            "track_buffer_seconds": tracking["track_buffer_seconds"],
            "device_resolved": detector.device,
            "roi": "not applied (no calibration)",
            "calibration": "none; the detection summary's calibration_id 0 and "
            "calibration_updated_at are schema placeholders",
        },
        "weights": {"path": settings.yolo_model, "sha256": sha256(weights)},
        "software": {
            "python": platform.python_version(),
            "torch": torch.__version__,
            "cv2": cv2.__version__,
            "numpy": np.__version__,
            "torch_threads": torch.get_num_threads(),
            "logical_cpus": os.cpu_count(),
        },
        "artifacts": {
            "detections": str(
                (settings.storage_dir / detection_path).relative_to(ROOT)
            ),
            "tracks": str((settings.storage_dir / tracks_path).relative_to(ROOT)),
        },
    }
    (output / "processing_config.json").write_text(
        json.dumps(config, indent=2) + "\n", encoding="utf-8"
    )
    (output / "summary.json").write_text(
        json.dumps(summary, indent=2, default=float) + "\n", encoding="utf-8"
    )
    with (output / "track_kpis.csv").open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(
            stream, fieldnames=list(rows[0]) if rows else ["track_id"]
        )
        writer.writeheader()
        writer.writerows(rows)
    print(
        json.dumps(
            {k: summary[k] for k in ("detection", "tracking")}, indent=1, default=float
        )
    )
    print(
        json.dumps(
            {k: summary[k] for k in ("team_classification", "track_kpis", "timings")},
            indent=1,
            default=float,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
