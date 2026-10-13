"""Production-configuration KPI validation on SoccerTrack v2 match 128058.

Scores the saved production run of the FYP five-minute example (FOOTLYTICS
match 5: SoccerTrack v2 match 128058, first half, frames 0-7499 rendered on the
distortion-corrected canvas) against SoccerTrack v2 ground truth. Separate from
the frozen Phase 15 evaluation; the live database and artifacts are read only.

* Detection and tracking at IoU 0.5 (Phase 15 metric code) use the curated MOT
  boxes where the MOT clip overlaps the run (frames 5950-7499, 62 s). The
  game-state boxes are not person extents for this match, so IoU against them
  would be meaningless.
* The full five minutes use game-state foot points matched within
  FOOT_THRESHOLD_PX (calibrated on that overlap): fragmentation, identity
  coverage, position error, speed, distance and sprints.
* Detection, tracking and coordinate mapping are the saved production outputs.
  Trajectory cleaning and track analytics are recomputed in memory with the
  current code (the saved results predate the 1 m boundary band and sustained
  peaks); nothing is published or changed.

Inputs: scripts/evaluation/fetch_soccertrack_gt.py output and the published
calibration files. Outputs: docs/production_kpi_validation/ (summaries) and
storage/evaluation/production-kpi/ (per-frame detail, git-ignored).

    python scripts/evaluation/production_kpi_validation.py --live-default-detection
"""

import argparse
import ast
import csv
import hashlib
import importlib
import json
import math
import platform
import sqlite3
import subprocess
import sys
import time
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.analytics.player import calculate_players  # noqa: E402
from app.analytics.trajectory_rows import read_trajectories  # noqa: E402
from app.core.config import Settings  # noqa: E402
from app.cv.homography import transform_points  # noqa: E402
from app.cv.player_position import PITCH_TOLERANCE_METRES  # noqa: E402
from app.cv.trajectory_pipeline import clean_coordinates  # noqa: E402
from app.evaluation.detection import evaluate_detection  # noqa: E402
from app.evaluation.production_kpi import (  # noqa: E402
    MovementWindow,
    compare_runs,
    coverage_summary,
    event_identity,
    identity_coverage,
    integrate_speed,
    lifespan_summary,
    match_boxes,
    match_events,
    match_points,
    matched_runs,
    movement_errors,
    pitch_areas,
    point_detection_counts,
    point_tracking_metrics,
    position_errors,
    run_kpis,
    summarize,
    track_lifespans,
    window_pairs,
)
from app.evaluation.schemas import (  # noqa: E402
    Clip,
    ClipData,
    FileRef,
    Frame,
    Observation,
)
from app.evaluation.soccertrack import (  # noqa: E402
    alignment_scores,
    canvas_intrinsics,
    centre_to_corner,
    fraction_to_corner,
    rectify_boxes,
    rectify_points,
    rounding_grid,
)
from app.evaluation.tracking import evaluate_tracking  # noqa: E402
from app.schemas.coordinates import CoordinateSummary  # noqa: E402
from app.schemas.trajectories import TrajectorySummary  # noqa: E402
from app.services.player_analytics_service import (  # noqa: E402
    LOW_COVERAGE_PERCENT,
    SHORT_FRAGMENT_SECONDS,
)
from app.services.trajectory_artifacts import (  # noqa: E402
    COLUMNS as TRAJECTORY_COLUMNS,
)
from app.services.trajectory_artifacts import TrajectoryArtifact  # noqa: E402

GT_DIR = ROOT / "data/external/soccertrack_v2/128058"
CALIBRATION_DIR = ROOT / "storage/raw/soccertrack_v2/128058/calibration"
SUMMARY_DIR = ROOT / "docs/production_kpi_validation"
DETAIL_DIR = ROOT / "storage/evaluation/production-kpi"
GSR_FILE = "gsr_128058_1st_frames_1-7510.csv"
PROVIDER_FILE = "provider_128058_1st_tracking.csv"
MOT_FILE = "mot_128058.txt"
MOT_CLIP = "mot_clip_128058.mp4"
RAW_VIDEO = ROOT / "storage/raw/soccertrack_v2/128058/128058_panorama_1st_half.mp4"
# Measured: MOT clip frame 0 is pixel-identical to raw (= production) frame 5950,
# and clip frame 1000 to frame 6950 (--verify-mot-start repeats the check).
MOT_START = 5950
# Provider frame = GSR frame + 276 reproduces every rounded location; each run
# re-checks it below. GSR frame k is 1-based video frame k (release v1.2).
PROVIDER_OFFSET = 276
# p95 distance between IoU-matched production detections' feet and reference
# feet on the MOT overlap was 18.7 px.
FOOT_THRESHOLD_PX = 20.0
IOU_THRESHOLD = 0.5
FPS = 25.0
LENGTH, WIDTH = 105.0, 68.0
CORNERS = ((0.0, 0.0), (105.0, 0.0), (105.0, 68.0), (0.0, 68.0))
KPI_FIELDS = (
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
    "trajectory_max_plausible_speed_mps",
    "trajectory_max_gap_seconds",
    "pitch_boundary_tolerance_metres",
    "trajectory_smoothing_window",
    "trajectory_smoothing_max_shift_metres",
    "player_speed_window_seconds",
    "player_peak_speed_window_seconds",
    "player_sprint_speed_threshold_mps",
    "player_sprint_min_duration_seconds",
    "player_heatmap_bins_x",
    "player_heatmap_bins_y",
)
FIXED_IN_CODE = {
    "detection": {
        "model": "Ultralytics YOLO object-detection weights (app.cv.detector)",
        "classes": "person only (the model's single 'person' class)",
        "inference_floor": "min(YOLO_CONFIDENCE, TRACK_LOW_THRESH); boxes below "
        "YOLO_CONFIDENCE are kept only as ByteTrack candidates",
        "reported_detection": "confidence >= YOLO_CONFIDENCE",
        "nms": "Ultralytics predict defaults (IoU 0.7, at most 300 boxes)",
        "box_output": "original-image pixels, clipped at the image edges",
        "roi": "box bottom-centre inside the calibrated four-corner pitch polygon, "
        "2 px tolerance (app.cv.roi)",
        "frame_sampling": "every DETECTION_FRAME_STRIDE-th decoded frame",
    },
    "tracking": {
        "tracker": "Ultralytics BYTETracker with a per-match ID counter "
        "(app.cv.tracker)",
        "new_track_thresh": "TRACK_HIGH_THRESH",
        "fuse_score": True,
        "track_buffer_updates": "max(1, TRACK_BUFFER // DETECTION_FRAME_STRIDE)",
        "update_rate": "one update per sampled frame (source FPS / stride)",
    },
    "coordinates": {
        "ground_point": "box bottom centre ((x1 + x2) / 2, y2)",
        "transform": "saved 3x3 homography, calibration-image pixels to metres",
        "axes": "corner origin; x along the length, y across the width towards "
        "the camera-side touchline",
        "inside_pitch_tolerance_metres": PITCH_TOLERANCE_METRES,
    },
    "trajectory_cleaning": {
        "method": "neighbor_filter_time_residual_median_v1",
        "boundary": "inside / near_boundary within PITCH_BOUNDARY_TOLERANCE_METRES "
        "(usable, never clamped) / outside (rejected)",
        "isolated_jump": "rejected when both adjacent steps exceed the plausible "
        "speed but the neighbours agree with each other",
        "segments": "persistent jumps and gaps over TRAJECTORY_MAX_GAP_SECONDS "
        "start a new segment",
        "smoothing": "median residual from a time-linear baseline over "
        "TRAJECTORY_SMOOTHING_WINDOW points, half step, capped",
        "interpolation": "none",
    },
    "analytics": {
        "movement_windows": "minimum_time_windows_v2: windows of at least "
        "PLAYER_SPEED_WINDOW_SECONDS inside continuous usable runs",
        "distance": "sum of window displacements of cleaned positions",
        "average_speed": "distance / active duration",
        "peak_speed": "sustained_window_mean_v1: highest mean speed over spans of "
        "at least PLAYER_PEAK_SPEED_WINDOW_SECONDS",
        "sprint": "union of overlapping spans with mean speed >= the threshold, "
        "trimmed to qualifying windows, lasting >= the minimum duration",
        "sprint_eligibility": "a continuous run of at least max(peak window, "
        "minimum sprint duration)",
        "short_fragment_seconds": SHORT_FRAGMENT_SECONDS,
        "low_coverage_percent": LOW_COVERAGE_PERCENT,
    },
}


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def git(*args: str) -> str:
    result = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)
    return result.stdout.strip()


def rows(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def box(row: dict) -> tuple[float, float, float, float]:
    return tuple(float(row[key]) for key in ("x1", "y1", "x2", "y2"))


def foot(item: tuple[float, float, float, float]) -> tuple[float, float]:
    return ((item[0] + item[2]) / 2, item[3])


def load_run(settings: Settings, match_id: int) -> SimpleNamespace:
    """The production run's saved provenance (read-only database access)."""
    path = Path(settings.database_url.removeprefix("sqlite:///")).resolve()
    db = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row

    def latest(job_type: str) -> sqlite3.Row:
        row = db.execute(
            "SELECT * FROM processing_jobs WHERE match_id = ? AND job_type = ? "
            "AND status IN ('completed', 'completed_with_warnings') "
            "ORDER BY finished_at DESC, id DESC LIMIT 1",
            (match_id, job_type),
        ).fetchone()
        if row is None:
            raise SystemExit(f"Match {match_id} has no completed {job_type} job")
        return row

    detection = latest("player_detection")
    tracking = latest("player_tracking")
    coordinates = latest("coordinate_mapping")
    video = db.execute(
        "SELECT * FROM match_videos WHERE match_id = ? AND is_active = 1", (match_id,)
    ).fetchone()
    calibration = db.execute(
        "SELECT * FROM pitch_calibrations WHERE match_id = ?", (match_id,)
    ).fetchone()
    detection_summary = json.loads(detection["detection_summary"])
    tracking_summary = json.loads(tracking["tracking_summary"])
    coordinate_summary = json.loads(coordinates["coordinate_summary"])
    if (
        tracking_summary["detection_job_id"] != detection["id"]
        or coordinate_summary["tracking_job_id"] != tracking["id"]
        or detection["video_id"] != video["id"]
        or coordinate_summary["calibration_id"] != calibration["id"]
    ):
        raise SystemExit("The saved stages do not form one production run")
    storage = settings.storage_dir
    return SimpleNamespace(
        match_id=match_id,
        detection_job=detection["id"],
        tracking_job=tracking["id"],
        coordinate_job=coordinates["id"],
        coordinate_attempt=coordinates["attempt"],
        detection_summary=detection_summary,
        tracking_summary=tracking_summary,
        coordinate_summary=coordinate_summary,
        detections_path=storage / detection["artifact_relative_path"],
        tracks_path=storage / tracking["artifact_relative_path"],
        coordinates_path=storage / coordinates["artifact_relative_path"],
        video_path=storage / video["relative_storage_path"],
        video_relative=f"storage/{video['relative_storage_path']}",
        video_sha256=video["sha256"],
        video_name=video["original_filename"],
        width=video["width"],
        height=video["height"],
        duration=float(video["duration_seconds"]),
        decoded_frames=detection_summary["decoded_frames"],
        stride=detection_summary["frame_stride"],
        reported_confidence=detection_summary["confidence_threshold"],
        calibration_id=calibration["id"],
        image_points=json.loads(calibration["image_points"]),
        pitch_points=json.loads(calibration["pitch_points"]),
        homography=np.array(json.loads(calibration["homography_matrix"])),
        fit_residual=float(calibration["reprojection_error"]),
    )


def configuration(settings: Settings, run: SimpleNamespace) -> dict:
    defaults = Settings(_env_file=None)
    live = {name: getattr(settings, name) for name in KPI_FIELDS}
    live["detection_candidate_confidence"] = settings.detection_candidate_confidence
    detection, tracking = run.detection_summary, run.tracking_summary
    evaluated = {
        "yolo_model": detection["model"],
        "yolo_confidence": detection["confidence_threshold"],
        "detection_candidate_confidence": detection["candidate_confidence_threshold"],
        "yolo_image_size": detection["inference_image_size"],
        "detection_frame_stride": detection["frame_stride"],
        "detection_roi_enabled": detection["roi_filter_applied"],
        "device": detection["device"],
        "track_high_thresh": tracking["track_high_thresh"],
        "track_low_thresh": tracking["track_low_thresh"],
        "track_match_thresh": tracking["track_match_thresh"],
        "track_buffer": tracking["track_buffer"],
    }
    weights = settings.storage_dir / "models" / Path(settings.yolo_model).name
    versions = {"python": platform.python_version()}
    for module in ("ultralytics", "torch", "cv2", "numpy", "scipy", "motmetrics"):
        versions[module] = getattr(importlib.import_module(module), "__version__", None)
    import torch

    from app.cv.detector import select_device

    # "auto" is what the live settings request; compare what it resolves to here.
    live["device_resolved"] = select_device(settings.device, torch.cuda.is_available())
    comparable = live | {"device": live["device_resolved"]}
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "code_revision": git("rev-parse", "HEAD"),
        "uncommitted_changes": bool(git("status", "--porcelain")),
        "authority": "Values are read from the code (app.core.config.Settings with "
        "the live .env, and the CV modules), not from documentation.",
        "live_effective_settings": live,
        "env_overrides_of_code_defaults": {
            name: {"live": value, "code_default": getattr(defaults, name)}
            for name, value in live.items()
            if hasattr(defaults, name) and value != getattr(defaults, name)
        },
        "fixed_in_code": FIXED_IN_CODE,
        "evaluated_production_run": {
            "match_id": run.match_id,
            "video": {
                "file": run.video_name,
                "sha256": run.video_sha256,
                "size": [run.width, run.height],
                "fps": FPS,
                "frames": run.decoded_frames,
                "duration_seconds": run.duration,
            },
            "detection_job": {"id": run.detection_job, "summary": detection},
            "tracking_job": {"id": run.tracking_job, "summary": tracking},
            "coordinate_job": {
                "id": run.coordinate_job,
                "summary": {
                    k: v
                    for k, v in run.coordinate_summary.items()
                    if k != "artifact_version"
                },
            },
            "calibration": {
                "id": run.calibration_id,
                "image_points": run.image_points,
                "pitch_points": run.pitch_points,
                "homography_matrix": run.homography.tolist(),
                "fit_residual_metres": run.fit_residual,
            },
            "artifacts_sha256": {
                "detections": sha256(run.detections_path),
                "tracks": sha256(run.tracks_path),
                "coordinates": sha256(run.coordinates_path),
            },
            "recomputed_with_current_code": [
                "trajectory cleaning (live settings)",
                "track analytics (live settings)",
            ],
            "settings": evaluated,
        },
        "evaluated_run_differs_from_live_defaults": {
            name: {"evaluated_run": value, "live_application": comparable[name]}
            for name, value in evaluated.items()
            if name in comparable and comparable[name] != value
        },
        "software": versions,
        "model_weights": {
            "path": str(weights.relative_to(ROOT)),
            "sha256": sha256(weights) if weights.is_file() else None,
        },
    }


def canvas_mapping(run: SimpleNamespace) -> SimpleNamespace:
    """Rebuild the excerpt's rectified canvas and check it against the run."""
    keypoints = json.loads((CALIBRATION_DIR / "128058_keypoints.json").read_text())
    pitch = [tuple(map(float, ast.literal_eval(key))) for key in keypoints]
    raw = np.array(list(keypoints.values()), dtype=np.float64)
    with np.load(CALIBRATION_DIR / "128058_camera_intrinsics.npz") as data:
        camera, distortion, published = data["K"], data["D"], data["Knew"]
    canvas, size = canvas_intrinsics(raw, camera, distortion, published)
    rectified = rectify_points(raw, camera, distortion, canvas)
    corners = [rectified[pitch.index(corner)] for corner in CORNERS]
    saved = [(p["x"], p["y"]) for p in run.image_points]
    difference = max(
        abs(a - b)
        for c, s in zip(corners, saved, strict=True)
        for a, b in zip(c, s, strict=True)
    )
    if size != (run.width, run.height) or difference > 1e-6:
        raise SystemExit("The rebuilt canvas does not reproduce the production run")
    return SimpleNamespace(
        camera=camera,
        distortion=distortion,
        canvas=canvas,
        keypoint_pitch=pitch,
        keypoint_canvas=rectified,
        corner_pixel_difference=difference,
    )


def load_reference(run: SimpleNamespace, mapping: SimpleNamespace) -> SimpleNamespace:
    gsr_rows = rows(GT_DIR / GSR_FILE)
    extents, feet = rectify_boxes(
        np.array([box(r) for r in gsr_rows]),
        mapping.camera,
        mapping.distortion,
        mapping.canvas,
    )
    by_frame: dict[int, list] = defaultdict(list)
    position: dict[tuple[int, int], tuple[float, float]] = {}
    players: dict[int, dict] = {}
    for row, extent, point in zip(gsr_rows, extents, feet, strict=True):
        frame, player = int(row["frame"]), int(row["player_id"])
        pitch = centre_to_corner(
            (float(row["pitch_x"]), float(row["pitch_y"])), LENGTH, WIDTH
        )
        by_frame[frame].append(
            SimpleNamespace(
                player=player,
                box=tuple(map(float, extent)),
                foot=(float(point[0]), float(point[1])),
                pitch=pitch,
            )
        )
        position[(frame, player)] = pitch
        players.setdefault(
            player, {"team": row["team"], "role": row["role"], "jersey": row["jersey"]}
        )
    speed: dict[int, dict[int, float]] = defaultdict(dict)
    provider: dict[tuple[int, int], tuple[float, float]] = {}
    for row in rows(GT_DIR / PROVIDER_FILE):
        number, player = int(row["provider_frame"]), int(row["player_id"])
        provider[(number, player)] = fraction_to_corner(
            (float(row["loc_x"]), float(row["loc_y"])), LENGTH, WIDTH
        )
        if row["speed"] != "":
            speed[player][number - PROVIDER_OFFSET] = float(row["speed"])
    sample = {key: value for key, value in position.items() if key[0] % 10 == 1}
    provider_alignment = alignment_scores(
        sample, provider, range(PROVIDER_OFFSET - 3, PROVIDER_OFFSET + 4)
    )
    if provider_alignment[PROVIDER_OFFSET]["equal_share"] != 1.0:
        raise SystemExit("Provider frames no longer align with the GSR frames")
    mot_rows = []
    for line in (GT_DIR / MOT_FILE).read_text(encoding="utf-8").splitlines():
        number, identity, x, y, w, h = line.split(",")[:6]
        frame = MOT_START + int(number)
        if frame < run.decoded_frames:
            values = tuple(map(float, (x, y, w, h)))
            mot_rows.append((frame, int(identity), values))
    mot_extents, mot_feet = rectify_boxes(
        np.array([(x, y, x + w, y + h) for _, _, (x, y, w, h) in mot_rows]),
        mapping.camera,
        mapping.distortion,
        mapping.canvas,
    )
    mot: dict[int, list] = defaultdict(list)
    for (frame, identity, _), extent, point in zip(
        mot_rows, mot_extents, mot_feet, strict=True
    ):
        mot[frame].append(
            (identity, tuple(map(float, extent)), (float(point[0]), float(point[1])))
        )
    return SimpleNamespace(
        gsr=by_frame,
        position=position,
        players=players,
        speed=speed,
        provider_alignment=provider_alignment,
        mot=mot,
    )


def load_predictions(run: SimpleNamespace) -> SimpleNamespace:
    detections: dict[int, list] = defaultdict(list)
    for row in rows(run.detections_path):
        detections[int(row["frame_number"])].append(
            (box(row), float(row["confidence"]))
        )
    tracks: dict[int, list] = defaultdict(list)
    for row in rows(run.tracks_path):
        tracks[int(row["frame_number"])].append(
            SimpleNamespace(
                track=int(row["track_id"]),
                box=box(row),
                confidence=float(row["confidence"]),
                timestamp=float(row["timestamp_seconds"]),
            )
        )
    coordinates = {
        (int(row["frame_number"]), int(row["track_id"])): (
            float(row["pitch_x"]),
            float(row["pitch_y"]),
        )
        for row in rows(run.coordinates_path)
    }
    return SimpleNamespace(
        detections=detections, tracks=tracks, coordinates=coordinates
    )


def recompute_movement(run: SimpleNamespace, settings: Settings) -> SimpleNamespace:
    """Current cleaning and analytics code on the saved coordinates, in memory."""
    summary = CoordinateSummary.model_validate(run.coordinate_summary)
    output: dict[str, list] = defaultdict(list)
    clean: dict[tuple[int, int], tuple[float, float]] = {}
    with TemporaryDirectory(prefix="production-kpi-") as name:
        work = Path(name)
        target = work / "trajectories.csv"
        with target.open("w", newline="", encoding="utf-8") as stream:
            sink = SimpleNamespace(writer=csv.writer(stream))
            sink.writer.writerow(TRAJECTORY_COLUMNS)
            cleaning = clean_coordinates(
                run.coordinates_path,
                summary,
                run.decoded_frames,
                run.stride,
                run.duration,
                settings,
                work,
                # The production serializer, with a local CSV instead of storage.
                write_observation=lambda point: TrajectoryArtifact.write_observation(
                    sink, point
                ),
                progress=lambda *_: None,
            )
        trajectory = TrajectorySummary(
            **asdict(cleaning),
            coordinate_job_id=run.coordinate_job,
            coordinate_attempt=run.coordinate_attempt,
            pitch_length_metres=summary.pitch_length_metres,
            pitch_width_metres=summary.pitch_width_metres,
            max_plausible_speed_mps=settings.trajectory_max_plausible_speed_mps,
            max_gap_seconds=settings.trajectory_max_gap_seconds,
            smoothing_window=settings.trajectory_smoothing_window,
            smoothing_max_shift_metres=settings.trajectory_smoothing_max_shift_metres,
            boundary_tolerance_metres=settings.pitch_boundary_tolerance_metres,
        )

        def observed(source):
            for row in source:
                if row.clean is not None:
                    clean[(row.frame, row.track_id)] = row.clean
                yield row

        with closing(
            read_trajectories(
                target, trajectory, run.decoded_frames, run.stride, run.duration
            )
        ) as source:
            analytics = calculate_players(
                observed(source),
                trajectory,
                settings,
                write=lambda name, row: output[name].append(row),
                progress=lambda *_: None,
            )
    return SimpleNamespace(
        cleaning=trajectory,
        analytics=analytics,
        clean=clean,
        intervals=output["intervals"],
        sprints=output["sprints"],
        players=output["players"],
    )


def clip_data(
    run: SimpleNamespace, frames: list[int], reference, detections, tracks
) -> ClipData:
    mot_ref = FileRef(
        path=f"data/external/soccertrack_v2/128058/{MOT_FILE}",
        sha256=sha256(GT_DIR / MOT_FILE),
    )
    clip = Clip(
        clip_id="soccertrack-128058-1st-mot-overlap",
        video=FileRef(path=run.video_relative, sha256=run.video_sha256),
        frames=mot_ref,
        annotations=mot_ref,
        fps=FPS,
        frame_count=run.decoded_frames,
        width=run.width,
        height=run.height,
        duration_seconds=run.duration,
        football_format="11v11",
        conditions="SoccerTrack v2 fixed panoramic camera, daylight university "
        "match; distortion-corrected 4096x734 canvas",
        pitch_length_metres=LENGTH,
        pitch_width_metres=WIDTH,
    )
    return ClipData(
        clip=clip,
        frames=[Frame(f, f / FPS, True) for f in frames],
        annotations=[
            Observation(f, f / FPS, extent, track_id=str(identity))
            for f in frames
            for identity, extent, _ in reference[f]
        ],
        detections=[
            Observation(f, f / FPS, item, confidence=confidence)
            for f in frames
            for item, confidence in detections[f]
        ],
        tracks=None
        if tracks is None
        else [
            Observation(f, f / FPS, item.box, track_id=str(item.track))
            for f in frames
            for item in tracks[f]
        ],
    )


def offset_check(processed, reference, detections, confidence) -> dict:
    """Reference recall of production detections when GSR frames are shifted."""
    sampled = processed[::5]
    predicted = {
        f: [foot(item) for item, c in detections[f] if c >= confidence] for f in sampled
    }
    return {
        f"{shift:+d}": point_detection_counts(
            sampled,
            {f: [g.foot for g in reference.gsr[f + 1 + shift]] for f in sampled},
            predicted,
            FOOT_THRESHOLD_PX,
        )["recall"]
        for shift in range(-2, 3)
    }


def associate(processed, reference, tracks) -> list[tuple[int, int, int, float]]:
    """(frame, reference player, track, foot distance) one-to-one assignments."""
    pairs = []
    for f in processed:
        gt, pred = reference.gsr[f + 1], tracks[f]
        for a, b, distance in match_points(
            [g.foot for g in gt], [foot(item.box) for item in pred], FOOT_THRESHOLD_PX
        ):
            pairs.append((f, gt[a].player, pred[b].track, distance))
    return pairs


def reference_events(players, processed, distance, settings) -> tuple[list, dict]:
    """Sprint events of every reference player over the evaluated frames, using
    the production window rule at the production sampling; plus their peaks."""
    events, peaks = [], {}
    for player in players:
        frames = [f for f in processed if distance(player, f, f + 1) is not None]
        runs, current = [], []
        for f in frames:
            if current and f - current[-1] != processed[1] - processed[0]:
                runs.append(current)
                current = []
            current.append(f)
        if current:
            runs.append(current)
        for run_frames in runs:
            times = [f / FPS for f in run_frames]
            windows = []
            for a, b in window_pairs(times, settings.player_speed_window_seconds):
                value = distance(player, run_frames[a], run_frames[b])
                if value is None:
                    break
                windows.append(
                    MovementWindow(
                        player, run_frames[a], run_frames[b], times[a], times[b], value
                    )
                )
            if windows:
                kpis = run_kpis(windows, settings)
                events.extend((player, start, end) for start, end in kpis.sprints)
                if kpis.peak_speed is not None:
                    peaks[player] = max(peaks.get(player, 0.0), kpis.peak_speed)
    return events, peaks


def recall_by_area(processed, reference, reported_feet, pairs) -> dict:
    """Share of reference player instances found by a reported detection, and
    represented by any track, per pitch area (foot protocol)."""
    tracked = {(f, player) for f, player, _, _ in pairs}
    totals, detected, represented = Counter(), Counter(), Counter()
    for f in processed:
        gt = reference.gsr[f + 1]
        found = {
            a
            for a, _, _ in match_points(
                [g.foot for g in gt], reported_feet[f], FOOT_THRESHOLD_PX
            )
        }
        for index, g in enumerate(gt):
            for area in pitch_areas(g.pitch, LENGTH, WIDTH):
                totals[area] += 1
                detected[area] += index in found
                represented[area] += (f, g.player) in tracked
    return {
        area: {
            "reference_instances": totals[area],
            "detection_recall": detected[area] / totals[area],
            "any_track_share": represented[area] / totals[area],
        }
        for area in sorted(totals)
    }


def gsr_mot_offsets(reference, overlap) -> dict:
    """Median distance between game-state feet and curated MOT feet when the
    game-state frames are shifted. The MOT clip is pixel-identical to the
    video, so the minimum locates the game-state timing against the video."""
    result = {}
    for shift in range(-3, 4):
        distances = []
        for f in overlap[::2]:
            reference_feet = [g.foot for g in reference.gsr[f + 1 + shift]]
            curated_feet = [point for *_, point in reference.mot[f]]
            distances += [
                d for *_, d in match_points(reference_feet, curated_feet, 50.0)
            ]
        result[f"{shift:+d}"] = float(np.median(distances)) if distances else None
    return result


def sprint_tracking(events, pairs, runs, processed) -> list[dict]:
    """For each reference sprint: how much of it any track represents, and the
    longest confidently matched production section overlapping it."""
    matched = defaultdict(set)
    for frame, player, _, _ in pairs:
        matched[player].add(frame)
    result = []
    for player, start, end in events:
        frames = [f for f in processed if start <= f <= end]
        sections = [
            (min(r.windows[-1].end_frame, end) - max(r.windows[0].start_frame, start))
            / FPS
            for r in runs
            if r.reference_id == player
            and r.windows[0].start_frame < end
            and r.windows[-1].end_frame > start
        ]
        result.append(
            {
                "reference_player_id": player,
                "first_frame": start,
                "last_frame": end,
                "duration_s": (end - start) / FPS,
                "any_track_share_percent": 100
                * sum(f in matched[player] for f in frames)
                / len(frames),
                "longest_matched_section_s": max(sections, default=0.0),
            }
        )
    return result


def calibration_check(run, mapping, reference, processed) -> dict:
    fit = [i for i, p in enumerate(mapping.keypoint_pitch) if p in CORNERS]
    held = [i for i in range(len(mapping.keypoint_pitch)) if i not in fit]
    projected = transform_points(mapping.keypoint_canvas[held], run.homography)
    landmark_errors = [
        math.dist(point, mapping.keypoint_pitch[i])
        for point, i in zip(projected, held, strict=True)
    ]
    feet = [g.foot for f in processed for g in reference.gsr[f + 1]]
    truth = [g.pitch for f in processed for g in reference.gsr[f + 1]]
    mapped = transform_points(feet, run.homography)
    areas = defaultdict(list)
    for point, actual in zip(mapped, truth, strict=True):
        for area in pitch_areas(actual, LENGTH, WIDTH):
            areas[area].append((point, actual))
    return {
        "fit": {
            "fit_points": len(fit),
            "fit_residual_metres": run.fit_residual,
            "basis": "four-point homography: exact by construction, not accuracy",
            "leave_one_out": "unavailable (needs five or more fit landmarks)",
        },
        "held_out_published_landmarks": summarize(landmark_errors)
        | {
            "count": len(held),
            "note": "SoccerTrack's 65 annotated keypoints minus the four fit "
            "corners. Not used by the app homography, but the publisher used all "
            "65 to fit the fisheye model that rectified the canvas, so they are "
            "only partly independent.",
        },
        "reference_player_positions": position_errors(
            list(zip(mapped, truth, strict=True))
        )
        | {
            "by_area": {area: position_errors(v) for area, v in sorted(areas.items())},
            "note": "Reference foot points (game-state boxes, rectified) mapped by "
            "the production homography against reference pitch positions: "
            "calibration plus reference box/position inconsistency, independent "
            "of the detector and tracker.",
        },
    }


def live_default_detection(run, reference, settings, overlap, processed) -> dict:
    """The live application's own detection settings on the same frames."""
    from app.cv.detector import YoloPlayerDetector
    from app.cv.pipeline import detect_video
    from app.cv.roi import build_pitch_roi

    found: dict[int, list] = defaultdict(list)
    detector = YoloPlayerDetector(settings)
    roi = build_pitch_roi(
        run.image_points, run.pitch_points, LENGTH, WIDTH, run.width, run.height
    )
    started = time.monotonic()
    result = detect_video(
        run.video_path,
        detector,
        stride=run.stride,
        image_width=run.width,
        image_height=run.height,
        roi=roi if settings.detection_roi_enabled else None,
        confidence_threshold=settings.yolo_confidence,
        write_frame=lambda frame, items: found[frame.number].extend(
            (item.bbox, item.confidence) for item in items
        ),
        progress=lambda *_: None,
    )
    seconds = time.monotonic() - started
    iou = evaluate_detection(
        [clip_data(run, overlap, reference.mot, found, None)],
        IOU_THRESHOLD,
        settings.yolo_confidence,
    )
    feet = point_detection_counts(
        processed,
        {f: [g.foot for g in reference.gsr[f + 1]] for f in processed},
        {
            f: [foot(item) for item, c in found[f] if c >= settings.yolo_confidence]
            for f in processed
        },
        FOOT_THRESHOLD_PX,
    )
    return {
        "settings": {
            "yolo_model": settings.yolo_model,
            "yolo_image_size": settings.yolo_image_size,
            "yolo_confidence": settings.yolo_confidence,
            "detection_candidate_confidence": settings.detection_candidate_confidence,
            "device": detector.device,
            "frames": f"every {run.stride}th frame, as in the evaluated run",
        },
        "processed_frames": result.processed_frames,
        "seconds": round(seconds, 1),
        "iou_curated_overlap": iou,
        "foot_full_window": feet,
    }


def verify_mot_start() -> dict:
    import cv2

    def small(frame):
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        return cv2.resize(gray, (512, 135), interpolation=cv2.INTER_AREA).astype(
            np.float32
        )

    clip = cv2.VideoCapture(str(GT_DIR / MOT_CLIP))
    raw = cv2.VideoCapture(str(RAW_VIDEO))
    result = {}
    for offset in (0, 1000):
        clip.set(cv2.CAP_PROP_POS_FRAMES, offset)
        raw.set(cv2.CAP_PROP_POS_FRAMES, MOT_START + offset)
        ok_a, a = clip.read()
        ok_b, b = raw.read()
        if not (ok_a and ok_b):
            raise SystemExit("Could not decode the MOT clip or raw video")
        result[f"clip_{offset}_vs_raw_{MOT_START + offset}_mse"] = float(
            np.mean((small(a) - small(b)) ** 2)
        )
    return result


def write_csv(path: Path, header: list[str], values: list[list]) -> None:
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(header)
        writer.writerows(values)


def rounded(value):
    if isinstance(value, float):
        return float(f"{value:.6g}") if math.isfinite(value) else None
    if isinstance(value, dict):
        return {k: rounded(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [rounded(v) for v in value]
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--match-id", type=int, default=5)
    parser.add_argument(
        "--live-default-detection",
        action="store_true",
        help="Also run the live application's detector settings (YOLO on CPU)",
    )
    parser.add_argument("--verify-mot-start", action="store_true")
    args = parser.parse_args()
    started = time.monotonic()
    settings = Settings()
    run = load_run(settings, args.match_id)
    mapping = canvas_mapping(run)
    reference = load_reference(run, mapping)
    predictions = load_predictions(run)
    movement = recompute_movement(run, settings)
    processed = list(range(0, run.decoded_frames, run.stride))
    overlap = [f for f in processed if f >= MOT_START]
    detections, tracks = predictions.detections, predictions.tracks
    confidence = run.reported_confidence

    # Detection and tracking at IoU 0.5 on curated boxes (Phase 15 metric code).
    overlap_data = clip_data(run, overlap, reference.mot, detections, tracks)
    detection_iou = evaluate_detection([overlap_data], IOU_THRESHOLD, confidence)
    tracking_iou, _ = evaluate_tracking([overlap_data], IOU_THRESHOLD)
    unmatched_per_frame = (detection_iou["fp"] or 0) / max(1, len(overlap))

    # Foot-point protocol: full window, and the overlap as a consistency check.
    gt_feet = {f: [g.foot for g in reference.gsr[f + 1]] for f in processed}
    reported_feet = {
        f: [foot(item) for item, c in detections[f] if c >= confidence]
        for f in processed
    }
    gt_identities = {
        f: [(g.player, g.foot) for g in reference.gsr[f + 1]] for f in processed
    }
    track_feet = {f: [(t.track, foot(t.box)) for t in tracks[f]] for f in processed}
    foot_protocol = {
        "threshold_px": FOOT_THRESHOLD_PX,
        "detection_full_window": point_detection_counts(
            processed, gt_feet, reported_feet, FOOT_THRESHOLD_PX
        ),
        "detection_overlap": point_detection_counts(
            overlap, gt_feet, reported_feet, FOOT_THRESHOLD_PX
        ),
        "tracking_full_window": point_tracking_metrics(
            processed, gt_identities, track_feet, FOOT_THRESHOLD_PX
        ),
        "tracking_overlap": point_tracking_metrics(
            overlap, gt_identities, track_feet, FOOT_THRESHOLD_PX
        ),
        "by_area_full_window": None,  # filled once tracks are associated below
        "sensitivity_recall": {
            f"{threshold:g}px": point_detection_counts(
                processed, gt_feet, reported_feet, threshold
            )["recall"]
            for threshold in (10.0, 15.0, 30.0)
        },
    }

    # Track statistics and fragmentation.
    lifespans = track_lifespans(
        (item.track, item.timestamp) for f in processed for item in tracks[f]
    )
    rows_per_track = Counter(item.track for f in processed for item in tracks[f])
    reported_total = assigned = 0
    for f in processed:
        reported = [item for item, c in detections[f] if c >= confidence]
        reported_total += len(reported)
        assigned += len(match_boxes(reported, [t.box for t in tracks[f]]))
    track_rows = sum(len(tracks[f]) for f in processed)
    candidate_rows = sum(
        t.confidence < confidence for f in processed for t in tracks[f]
    )
    overlap_tracks = {t.track for f in overlap for t in tracks[f]}

    # Identity association (full window) and coverage.
    pairs = associate(processed, reference, tracks)
    identity = {(f, track): player for f, player, track, _ in pairs}
    visible = Counter(g.player for f in processed for g in reference.gsr[f + 1])
    coverage = identity_coverage(visible, [(f, p, t) for f, p, t, _ in pairs])
    foot_protocol["by_area_full_window"] = recall_by_area(
        processed, reference, reported_feet, pairs
    )

    # Position accuracy of matched track observations.
    raw_pairs, clean_pairs, areas = [], [], defaultdict(list)
    for f, player, track, _ in pairs:
        truth = reference.position[(f + 1, player)]
        predicted = predictions.coordinates.get((f, track))
        if predicted is not None:
            raw_pairs.append((predicted, truth))
            for area in pitch_areas(truth, LENGTH, WIDTH):
                areas[area].append((predicted, truth))
        cleaned = movement.clean.get((f, track))
        if cleaned is not None:
            clean_pairs.append((cleaned, truth))
    grid = rounding_grid(LENGTH, WIDTH)

    # Speed and distance over confidently matched observed segments.
    windows = [
        MovementWindow(
            i.track_id,
            i.start_frame,
            i.end_frame,
            i.start_timestamp,
            i.end_timestamp,
            i.distance_metres,
        )
        for i in movement.intervals
    ]
    runs = matched_runs(windows, identity)

    def provider_distance(player: int, start: int, end: int) -> float | None:
        return integrate_speed(reference.speed.get(player, {}), start + 1, end + 1, FPS)

    def position_distance(player: int, start: int, end: int) -> float | None:
        a = reference.position.get((start + 1, player))
        b = reference.position.get((end + 1, player))
        return math.dist(a, b) if a and b else None

    references = {
        "provider_speed": provider_distance,
        "rounded_positions": position_distance,
    }
    reference_seconds = sum(visible.values()) * run.stride / FPS
    comparisons = {
        name: compare_runs(runs, distance, settings)
        for name, distance in references.items()
    }
    production_window_seconds = sum(w.dt for w in windows)

    # Sprints: every reference player's full trajectory vs the predicted events.
    predicted_events = [
        (
            event_identity(s.track_id, s.start_frame, s.end_frame, identity, processed),
            s.start_frame,
            s.end_frame,
        )
        for s in movement.sprints
    ]
    sprint_results, reference_peaks = {}, {}
    for name, distance in references.items():
        events, peaks = reference_events(visible, processed, distance, settings)
        reference_peaks[name] = peaks
        within = match_events(
            [
                (c.reference_id, *e)
                for c in comparisons[name]
                for e in c.predicted.sprints
            ],
            [
                (c.reference_id, *e)
                for c in comparisons[name]
                for e in c.reference.sprints
            ],
        )
        sprint_results[name] = {
            "full_window": match_events(predicted_events, events),
            "within_matched_segments": within,
            "reference_players_with_a_sprint": len({p for p, *_ in events}),
            "reference_events_by_threshold_mps": {
                f"{threshold:g}": len(
                    reference_events(
                        visible,
                        processed,
                        distance,
                        settings.model_copy(
                            update={"player_sprint_speed_threshold_mps": threshold}
                        ),
                    )[0]
                )
                for threshold in (6.0, 6.5, 7.5)
            },
        }
    track_peaks = [
        p.peak_speed_mps for p in movement.players if p.peak_speed_mps is not None
    ]

    summary = {
        "generated_at": datetime.now(UTC).isoformat(),
        "code_revision": git("rev-parse", "HEAD"),
        "dataset": {
            "name": "SoccerTrack v2 (CC BY 4.0), release v1.2",
            "match": "128058 (M8), University of Tsukuba B1 vs B2, first half",
            "evaluated_frames": f"video frames 0-{run.decoded_frames - 1} (0-based), "
            f"every {run.stride}th frame: {len(processed)} frames, "
            f"{run.decoded_frames / FPS:.0f} s",
            "reference_identities": len(visible),
            "reference_player_instances": sum(visible.values()),
            "curated_overlap": f"frames {MOT_START}-{run.decoded_frames - 1}: "
            f"{len(overlap)} evaluated frames, "
            f"{sum(len(reference.mot[f]) for f in overlap)} curated boxes",
            "position_rounding_metres": grid,
            "manifest": json.loads(
                (GT_DIR / "manifest_128058_1st.json").read_text(encoding="utf-8")
            ),
        },
        "alignment": {
            "canvas_corner_pixel_difference": mapping.corner_pixel_difference,
            "provider_offset": PROVIDER_OFFSET,
            "provider_offset_scores": reference.provider_alignment,
            "video_offset_recall": offset_check(
                processed, reference, detections, confidence
            ),
            "mot_start_frame": MOT_START,
            "mot_start_check": verify_mot_start() if args.verify_mot_start else None,
            "gsr_to_curated_foot_median_px_by_shift": gsr_mot_offsets(
                reference, overlap
            ),
        },
        "detection": {
            "iou_curated_overlap": detection_iou,
            "unmatched_reported_detections_per_frame": unmatched_per_frame,
            "note": "Referees and assistant referees are not annotated, so their "
            "detections count as false positives: precision is a lower bound.",
        },
        "tracking": {
            "iou_curated_overlap": tracking_iou,
            "predicted_track_ids_on_overlap": len(overlap_tracks),
            "foot_protocol": foot_protocol,
        },
        "fragmentation": {
            "predicted_track_ids": len(lifespans),
            "reference_identities": len(visible),
            "track_lifespan_seconds": lifespan_summary(lifespans),
            "observations_per_track": summarize(rows_per_track.values()),
            "reported_detections_in_a_track_percent": 100 * assigned / reported_total,
            "track_rows_from_low_confidence_candidates_percent": 100
            * candidate_rows
            / track_rows,
        },
        "identity_coverage": coverage_summary(coverage),
        "position_accuracy": {
            "matched_raw": position_errors(raw_pairs),
            "matched_cleaned": position_errors(clean_pairs),
            "matched_raw_by_area": {
                area: position_errors(v) for area, v in sorted(areas.items())
            },
            "reference_rounding_rms_metres": [g / math.sqrt(12) for g in grid],
            "reference_player_instances": sum(visible.values()),
            "matched_instances_percent": 100 * len(raw_pairs) / sum(visible.values()),
        },
        "movement": {
            name: movement_errors(c, reference_seconds)
            for name, c in comparisons.items()
        }
        | {
            "matched_share_of_production_window_time_percent": 100
            * sum(r.duration for r in runs)
            / production_window_seconds,
            "reference_seconds": reference_seconds,
        },
        "sprints": sprint_results
        | {
            "predicted_events": len(predicted_events),
            "predicted_events_with_an_identity": sum(
                e[0] is not None for e in predicted_events
            ),
            "reference_player_peak_mps": {
                name: summarize(p.values()) for name, p in reference_peaks.items()
            },
            "predicted_track_peak_mps": summarize(track_peaks),
            "reference_sprint_tracking": sprint_tracking(
                reference_events(visible, processed, provider_distance, settings)[0],
                pairs,
                runs,
                processed,
            ),
        },
        "calibration": calibration_check(run, mapping, reference, processed),
        "recomputed_cleaning": {
            k: v
            for k, v in movement.cleaning.model_dump().items()
            if k.endswith("_rows") or k in ("segments", "unique_tracks")
        },
        "recomputed_analytics": asdict(movement.analytics),
    }
    if args.live_default_detection:
        summary["live_default_detection"] = live_default_detection(
            run, reference, settings, overlap, processed
        )
    summary["runtime_seconds"] = round(time.monotonic() - started, 1)

    SUMMARY_DIR.mkdir(parents=True, exist_ok=True)
    DETAIL_DIR.mkdir(parents=True, exist_ok=True)
    (SUMMARY_DIR / "production_config.json").write_text(
        json.dumps(rounded(configuration(settings, run)), indent=2, allow_nan=False)
        + "\n",
        encoding="utf-8",
    )
    (SUMMARY_DIR / "summary.json").write_text(
        json.dumps(rounded(summary), indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    write_csv(
        SUMMARY_DIR / "identity_coverage.csv",
        [
            "reference_player_id",
            "team_side",
            "role",
            "jersey",
            "visible_frames",
            "matched_frames",
            "fragments",
            "best_track",
            "best_track_frames",
            "best_track_share_percent",
            "any_track_share_percent",
        ],
        [
            [
                item.reference_id,
                *reference.players[item.reference_id].values(),
                item.visible_frames,
                item.matched_frames,
                item.fragments,
                item.best_track,
                item.best_track_frames,
                round(100 * item.best_track_share, 2),
                round(100 * item.matched_share, 2),
            ]
            for item in coverage
        ],
    )
    by_positions = {
        (c.track_id, c.first_frame): c for c in comparisons["rounded_positions"]
    }
    segment_rows = []
    for c in comparisons["provider_speed"]:
        other = by_positions.get((c.track_id, c.first_frame))
        segment_rows.append(
            [
                c.track_id,
                c.reference_id,
                c.first_frame,
                c.last_frame,
                round(c.predicted.duration, 3),
                round(c.predicted.distance, 3),
                round(c.reference.distance, 3),
                rounded(other.reference.distance) if other else None,
                rounded(c.predicted.average_speed),
                rounded(c.reference.average_speed),
                rounded(c.predicted.peak_speed),
                rounded(c.reference.peak_speed),
                len(c.predicted.sprints),
                len(c.reference.sprints),
            ]
        )
    write_csv(
        SUMMARY_DIR / "movement_segments.csv",
        [
            "track_id",
            "reference_player_id",
            "first_frame",
            "last_frame",
            "duration_s",
            "predicted_distance_m",
            "reference_distance_provider_speed_m",
            "reference_distance_rounded_positions_m",
            "predicted_average_mps",
            "reference_average_provider_mps",
            "predicted_peak_mps",
            "reference_peak_provider_mps",
            "predicted_sprints",
            "reference_sprints_provider",
        ],
        segment_rows,
    )
    write_csv(
        DETAIL_DIR / "assignments.csv",
        ["frame", "reference_player_id", "track_id", "foot_distance_px"],
        [[f, p, t, round(d, 3)] for f, p, t, d in pairs],
    )
    print(json.dumps(rounded(summary)["detection"]["iou_curated_overlap"], indent=1))
    print("runtime", summary["runtime_seconds"], "s; outputs in", SUMMARY_DIR)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
