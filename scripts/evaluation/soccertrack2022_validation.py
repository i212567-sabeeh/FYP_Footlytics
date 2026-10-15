"""SoccerTrack (2022) validation of FOOTLYTICS on one five-minute window.

Recording 20200220_1, capture time 300-600 s, Kaggle ``atomscott/soccertrack``
(version 6). Three reference roles are kept apart:

- detection and tracking: wide-view boxes (the view FOOTLYTICS processes);
- position: drone (top-view) boxes mapped through the drone keypoints;
- physical movement: 10 Hz GNSS mapped through the GNSS keypoints.

The released wide-view clips are 30 fps footage cut and tagged as 25 fps, so
capture 300-600 s is wide-view clips 0360_0390 ... 0690_0720 (see
``app.evaluation.soccertrack2022.wide_time``); drone and GNSS clips 0300_0330
... 0570_0600 cover the same capture time.

Steps (run in order; each stops on a failed check):
    sync-gate      first-clip alignment gate, per-clip identity consistency and
                   the reference time model -> sync_gate.json
    prepare-video  one 2560 px, 30 fps processing video of all 9,000 frames
    run            FOOTLYTICS production stages offline (isolated storage)
    evaluate       metrics -> docs/soccertrack_2022_validation/

    python scripts/evaluation/soccertrack2022_validation.py sync-gate
"""

import argparse
import csv
import hashlib
import json
import math
import os
import platform
import resource
import subprocess
import sys
import time
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import asdict
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.analytics.player import Window, calculate_players, run_metrics  # noqa: E402
from app.analytics.trajectory_rows import read_trajectories  # noqa: E402
from app.core.config import Settings  # noqa: E402
from app.cv.coordinate_pipeline import map_tracking  # noqa: E402
from app.cv.detector import YoloPlayerDetector, is_reported  # noqa: E402
from app.cv.homography import compute_homography  # noqa: E402
from app.cv.homography import leave_one_out_errors as production_loo  # noqa: E402
from app.cv.pipeline import detect_video  # noqa: E402
from app.cv.player_position import PITCH_TOLERANCE_METRES  # noqa: E402
from app.cv.roi import build_pitch_roi  # noqa: E402
from app.cv.tracker import ByteTrackTracker  # noqa: E402
from app.cv.tracking_pipeline import track_detections  # noqa: E402
from app.cv.trajectory_pipeline import clean_coordinates  # noqa: E402
from app.evaluation.detection import evaluate_detection  # noqa: E402
from app.evaluation.production_kpi import (  # noqa: E402
    MovementWindow,
    compare_runs,
    coverage_summary,
    event_identity,
    identity_coverage,
    identity_transitions,
    longest_absence,
    match_boxes,
    matched_runs,
    summarize,
    track_lifespans,
    transition_summary,
)
from app.evaluation.schemas import (  # noqa: E402
    Clip,
    ClipData,
    FileRef,
    Frame,
    Observation,
)
from app.evaluation.soccertrack2022 import (  # noqa: E402
    CAPTURE_FPS,
    WIDE_TAGGED_FPS,
    Identity,
    Series,
    TimeModel,
    apply_homography,
    centre,
    drone_time,
    fit_homography,
    foot,
    gnss_identity,
    interpolate_series,
    leave_one_out_errors,
    local_metres,
    match_events_with_tolerance,
    movement_windows,
    pair_events,
    preprocess_gnss,
    read_boxes,
    read_gnss,
    read_keypoints,
    regularise,
    reject_implausible,
    scale_box,
    velocity_offset,
    wide_time,
)
from app.evaluation.tracking import evaluate_tracking  # noqa: E402
from app.schemas.coordinates import CoordinateSummary  # noqa: E402
from app.schemas.detection import DetectionSummary  # noqa: E402
from app.schemas.tracking import TrackingSummary  # noqa: E402
from app.schemas.trajectories import TrajectorySummary  # noqa: E402
from app.services.coordinate_artifacts import CoordinateArtifact  # noqa: E402
from app.services.detection_artifacts import DetectionArtifact  # noqa: E402
from app.services.tracking_artifacts import TrackingArtifact  # noqa: E402
from app.services.trajectory_artifacts import (  # noqa: E402
    COLUMNS as TRAJECTORY_COLUMNS,
)
from app.services.trajectory_artifacts import TrajectoryArtifact  # noqa: E402

DATA = ROOT / "data/external/soccertrack_2022"
OUTPUT = ROOT / "docs/soccertrack_2022_validation"
WORK = ROOT / "storage/evaluation/soccertrack-2022"
WINDOW = (300.0, 600.0)  # capture seconds; fixed before any result
WIDE_LABELS = list(range(360, 720, 30))  # capture 300-600 s
REFERENCE_LABELS = list(range(300, 600, 30))  # drone and GNSS clips
CLIP_FRAMES = 750
SOURCE_SIZE = (6500, 1000)
PROCESSING_SIZE = (2560, 394)  # 2560 px wide; even height for 4:2:0 video
SCALE_X = PROCESSING_SIZE[0] / SOURCE_SIZE[0]
SCALE_Y = PROCESSING_SIZE[1] / SOURCE_SIZE[1]
PITCH = (105.0, 68.0)
GNSS_STEP = 0.1
GNSS_MAX_SPEED = 12.0  # the production plausibility limit (m/s)
GNSS_SMOOTHING_SAMPLES = 5  # 0.5 s centred mean; fixed before any comparison
MAX_GAP = 0.5  # longest reference gap bridged by interpolation (s)
VIDEO = WORK / "F_20200220_1_capture_300-600s_2560.mp4"
VIDEO_RECORD = WORK / "processing_video.json"
RUN = WORK / "selected-2560-s2"
# The selected configuration (docs/PRODUCTION_KPI_EXPERIMENTS.md); every other
# setting is the live default.
SELECTED = {
    "yolo_image_size": 2560,
    "detection_frame_stride": 2,
    "track_match_thresh": 0.9,
}
# Artifact paths need positive identifiers; nothing is written to the database.
MATCH_ID, VIDEO_ID, CALIBRATION_ID = 1, 1, 1
DETECTION_JOB, TRACKING_JOB, COORDINATE_JOB = 1, 2, 3
GATE = {
    "max_abs_offset_s": 2.0,
    "max_half_clip_offset_change_s": 0.25,
    "min_same_identity_closest": 20,
    "max_median_wide_drone_m": 3.0,
    "max_median_gnss_drone_m": 5.0,
    "min_direction_cosine": 0.8,
}
SHIFTS = (-15, -10, -5, -2, -1, 0, 1, 2, 5, 10, 15)


def wide_paths(label: int) -> tuple[Path, Path]:
    name = f"F_20200220_1_{label:04d}_{label + 30:04d}"
    return (
        DATA / f"wide_view/videos/{name}.mp4",
        DATA / f"wide_view/annotations/{name}.csv",
    )


def drone_path(label: int) -> Path:
    return DATA / f"top_view/annotations/D_20220220_1_{label:04d}_{label + 30:04d}.csv"


def gnss_path(label: int) -> Path:
    return DATA / f"GNSS/G_20200220_1_{label:04d}_{label + 30:04d}.csv"


def processing_frame(label: int, frame: int) -> int:
    """0-based frame of the processing video showing wide clip frame ``frame``."""
    return round(wide_time(label, frame) * CAPTURE_FPS) - round(WINDOW[0] * CAPTURE_FPS)


def clock_text(seconds: float) -> str:
    hours, minutes = int(seconds // 3600), int(seconds % 3600 // 60)
    return f"{hours:02d}:{minutes:02d}:{seconds % 60:06.3f}"


def stats(values) -> dict:
    values = np.asarray(list(values), dtype=float)
    values = values[np.isfinite(values)]
    if not values.size:
        return {"count": 0}
    return {
        "count": int(values.size),
        "mean": float(values.mean()),
        "median": float(np.median(values)),
        "rmse": float(np.sqrt(np.mean(values**2))),
        "p90": float(np.percentile(values, 90)),
        "max": float(values.max()),
    }


def name(identity: Identity) -> str:
    return "/".join(identity)


class Geometry:
    """Official keypoints -> pitch metres (105 x 68).

    The wide view uses the production calibration fit (``compute_homography``)
    on the official keypoints scaled to the processing video; the drone and
    GNSS references use a least-squares fit over all their keypoints.
    """

    def __init__(self) -> None:
        self.pitch_w, wide = read_keypoints(DATA / "fisheye_keypoints.json")
        self.wide_image = wide * np.array([SCALE_X, SCALE_Y])
        self.h_wide = compute_homography(self.wide_image, self.pitch_w)
        self.pitch_d, self.drone = read_keypoints(DATA / "drone_keypoints.json")
        self.h_drone = fit_homography(self.drone, self.pitch_d)
        self.pitch_g, lonlat = read_keypoints(DATA / "gnss_keypoints.json")
        # gnss_keypoints values are [lon, lat]; fit in local metres.
        self.origin = (float(lonlat[:, 1].mean()), float(lonlat[:, 0].mean()))
        self.gnss_metres = local_metres(lonlat[:, 1], lonlat[:, 0], self.origin)
        self.h_gnss = fit_homography(self.gnss_metres, self.pitch_g)

    def gnss_to_pitch(self, lat_lon: np.ndarray) -> np.ndarray:
        metres = local_metres(lat_lon[:, 0], lat_lon[:, 1], self.origin)
        return apply_homography(self.h_gnss, metres)

    def report(self) -> dict:
        report = {}
        for key, source, pitch, matrix, loo in (
            (
                "wide_view_production_fit",
                self.wide_image,
                self.pitch_w,
                self.h_wide,
                production_loo(self.wide_image, self.pitch_w),
            ),
            (
                "drone_least_squares",
                self.drone,
                self.pitch_d,
                self.h_drone,
                leave_one_out_errors(self.drone, self.pitch_d),
            ),
            (
                "gnss_least_squares",
                self.gnss_metres,
                self.pitch_g,
                self.h_gnss,
                leave_one_out_errors(self.gnss_metres, self.pitch_g),
            ),
        ):
            fit = np.hypot(*(apply_homography(matrix, source) - pitch).T)
            report[key] = {
                "keypoints": len(pitch),
                "fit_residual_m": stats(fit),
                "leave_one_out_m": stats(loo),
            }
        report["wide_view_production_fit"]["inliers_within_0_5_m"] = int(
            (
                np.hypot(
                    *(apply_homography(self.h_wide, self.wide_image) - self.pitch_w).T
                )
                <= 0.5
            ).sum()
        )
        extent = {
            key: [float(points.min(axis=0)[i]) for i in (0, 1)]
            + [float(points.max(axis=0)[i]) for i in (0, 1)]
            for key, points in (
                ("wide", self.pitch_w),
                ("drone", self.pitch_d),
                ("gnss", self.pitch_g),
            )
        }
        report["pitch_keypoint_extent_xmin_ymin_xmax_ymax"] = extent
        report["pitch_dimensions_m"] = list(PITCH)
        return report


def load_wide(geometry: Geometry):
    """(processing frame -> identity -> scaled box, identity -> capture-time
    series of ground-truth feet in pitch metres)."""
    boxes: dict[int, dict[Identity, tuple]] = {}
    raw: dict[Identity, tuple[list, list]] = defaultdict(lambda: ([], []))
    for label in WIDE_LABELS:
        for frame, values in read_boxes(wide_paths(label)[1]).items():
            if not 1 <= frame <= CLIP_FRAMES:
                raise SystemExit(f"Unexpected wide-view frame {frame} in {label}")
            scaled = {i: scale_box(b, SCALE_X, SCALE_Y) for i, b in values.items()}
            number = processing_frame(label, frame)
            boxes[number] = scaled
            for identity, box in scaled.items():
                raw[identity][0].append(wide_time(label, frame))
                raw[identity][1].append(foot(box))
    series = {
        identity: (np.array(t), apply_homography(geometry.h_wide, np.array(p)))
        for identity, (t, p) in raw.items()
    }
    return boxes, series


def load_drone(geometry: Geometry) -> dict[int, dict[Identity, Series]]:
    clips = {}
    for label in REFERENCE_LABELS:
        raw: dict[Identity, tuple[list, list]] = defaultdict(lambda: ([], []))
        for frame, values in read_boxes(drone_path(label)).items():
            for identity, box in values.items():
                raw[identity][0].append(drone_time(label, frame))
                raw[identity][1].append(centre(box))
        clips[label] = {
            identity: (np.array(t), apply_homography(geometry.h_drone, np.array(p)))
            for identity, (t, p) in raw.items()
        }
    return clips


def merge(clips: dict[int, dict[Identity, Series]], labels) -> dict[Identity, Series]:
    raw: dict[Identity, tuple[list, list]] = defaultdict(lambda: ([], []))
    for label in labels:
        for identity, (times, points) in clips[label].items():
            raw[identity][0].append(times)
            raw[identity][1].append(points)
    merged = {}
    for identity, (times, points) in raw.items():
        times, points = np.concatenate(times), np.concatenate(points)
        order = np.argsort(times, kind="stable")
        merged[identity] = (times[order], points[order])
    return merged


def load_gnss(geometry: Geometry) -> dict:
    """GNSS in GNSS time (first sample of clip 0300_0330 = 300.1 s), relabelled
    to wide-view identities: raw samples, the regular 0.1 s grid (unsmoothed)
    and the fixed preprocessing chain."""
    samples = [s for label in REFERENCE_LABELS for s in read_gnss(gnss_path(label))]
    clock_origin = samples[0][0] - GNSS_STEP - WINDOW[0]
    raw: dict[Identity, tuple[list, list]] = defaultdict(lambda: ([], []))
    for clock, values in samples:
        for identity, lat_lon in values.items():
            raw[gnss_identity(identity)][0].append(clock - clock_origin)
            raw[gnss_identity(identity)][1].append(lat_lon)
    result = {"clock_origin": clock_origin, "raw": {}, "regular": {}, "smooth": {}}
    for identity, (times, lat_lon) in raw.items():
        times = np.array(times)
        order = np.argsort(times, kind="stable")
        times, pitch = times[order], geometry.gnss_to_pitch(np.array(lat_lon)[order])
        result["raw"][identity] = (times, pitch)
        result["regular"][identity] = regularise(times, pitch, GNSS_STEP)
        result["smooth"][identity] = preprocess_gnss(
            times, pitch, GNSS_STEP, GNSS_MAX_SPEED, GNSS_SMOOTHING_SAMPLES
        )
    result["rows"] = len(samples)
    result["unique_timestamps"] = len({clock for clock, _ in samples})
    return result


def paired_distances(a, b, offset, window, step=0.2) -> np.ndarray:
    """Same-identity distances, b sampled at a's times + offset."""
    query = np.arange(window[0], window[1], step)
    values = [np.empty(0)]
    for identity, series in a.items():
        if identity in b:
            pa = interpolate_series(*series, query, MAX_GAP)
            pb = interpolate_series(*b[identity], query + offset, MAX_GAP)
            values.append(np.hypot(*(pa - pb).T))
    return np.concatenate(values)


def identity_check(a, b, offset, window, step=0.5) -> dict:
    """For each identity of a: is the same identity of b the nearest one?"""
    query = np.arange(window[0], window[1], step)
    others = {j: interpolate_series(*b[j], query + offset, MAX_GAP) for j in b}
    closest, same, margins, mismatched = 0, [], [], []
    for identity in sorted(a):
        pa = interpolate_series(*a[identity], query, MAX_GAP)
        medians = {}
        for other, pb in others.items():
            distance = np.hypot(*(pa - pb).T)
            if np.isfinite(distance).any():
                medians[other] = float(np.nanmedian(distance))
        if identity not in medians:
            mismatched.append({"identity": name(identity), "nearest": None})
            continue
        best = min(medians, key=medians.get)
        rest = [v for k, v in medians.items() if k != identity]
        same.append(medians[identity])
        margins.append(min(rest) - medians[identity] if rest else np.nan)
        if best == identity:
            closest += 1
        else:
            mismatched.append(
                {
                    "identity": name(identity),
                    "nearest": name(best),
                    "same_identity_m": medians[identity],
                    "nearest_m": medians[best],
                }
            )
    return {
        "identities": len(a),
        "same_identity_closest": closest,
        "median_same_identity_m": float(np.median(same)) if same else None,
        "median_margin_to_nearest_other_m": float(np.nanmedian(margins))
        if margins
        else None,
        "mismatched": mismatched,
    }


def orientation(source, drone, offset, window, step=0.2) -> list[dict]:
    """The six players moving furthest (drone): agreement of axes, direction
    and path length, and whether a mirrored pitch would fit better."""
    query = np.arange(window[0], window[1], step)
    lengths = {}
    for identity in drone:
        if identity in source:
            path = interpolate_series(*drone[identity], query + offset, MAX_GAP)
            lengths[identity] = float(np.nansum(np.hypot(*np.diff(path, axis=0).T)))
    rows = []
    for identity in sorted(lengths, key=lambda i: (-lengths[i], i))[:6]:
        a = interpolate_series(*source[identity], query, MAX_GAP)
        d = interpolate_series(*drone[identity], query + offset, MAX_GAP)
        keep = np.isfinite(a).all(axis=1) & np.isfinite(d).all(axis=1)
        a, d = a[keep], d[keep]
        lag = round(1.0 / step)
        va, vd = a[lag:] - a[:-lag], d[lag:] - d[:-lag]
        moving = np.hypot(*vd.T) > 1.0
        cosine = np.sum(va * vd, axis=1) / (np.hypot(*va.T) * np.hypot(*vd.T) + 1e-9)
        rows.append(
            {
                "identity": name(identity),
                "samples": int(len(a)),
                "corr_x": float(np.corrcoef(a[:, 0], d[:, 0])[0, 1]),
                "corr_y": float(np.corrcoef(a[:, 1], d[:, 1])[0, 1]),
                "bias_x_m": float(np.mean(a[:, 0] - d[:, 0])),
                "bias_y_m": float(np.mean(a[:, 1] - d[:, 1])),
                "median_distance_m": float(np.median(np.hypot(*(a - d).T))),
                "median_distance_if_x_mirrored_m": float(
                    np.median(np.hypot(PITCH[0] - a[:, 0] - d[:, 0], a[:, 1] - d[:, 1]))
                ),
                "median_distance_if_y_mirrored_m": float(
                    np.median(np.hypot(a[:, 0] - d[:, 0], PITCH[1] - a[:, 1] - d[:, 1]))
                ),
                "median_direction_cosine_1s": float(np.median(cosine[moving]))
                if moving.any()
                else None,
                "drone_path_m": float(np.sum(np.hypot(*np.diff(d, axis=0).T))),
                "source_path_m": float(np.sum(np.hypot(*np.diff(a, axis=0).T))),
            }
        )
    return rows


def orientation_ok(rows: list[dict]) -> bool:
    return all(
        r["median_direction_cosine_1s"] is not None
        and r["median_direction_cosine_1s"] >= GATE["min_direction_cosine"]
        and r["median_distance_m"] < r["median_distance_if_x_mirrored_m"]
        and r["median_distance_m"] < r["median_distance_if_y_mirrored_m"]
        for r in rows
    )


def live_weights() -> Path:
    live = Settings()
    weights = live.storage_dir / "models" / Path(live.yolo_model).name
    if not weights.is_file():
        raise SystemExit("The live model weights are missing; nothing is downloaded")
    return weights.resolve()


def detector_settings(storage: Path) -> Settings:
    """The selected configuration with the live weights, in isolated storage."""
    return Settings(
        storage_dir=storage,
        yolo_model=str(live_weights().relative_to(ROOT)),
        **SELECTED,
    )


def video_annotation_shift(boxes: dict, instants: list[int]) -> dict:
    """Production detections on the first clip's START/MIDDLE/END frames
    (scaled like the processing video) against the ground truth of nearby
    frames: matched boxes peak at shift 0 when video and annotation align."""
    settings = detector_settings(WORK / "gate-storage")
    detector = YoloPlayerDetector(settings)
    capture = cv2.VideoCapture(str(wide_paths(WIDE_LABELS[0])[0]))
    frames, index = {}, 0
    while index <= max(instants):
        ok, image = capture.read()
        if not ok:
            raise SystemExit("The first wide-view clip ended early")
        if index in instants:
            frames[index] = cv2.resize(
                image, PROCESSING_SIZE, interpolation=cv2.INTER_AREA
            )
        index += 1
    capture.release()
    result = {}
    for number, image in frames.items():
        reported = [
            d.bbox
            for d in detector.detect(image)
            if is_reported(d.confidence, settings.yolo_confidence)
        ]
        curve = {}
        for shift in SHIFTS:
            truth = boxes.get(number + shift)
            if truth is None:
                continue
            gt = [(left, top, left + w, top + h) for left, top, w, h in truth.values()]
            matches = match_boxes(gt, reported, 0.5)
            curve[f"{shift:+d}"] = {
                "matched": len(matches),
                "mean_iou": float(np.mean([m[2] for m in matches]))
                if matches
                else None,
            }
        best = max(
            curve, key=lambda k: (curve[k]["matched"], curve[k]["mean_iou"] or 0)
        )
        result[str(number)] = {
            "reported_detections": len(reported),
            "ground_truth_boxes": len(boxes[number]),
            "by_shift_frames": curve,
            "best_shift_frames": int(best),
        }
    return result


def gate_instants(
    wide, drone, gnss, wide_offset, gnss_offset, boxes, clock_origin
) -> list[dict]:
    rows = []
    drone_label = REFERENCE_LABELS[0]
    for label, number in (("start", 0), ("middle", 374), ("end", CLIP_FRAMES - 1)):
        t_wide = WINDOW[0] + number / CAPTURE_FPS
        t_drone = t_wide + wide_offset
        t_gnss = t_drone - gnss_offset
        nearest_gnss = round(t_gnss / GNSS_STEP) * GNSS_STEP
        query = np.array([t_wide])
        d_wide, d_gnss = [], []
        for identity in sorted(wide):
            if identity not in drone:
                continue
            w = interpolate_series(*wide[identity], query, MAX_GAP)[0]
            d = interpolate_series(*drone[identity], query + wide_offset, MAX_GAP)[0]
            d_wide.append(float(np.hypot(*(w - d))))
            if identity in gnss:
                g = interpolate_series(*gnss[identity], np.array([t_gnss]), MAX_GAP)[0]
                d_gnss.append(float(np.hypot(*(g - d))))
        rows.append(
            {
                "instant": label,
                "processing_video_frame_0_based": number,
                "wide_clip": f"{WIDE_LABELS[0]:04d}_{WIDE_LABELS[0] + 30:04d}",
                "wide_video_frame_0_based": number,
                "wide_annotation_frame": number + 1,
                "wide_ground_truth_boxes": len(boxes[number]),
                "capture_time_s": round(t_wide, 4),
                "drone_label_time_s": round(t_drone, 4),
                "drone_clip": f"{drone_label:04d}_{drone_label + 30:04d}",
                "drone_annotation_frame": round((t_drone - drone_label) * CAPTURE_FPS)
                + 1,
                "gnss_time_s": round(t_gnss, 4),
                "gnss_clock": clock_text(clock_origin + t_gnss),
                "nearest_gnss_sample_clock": clock_text(clock_origin + nearest_gnss),
                "players_wide_vs_drone": int(np.isfinite(d_wide).sum()),
                "median_wide_vs_drone_m": float(np.nanmedian(d_wide)),
                "max_wide_vs_drone_m": float(np.nanmax(d_wide)),
                "players_gnss_vs_drone": int(np.isfinite(d_gnss).sum()),
                "median_gnss_vs_drone_m": float(np.nanmedian(d_gnss)),
                "max_gnss_vs_drone_m": float(np.nanmax(d_gnss)),
            }
        )
    return rows


def sync_gate(args) -> int:
    geometry = Geometry()
    boxes, wide = load_wide(geometry)
    drone_clips = load_drone(geometry)
    drone_all = merge(drone_clips, REFERENCE_LABELS)
    gnss = load_gnss(geometry)
    clock_origin = gnss["clock_origin"]
    regular = gnss["regular"]
    report = {
        "window_capture_seconds": list(WINDOW),
        "timing_model": {
            "wide_view": f"capture time = (label * {WIDE_TAGGED_FPS:g} + frame - 1) / "
            f"{CAPTURE_FPS:g}; the released clips are {CLIP_FRAMES}-frame pieces "
            f"tagged {WIDE_TAGGED_FPS:g} fps of {CAPTURE_FPS:g} fps footage",
            "drone": f"label time = label + (frame - 1) / {CAPTURE_FPS:g}",
            "gnss": "GNSS time = clock - clock origin; the first sample of "
            "G_20200220_1_0300_0330 is 300.1 s",
            "gnss_clock_origin": clock_text(clock_origin),
            "gnss_identity": "GNSS player p = wide-view/drone player (p + 2) mod 11 "
            "of the same team (measured from reference geometry only)",
        },
        "calibration": geometry.report(),
        "gate_criteria": GATE,
    }

    # 1. Gate: the first FOOTLYTICS clip only (capture 300-325 s).
    first = (WINDOW[0], WINDOW[0] + CLIP_FRAMES / CAPTURE_FPS)
    halves = ((first[0], sum(first) / 2), (sum(first) / 2, first[1]))
    wide_grid = np.arange(-1.0, 2.0001, 0.02)
    gnss_grid = np.arange(-3.0, 1.0001, 0.02)
    o_wd, s_wd = velocity_offset(wide, drone_all, first, wide_grid)
    o_gd, s_gd = velocity_offset(regular, drone_all, first, gnss_grid)
    o_wg, _ = velocity_offset(wide, regular, first, np.arange(-1.0, 3.0001, 0.02))
    half_wd = [velocity_offset(wide, drone_all, h, wide_grid)[0] for h in halves]
    half_gd = [velocity_offset(regular, drone_all, h, gnss_grid)[0] for h in halves]
    gate = {
        "clip": "wide 0360_0390 (processing frames 0-749), drone 0300_0330, GNSS "
        "0300_0330",
        "wide_to_drone_offset_s": o_wd,
        "wide_to_drone_velocity_error_m": s_wd,
        "wide_to_drone_offset_by_half_s": half_wd,
        "gnss_to_drone_offset_s": o_gd,
        "gnss_to_drone_velocity_error_m": s_gd,
        "gnss_to_drone_offset_by_half_s": half_gd,
        "wide_to_gnss_offset_s": o_wg,
        "closure_wide_to_gnss_minus_model_s": o_wg - (o_wd - o_gd),
        "median_distance_m": {
            "wide_vs_drone_at_offset": float(
                np.nanmedian(paired_distances(wide, drone_all, o_wd, first))
            ),
            "wide_vs_drone_at_zero": float(
                np.nanmedian(paired_distances(wide, drone_all, 0.0, first))
            ),
            "gnss_vs_drone_at_offset": float(
                np.nanmedian(paired_distances(regular, drone_all, o_gd, first))
            ),
            "gnss_vs_drone_at_zero": float(
                np.nanmedian(paired_distances(regular, drone_all, 0.0, first))
            ),
        },
        "identity": {
            "wide_vs_drone": identity_check(wide, drone_all, o_wd, first),
            "gnss_vs_drone": identity_check(regular, drone_all, o_gd, first),
            "wide_vs_gnss": identity_check(wide, regular, o_wd - o_gd, first),
        },
        "instants": gate_instants(
            wide, drone_all, regular, o_wd, o_gd, boxes, clock_origin
        ),
        "video_vs_annotation_detection_shift": video_annotation_shift(
            boxes, [0, 374, CLIP_FRAMES - 1]
        ),
        "orientation": {
            "wide_vs_drone": orientation(wide, drone_all, o_wd, first),
            "gnss_vs_drone": orientation(regular, drone_all, o_gd, first),
        },
    }
    checks = {
        "offsets_bounded": abs(o_wd) <= GATE["max_abs_offset_s"]
        and abs(o_gd) <= GATE["max_abs_offset_s"],
        "offsets_stable_within_clip": abs(half_wd[0] - half_wd[1])
        <= GATE["max_half_clip_offset_change_s"]
        and abs(half_gd[0] - half_gd[1]) <= GATE["max_half_clip_offset_change_s"],
        "wide_drone_identities": gate["identity"]["wide_vs_drone"][
            "same_identity_closest"
        ]
        >= GATE["min_same_identity_closest"],
        "gnss_drone_identities": gate["identity"]["gnss_vs_drone"][
            "same_identity_closest"
        ]
        >= GATE["min_same_identity_closest"],
        "wide_drone_distance": gate["median_distance_m"]["wide_vs_drone_at_offset"]
        <= GATE["max_median_wide_drone_m"],
        "gnss_drone_distance": gate["median_distance_m"]["gnss_vs_drone_at_offset"]
        <= GATE["max_median_gnss_drone_m"],
        "video_annotation_aligned": all(
            abs(v["best_shift_frames"]) <= 1
            for v in gate["video_vs_annotation_detection_shift"].values()
        ),
        "orientation_wide": orientation_ok(gate["orientation"]["wide_vs_drone"]),
        "orientation_gnss": orientation_ok(gate["orientation"]["gnss_vs_drone"]),
    }
    checks = {key: bool(value) for key, value in checks.items()}
    gate["checks"] = checks
    gate["passed"] = all(checks.values())
    report["gate"] = gate
    if not gate["passed"]:
        write_gate(report)
        print(json.dumps({"gate": "FAILED", "checks": checks}, indent=1))
        return 1

    # 2. Identity consistency of every reference clip over the whole window:
    # drone labels against the wide view; GNSS labels against the drone (the
    # gate's test), or against the wide view where no consistent drone clip
    # exists. Against the wide view, marking opponents 2-4 m apart can be
    # nearer than the same identity, so that test is held to the lowest count
    # reached by the drone-verified clips.
    minimum = GATE["min_same_identity_closest"]
    clips = {}
    for label in REFERENCE_LABELS:
        key = f"{label:04d}_{label + 30:04d}"
        window = (max(WINDOW[0], label - o_wd), min(WINDOW[1], label + 30 - o_wd))
        drone_check = identity_check(wide, drone_clips[label], o_wd, window)
        gnss_window = (max(WINDOW[0], label), min(WINDOW[1], label + 30))
        clips[key] = {
            "drone_vs_wide": drone_check,
            "drone_consistent": drone_check["same_identity_closest"] >= minimum,
            "gnss_vs_wide": identity_check(wide, regular, o_wd - o_gd, gnss_window),
        }
        if clips[key]["drone_consistent"]:
            gnss_check = identity_check(
                regular, drone_clips[label], o_gd, (label - o_gd, label + 30 - o_gd)
            )
            clips[key]["gnss_vs_drone"] = gnss_check
            clips[key]["gnss_consistent"] = (
                gnss_check["same_identity_closest"] >= minimum
            )
    verified = [c for c in clips.values() if "gnss_vs_drone" in c]
    wide_floor = min(c["gnss_vs_wide"]["same_identity_closest"] for c in verified)
    for item in clips.values():
        if "gnss_vs_drone" not in item:
            item["gnss_consistent"] = (
                item["gnss_vs_wide"]["same_identity_closest"] >= wide_floor
            )
            item["gnss_rule"] = (
                f"no consistent drone clip: against the wide view, at least "
                f"{wide_floor} identities (the lowest drone-verified clip)"
            )
    usable = [
        label
        for label in REFERENCE_LABELS
        if clips[f"{label:04d}_{label + 30:04d}"]["drone_consistent"]
    ]
    drone = merge(drone_clips, usable)

    # 3. Reference time model over the consistent drone clips (reference data
    # only; no FOOTLYTICS output exists yet).
    rows = []
    for label in usable:
        window = (label, label + 29.0)
        rows.append(
            {
                "window_s": list(window),
                "wide_to_drone_s": velocity_offset(wide, drone, window, wide_grid)[0],
                "gnss_to_drone_s": velocity_offset(regular, drone, window, gnss_grid)[
                    0
                ],
                "wide_to_gnss_s": velocity_offset(
                    wide, regular, window, np.arange(-1.0, 3.0001, 0.02)
                )[0],
            }
        )
    centres = np.array([np.mean(r["window_s"]) for r in rows])
    wide_values = np.array([r["wide_to_drone_s"] for r in rows])
    gnss_values = np.array([r["gnss_to_drone_s"] for r in rows])
    drift, intercept = np.polyfit(centres - WINDOW[0], wide_values, 1)
    model = TimeModel(float(intercept), float(drift), float(gnss_values.mean()))
    gnss_slope = float(np.polyfit(centres - WINDOW[0], gnss_values, 1)[0])
    for row, centre_time in zip(rows, centres, strict=True):
        row["wide_to_drone_model_s"] = float(model.drone(centre_time) - centre_time)
        row["wide_to_gnss_model_s"] = float(model.gnss(centre_time) - centre_time)
    full = {
        "wide_vs_drone": [],
        "gnss_vs_drone": [],
    }
    for label in usable:
        window = (label, label + 29.0)
        query = np.arange(*window, 0.2)
        for identity, series in wide.items():
            if identity in drone:
                a = interpolate_series(*series, query, MAX_GAP)
                b = interpolate_series(*drone[identity], model.drone(query), MAX_GAP)
                full["wide_vs_drone"].extend(np.hypot(*(a - b).T))
            if identity in regular and identity in drone:
                g = interpolate_series(*regular[identity], model.gnss(query), MAX_GAP)
                b = interpolate_series(*drone[identity], model.drone(query), MAX_GAP)
                full["gnss_vs_drone"].extend(np.hypot(*(g - b).T))
    report["reference_clips"] = clips
    report["drone_clips_used"] = [f"{label:04d}_{label + 30:04d}" for label in usable]
    report["time_model"] = {
        "wide_offset_at_300_s": model.wide_offset,
        "wide_drift_s_per_s": model.wide_drift,
        "gnss_offset_s": model.gnss_offset,
        "gnss_offset_sd_s": float(gnss_values.std()),
        "gnss_drift_s_per_s_informational": gnss_slope,
        "wide_residual_sd_s": float(
            np.std(wide_values - (intercept + drift * (centres - WINDOW[0])))
        ),
        "windows": rows,
        "method": "velocity alignment (1 s displacement vectors of the same "
        "identities moving > 1 m/s), 29 s windows inside each consistent drone "
        "clip; linear fit for the wide view, mean for GNSS",
    }
    report["position_agreement_with_time_model_m"] = {
        key: stats(values) for key, values in full.items()
    }
    write_gate(report)
    print(
        json.dumps(
            {
                "gate": {k: v for k, v in gate.items() if k not in ("orientation",)},
                "reference_clips": {
                    k: {
                        "drone_vs_wide": v["drone_vs_wide"]["same_identity_closest"],
                        "gnss_vs_drone": v.get("gnss_vs_drone", {}).get(
                            "same_identity_closest"
                        ),
                        "gnss_vs_wide": v["gnss_vs_wide"]["same_identity_closest"],
                        "drone_ok": v["drone_consistent"],
                        "gnss_ok": v["gnss_consistent"],
                    }
                    for k, v in clips.items()
                },
                "time_model": {
                    k: v for k, v in report["time_model"].items() if k != "windows"
                },
                "agreement": report["position_agreement_with_time_model_m"],
            },
            indent=1,
            default=float,
        )[:12000]
    )
    print(json.dumps(report["calibration"], indent=1)[:3000])
    return 0


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def usage() -> tuple[float, float]:
    """CPU seconds and peak resident memory (MB) of this process so far."""
    used = resource.getrusage(resource.RUSAGE_SELF)
    return used.ru_utime + used.ru_stime, used.ru_maxrss / 1024


def probe(path: Path) -> dict:
    """Stream facts with every frame counted (ffprobe)."""
    data = json.loads(
        subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-count_frames",
                "-show_entries",
                "stream=codec_name,width,height,r_frame_rate,avg_frame_rate,"
                "nb_read_frames,pix_fmt",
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
    stream = data["streams"][0]
    return {
        "codec": stream["codec_name"],
        "width": int(stream["width"]),
        "height": int(stream["height"]),
        "pixel_format": stream["pix_fmt"],
        "tagged_fps": float(Fraction(stream["r_frame_rate"])),
        "average_fps": float(Fraction(stream["avg_frame_rate"])),
        "frames": int(stream["nb_read_frames"]),
        "duration_seconds": float(data["format"]["duration"]),
    }


def prepare_video(args) -> int:
    """All 9,000 frames of the twelve clips, in order, retimed to the capture
    rate (30 fps) and scaled to 2560 px; never cropped or resampled in time."""
    gate = json.loads((OUTPUT / "sync_gate.json").read_text(encoding="utf-8"))
    if not gate.get("gate", {}).get("passed"):
        raise SystemExit("The synchronization gate has not passed")
    if VIDEO.exists():
        raise SystemExit(f"{VIDEO} exists; it is never overwritten")
    WORK.mkdir(parents=True, exist_ok=True)
    inputs = []
    for label in WIDE_LABELS:
        path = wide_paths(label)[0]
        facts = probe(path)
        if (facts["width"], facts["height"], facts["frames"]) != (
            *SOURCE_SIZE,
            CLIP_FRAMES,
        ):
            raise SystemExit(f"{path.name} is not {SOURCE_SIZE} x {CLIP_FRAMES}")
        inputs.append({"file": path.name, "sha256": sha256(path), **facts})
    listing = WORK / "concat.txt"
    listing.write_text(
        "".join(f"file '{wide_paths(label)[0]}'\n" for label in WIDE_LABELS),
        encoding="utf-8",
    )
    width, height = PROCESSING_SIZE
    command = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        # Ignore the 25 fps tags: one input frame per 1/30 s.
        "-r",
        f"{CAPTURE_FPS:g}",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(listing),
        "-vf",
        f"setpts=N/({CAPTURE_FPS:g}*TB),scale={width}:{height}:flags=area",
        "-fps_mode",
        "passthrough",
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        str(VIDEO),
    ]
    started = time.monotonic()
    subprocess.run(command, check=True)
    encode_seconds = time.monotonic() - started
    output = probe(VIDEO)
    expected = len(WIDE_LABELS) * CLIP_FRAMES
    if (
        output["frames"] != expected
        or (output["width"], output["height"]) != PROCESSING_SIZE
        or abs(output["average_fps"] - CAPTURE_FPS) > 1e-6
    ):
        raise SystemExit(f"Unexpected processing video: {output}")
    verification = verify_frames(expected)
    if not verification["passed"]:
        raise SystemExit(f"Frame order check failed: {verification}")
    record = {
        "created_at": datetime.now(UTC).isoformat(),
        "inputs": inputs,
        "command": [part if part != str(ROOT) else "." for part in command],
        "output": {
            "path": str(VIDEO.relative_to(ROOT)),
            "sha256": sha256(VIDEO),
            "bytes": VIDEO.stat().st_size,
            **output,
        },
        "scale_x": SCALE_X,
        "scale_y": SCALE_Y,
        "timing": "frame k of the processing video is capture time 300 + k / 30 s",
        "encode_seconds": encode_seconds,
        "frame_order_verification": verification,
    }
    VIDEO_RECORD.write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in record.items() if k != "inputs"}, indent=1))
    return 0


def verify_frames(expected: int) -> dict:
    """Each checked output frame is closest (MSE) to the scaled source frame of
    the same index rather than its neighbours; clip boundaries included."""
    checks = {0, 1, 4499, 4500, expected - 2, expected - 1}
    for clip in range(1, len(WIDE_LABELS)):
        checks |= {clip * CLIP_FRAMES - 1, clip * CLIP_FRAMES}
    needed = {k + d for k in checks for d in (-1, 0, 1) if 0 <= k + d < expected}
    source = {}
    for position, label in enumerate(WIDE_LABELS):
        wanted = {k - position * CLIP_FRAMES for k in needed}
        wanted = {k for k in wanted if 0 <= k < CLIP_FRAMES}
        if not wanted:
            continue
        capture = cv2.VideoCapture(str(wide_paths(label)[0]))
        for index in range(max(wanted) + 1):
            ok, image = capture.read()
            if not ok:
                raise SystemExit(f"Source clip {label} ended early")
            if index in wanted:
                scaled = cv2.resize(
                    image, PROCESSING_SIZE, interpolation=cv2.INTER_AREA
                )
                source[position * CLIP_FRAMES + index] = cv2.cvtColor(
                    scaled, cv2.COLOR_BGR2GRAY
                ).astype(np.float32)
        capture.release()
    capture = cv2.VideoCapture(str(VIDEO))
    rows, decoded = [], 0
    while True:
        ok, image = capture.read()
        if not ok:
            break
        if decoded in checks:
            frame = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY).astype(np.float32)
            errors = {
                d: float(np.mean((frame - source[decoded + d]) ** 2))
                for d in (-1, 0, 1)
                if decoded + d in source
            }
            rows.append(
                {
                    "frame": decoded,
                    "mse_same": errors[0],
                    "mse_previous": errors.get(-1),
                    "mse_next": errors.get(1),
                    "same_is_closest": min(errors, key=errors.get) == 0,
                }
            )
        decoded += 1
    capture.release()
    return {
        "decoded_frames": decoded,
        "checked_frames": len(rows),
        "rows": rows,
        "passed": decoded == expected and all(r["same_is_closest"] for r in rows),
    }


def calibration_inputs(geometry: Geometry) -> dict:
    """The official wide-view keypoints as a FOOTLYTICS calibration on the
    processing video (no database record)."""
    image_points = [{"x": float(x), "y": float(y)} for x, y in geometry.wide_image]
    pitch_points = [{"x": float(x), "y": float(y)} for x, y in geometry.pitch_w]
    roi = build_pitch_roi(image_points, pitch_points, *PITCH, *PROCESSING_SIZE)
    return {
        "image_points": image_points,
        "pitch_points": pitch_points,
        "homography_matrix": geometry.h_wide.tolist(),
        "roi": roi,
        "roi_polygon": roi.polygon.tolist() if roi else None,
    }


def stage(timings: dict, key: str, started: float, cpu: float, utc: str) -> None:
    timings[key] = {
        "seconds": time.monotonic() - started,
        "cpu_seconds": usage()[0] - cpu,
        "started_utc": utc,
        "ended_utc": datetime.now(UTC).isoformat(),
    }


def begin() -> tuple[float, float, str]:
    return time.monotonic(), usage()[0], datetime.now(UTC).isoformat()


def progress_printer(name: str):
    shown = {"percent": -10}

    def report(*values) -> None:
        done, total = values[-2], values[-1]
        percent = int(100 * done / total) if total else 0
        if percent >= shown["percent"] + 10:
            shown["percent"] = percent
            print(json.dumps({"stage": name, "percent": percent}), flush=True)

    return report


def detection_stage(
    settings: Settings, calibration: dict, placeholder_time: str, timings: dict
) -> tuple[dict, str, str]:
    """Production detection of the processing video into
    ``settings.storage_dir``: (summary, artifact path, device)."""
    width, height = PROCESSING_SIZE
    started = begin()
    detector = YoloPlayerDetector(settings)
    with DetectionArtifact(settings, MATCH_ID, VIDEO_ID, DETECTION_JOB, 0) as artifact:
        run = detect_video(
            VIDEO,
            detector,
            stride=settings.detection_frame_stride,
            image_width=width,
            image_height=height,
            roi=calibration["roi"],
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
            "roi_filter_applied": calibration["roi"] is not None,
            "roi_skip_reason": None if calibration["roi"] else "ROI unavailable",
            "calibration_id": CALIBRATION_ID,
            "calibration_updated_at": placeholder_time,
            "artifact_format": "csv",
        }
        detection_path = artifact.publish()
        artifact.keep()
    stage(timings, "detection", *started)
    return detection, detection_path, detector.device


def tracking_stage(
    settings: Settings,
    detection_summary: DetectionSummary,
    detection_path: str,
    timings: dict,
) -> tuple[dict, str]:
    """Production ByteTrack over the saved detection artifact
    ``settings.storage_dir / detection_path``: (summary, artifact path)."""
    width, height = PROCESSING_SIZE
    started = begin()
    tracker = ByteTrackTracker(
        settings,
        match_id=MATCH_ID,
        image_width=width,
        image_height=height,
        frame_stride=detection_summary.frame_stride,
    )
    with TrackingArtifact(settings, MATCH_ID, VIDEO_ID, TRACKING_JOB, 0) as artifact:
        run = track_detections(
            settings.storage_dir / detection_path,
            detection_summary,
            tracker,
            duration=detection_summary.decoded_frames / CAPTURE_FPS,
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
            / CAPTURE_FPS,
            "low_confidence_association": detection_summary.stored_confidence_threshold
            <= settings.track_low_thresh,
        }
        tracks_path = artifact.publish()
        artifact.keep()
    stage(timings, "tracking", *started)
    return tracking, tracks_path


def run_pipeline(args) -> int:
    """Detection -> ByteTrack -> coordinate mapping -> trajectory cleaning ->
    player analytics with the production functions and artifact writers."""
    record = json.loads(VIDEO_RECORD.read_text(encoding="utf-8"))
    if sha256(VIDEO) != record["output"]["sha256"]:
        raise SystemExit("The processing video changed")
    if RUN.exists():
        raise SystemExit(f"{RUN} exists; results are kept (choose a new folder)")
    settings = detector_settings(RUN / "storage")
    geometry = Geometry()
    calibration = calibration_inputs(geometry)
    facts = record["output"]
    duration = facts["frames"] / CAPTURE_FPS
    placeholder_time = datetime.now(UTC).isoformat()
    RUN.mkdir(parents=True)
    timings, started_all = {}, time.monotonic()
    detection, detection_path, device = detection_stage(
        settings, calibration, placeholder_time, timings
    )
    detection_summary = DetectionSummary.model_validate(detection)
    tracking, tracks_path = tracking_stage(
        settings, detection_summary, detection_path, timings
    )
    tracking_summary = TrackingSummary.model_validate(tracking)

    started = begin()
    with CoordinateArtifact(
        settings, MATCH_ID, VIDEO_ID, COORDINATE_JOB, 0
    ) as artifact:
        run = map_tracking(
            settings.storage_dir / tracks_path,
            detection_summary,
            tracking_summary,
            duration,
            calibration["homography_matrix"],
            *PITCH,
            write_position=artifact.write_position,
            progress=progress_printer("mapping"),
        )
        coordinates = CoordinateSummary(
            **asdict(run),
            tracking_job_id=TRACKING_JOB,
            tracking_attempt=0,
            calibration_id=CALIBRATION_ID,
            calibration_updated_at=placeholder_time,
            pitch_length_metres=PITCH[0],
            pitch_width_metres=PITCH[1],
            bounds_tolerance_metres=PITCH_TOLERANCE_METRES,
        )
        coordinates_path = artifact.publish()
        artifact.keep()
    stage(timings, "mapping", *started)

    # Cleaning and analytics: the production functions with local CSV sinks.
    started = begin()
    trajectories_path = RUN / "trajectories.csv"
    (RUN / "cleaning-scratch").mkdir()
    with trajectories_path.open("w", newline="", encoding="utf-8") as stream:
        sink = SimpleNamespace(writer=csv.writer(stream))
        sink.writer.writerow(TRAJECTORY_COLUMNS)
        cleaning = clean_coordinates(
            settings.storage_dir / coordinates_path,
            coordinates,
            detection_summary.decoded_frames,
            detection_summary.frame_stride,
            duration,
            settings,
            RUN / "cleaning-scratch",
            write_observation=lambda point: TrajectoryArtifact.write_observation(
                sink, point
            ),
            progress=progress_printer("cleaning"),
        )
    trajectory = TrajectorySummary(
        **asdict(cleaning),
        coordinate_job_id=COORDINATE_JOB,
        coordinate_attempt=0,
        pitch_length_metres=PITCH[0],
        pitch_width_metres=PITCH[1],
        max_plausible_speed_mps=settings.trajectory_max_plausible_speed_mps,
        max_gap_seconds=settings.trajectory_max_gap_seconds,
        smoothing_window=settings.trajectory_smoothing_window,
        smoothing_max_shift_metres=settings.trajectory_smoothing_max_shift_metres,
        boundary_tolerance_metres=settings.pitch_boundary_tolerance_metres,
    )
    stage(timings, "cleaning", *started)

    started = begin()
    outputs: dict[str, list] = defaultdict(list)
    with closing(
        read_trajectories(
            trajectories_path,
            trajectory,
            detection_summary.decoded_frames,
            detection_summary.frame_stride,
            duration,
        )
    ) as source:
        analytics = calculate_players(
            source,
            trajectory,
            settings,
            write=lambda kind, row: outputs[kind].append(row),
            progress=progress_printer("analytics"),
        )
    for kind in ("intervals", "sprints", "players"):
        rows = [row.model_dump(mode="json") for row in outputs[kind]]
        with (RUN / f"{kind}.csv").open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]) if rows else ["-"])
            writer.writeheader()
            writer.writerows(rows)
    stage(timings, "analytics", *started)
    import torch

    result = {
        "created_at": datetime.now(UTC).isoformat(),
        "code_revision": subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True
        ).stdout.strip(),
        "settings": {
            key: getattr(settings, key)
            for key in (
                "yolo_model",
                "yolo_image_size",
                "detection_frame_stride",
                "yolo_confidence",
                "detection_candidate_confidence",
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
            )
        },
        "overrides_of_live_defaults": SELECTED,
        "weights": {
            "path": str(live_weights().relative_to(ROOT)),
            "sha256": sha256(live_weights()),
        },
        "video": {"path": str(VIDEO.relative_to(ROOT)), "sha256": sha256(VIDEO)},
        "calibration": {
            key: calibration[key]
            for key in ("image_points", "pitch_points", "homography_matrix")
        }
        | {
            "roi_polygon": calibration["roi_polygon"],
            "method": "production compute_homography (RANSAC 0.5 m) on the 65 "
            "official fisheye_keypoints.json points scaled to the processing video",
            "placeholders": "calibration id 1 and its timestamp are schema "
            "placeholders; no database record exists",
        },
        "detection": {"summary": detection, "artifact": detection_path},
        "tracking": {"summary": tracking, "artifact": tracks_path},
        "coordinates": {
            "summary": coordinates.model_dump(mode="json"),
            "artifact": coordinates_path,
        },
        "trajectory": trajectory.model_dump(mode="json"),
        "analytics": asdict(analytics),
        "timings": timings,
        "total_seconds": time.monotonic() - started_all,
        "peak_rss_mb": usage()[1],
        "hardware": {
            "processor": platform.processor() or platform.machine(),
            "logical_cpus": os.cpu_count(),
            "torch_threads": torch.get_num_threads(),
            "torch": torch.__version__,
            "python": platform.python_version(),
            "device": device,
        },
    }
    (RUN / "run.json").write_text(
        json.dumps(result, indent=1, default=str) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {
                k: result[k]
                for k in ("timings", "total_seconds", "peak_rss_mb", "analytics")
            },
            indent=1,
            default=str,
        )
    )
    return 0


# Evaluation rules, fixed before any FOOTLYTICS output existed.
IOU = 0.5
LOOSE_IOU = 0.3  # identity-break sensitivity only
# Ground-truth box height in processing-video pixels (GT p5 / median / p95:
# 8.8 / 15.4 / 33.5 px).
HEIGHT_BINS = (("small", 0.0, 12.0), ("medium", 12.0, 24.0), ("large", 24.0, math.inf))
NEARBY_METRES = 3.0  # identity swap: the new track's previous player this close
# A GNSS unit is a usable movement reference when it follows its player.
GNSS_RULE = {"max_median_position_m": 5.0, "max_median_displacement_1s_m": 1.0}
MIN_PERCENT_REFERENCE_M = 10.0  # percentage errors only from 10 m of reference
SPRINT_TOLERANCE_S = 0.5  # one GNSS smoothing window
NEAR_THRESHOLD_MPS = 0.5
EXPLORATORY = {
    "min_peak_segments": 20,
    "max_reference_peak_mae_mps": 0.5,
    "min_reference_sprints": 5,
    "min_reference_sprint_agreement_f1": 0.8,
}
ELIGIBILITY = {
    "position_samples": 100,
    "movement_seconds": 30.0,
    "peak_segments_of_1s": 3,
    "sprint_window_share": 0.5,
    "window_kpi_best_track_share": 0.8,
}


def code_of(identity: Identity) -> int:
    """Positive player code (production identifiers must be > 0): team 0 is
    100-110, team 1 is 200-210."""
    return (int(identity[0]) + 1) * 100 + int(identity[1])


def label_of(code: int) -> str:
    return f"{team_of(code)}/{code % 100}"


def team_of(code: int) -> int:
    return code // 100 - 1


def corners(box) -> tuple[float, float, float, float]:
    left, top, width, height = box
    return left, top, left + width, top + height


def read_rows(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def row_box(row: dict) -> tuple[float, float, float, float]:
    return tuple(float(row[key]) for key in ("x1", "y1", "x2", "y2"))


def signed(values) -> dict:
    """Signed errors: bias, MAE, median absolute error, RMSE."""
    values = np.asarray(list(values), dtype=float)
    values = values[np.isfinite(values)]
    if not values.size:
        return {"count": 0}
    return {
        "count": int(values.size),
        "bias": float(values.mean()),
        "mae": float(np.abs(values).mean()),
        "median_ae": float(np.median(np.abs(values))),
        "rmse": float(np.sqrt(np.mean(values**2))),
    }


def write_table(path: Path, rows: list[dict]) -> None:
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(
            {k: round(v, 4) if isinstance(v, float) else v for k, v in row.items()}
            for row in rows
        )


def read_detections(path: Path) -> dict[int, list]:
    """Processing frame -> [(corner box, confidence)] of a detection artifact."""
    detections: dict[int, list] = defaultdict(list)
    for row in read_rows(path):
        detections[int(row["frame_number"])].append(
            (row_box(row), float(row["confidence"]))
        )
    return detections


def read_tracks(path: Path) -> dict[int, list]:
    """Processing frame -> track observations of a tracking artifact."""
    tracks: dict[int, list] = defaultdict(list)
    for row in read_rows(path):
        tracks[int(row["frame_number"])].append(
            SimpleNamespace(
                track=int(row["track_id"]),
                box=row_box(row),
                confidence=float(row["confidence"]),
                timestamp=float(row["timestamp_seconds"]),
            )
        )
    return tracks


def load_outputs(run: dict) -> SimpleNamespace:
    storage = RUN / "storage"
    detections = read_detections(storage / run["detection"]["artifact"])
    tracks = read_tracks(storage / run["tracking"]["artifact"])
    coordinates = {
        (int(row["frame_number"]), int(row["track_id"])): (
            float(row["pitch_x"]),
            float(row["pitch_y"]),
        )
        for row in read_rows(storage / run["coordinates"]["artifact"])
    }
    trajectory = TrajectorySummary.model_validate(run["trajectory"])
    frames = run["detection"]["summary"]["decoded_frames"]
    clean = {}
    with closing(
        read_trajectories(
            RUN / "trajectories.csv",
            trajectory,
            frames,
            run["detection"]["summary"]["frame_stride"],
            frames / CAPTURE_FPS,
        )
    ) as source:
        for row in source:
            if row.clean is not None:
                clean[(row.frame, row.track_id)] = row.clean
    windows = [
        MovementWindow(
            int(row["track_id"]),
            int(row["start_frame"]),
            int(row["end_frame"]),
            float(row["start_timestamp"]),
            float(row["end_timestamp"]),
            float(row["distance_metres"]),
        )
        for row in read_rows(RUN / "intervals.csv")
    ]
    sprints = [row for row in read_rows(RUN / "sprints.csv") if "track_id" in row]
    return SimpleNamespace(
        detections=detections,
        tracks=tracks,
        coordinates=coordinates,
        clean=clean,
        windows=windows,
        sprints=sprints,
        players=read_rows(RUN / "players.csv"),
    )


def ground_truth(
    geometry: Geometry, boxes: dict, processed: list[int]
) -> tuple[dict[int, list], float, dict[Identity, int]]:
    """Per processed frame: (player code, corner box, foot in metres); the
    camera-side touchline y; the player codes."""
    identities = sorted({i for frame in boxes.values() for i in frame})
    codes = {i: code_of(i) for i in identities}
    gt: dict[int, list] = {}
    for k in processed:
        items = sorted(boxes.get(k, {}).items())
        feet = (
            apply_homography(geometry.h_wide, np.array([foot(b) for _, b in items]))
            if items
            else np.empty((0, 2))
        )
        gt[k] = [
            (codes[i], corners(b), (float(p[0]), float(p[1])))
            for (i, b), p in zip(items, feet, strict=True)
        ]
    bottom = apply_homography(
        geometry.h_wide, np.array([[PROCESSING_SIZE[0] / 2, PROCESSING_SIZE[1] - 1]])
    )[0]
    return gt, PITCH[1] if bottom[1] > PITCH[1] / 2 else 0.0, codes


def region_of(point, camera_y: float) -> str:
    """Third of the pitch width, counted from the camera-side touchline."""
    depth = abs(point[1] - camera_y)
    third = PITCH[1] / 3
    return "near" if depth < third else "middle" if depth < 2 * third else "far"


def clip_data(gt: dict, detections, tracks, processed: list[int], video: dict):
    """The window as Phase 15 evaluation input (tracks optional)."""
    total = len(WIDE_LABELS) * CLIP_FRAMES
    annotation_digest = hashlib.sha256(
        "".join(sha256(wide_paths(label)[1]) for label in WIDE_LABELS).encode()
    ).hexdigest()
    annotations = FileRef(
        path="data/external/soccertrack_2022/wide_view/annotations (12 clips; "
        "sha256 of their digests)",
        sha256=annotation_digest,
    )
    return ClipData(
        clip=Clip(
            clip_id="soccertrack-2022-20200220-1-300-600",
            video=FileRef(path=video["path"], sha256=video["sha256"]),
            frames=annotations,
            annotations=annotations,
            fps=CAPTURE_FPS,
            frame_count=total,
            width=PROCESSING_SIZE[0],
            height=PROCESSING_SIZE[1],
            duration_seconds=total / CAPTURE_FPS,
            football_format="11v11",
            conditions="SoccerTrack 2022 fixed wide view (rectified fisheye "
            "panorama), 2560 px processing video",
            pitch_length_metres=PITCH[0],
            pitch_width_metres=PITCH[1],
        ),
        frames=[Frame(k, k / CAPTURE_FPS, True) for k in processed],
        annotations=[
            Observation(k, k / CAPTURE_FPS, b, track_id=str(c))
            for k in processed
            for c, b, _ in gt[k]
        ],
        detections=[
            Observation(k, k / CAPTURE_FPS, b, confidence=c)
            for k in processed
            for b, c in detections.get(k, [])
        ],
        tracks=None
        if tracks is None
        else [
            Observation(k, k / CAPTURE_FPS, t.box, track_id=str(t.track))
            for k in processed
            for t in tracks.get(k, [])
        ],
    )


def detection_section(
    gt: dict,
    detections,
    processed: list[int],
    confidence: float,
    camera_y: float,
    video: dict,
) -> dict:
    """Phase T: IoU 0.5 detection metrics (Phase 15 code) and recall by box
    height and pitch region; ``reported`` holds the boxes >= ``confidence``."""
    reported = {
        k: [b for b, c in detections.get(k, []) if c >= confidence] for k in processed
    }
    metrics = evaluate_detection(
        [clip_data(gt, detections, None, processed, video)], IOU, confidence
    )
    strata, found = Counter(), Counter()
    for k in processed:
        hits = {
            a for a, _, _ in match_boxes([b for _, b, _ in gt[k]], reported[k], IOU)
        }
        for index, (_, b, point) in enumerate(gt[k]):
            height = b[3] - b[1]
            size = next(n for n, low, high in HEIGHT_BINS if low <= height < high)
            for key in (f"height_{size}", f"region_{region_of(point, camera_y)}"):
                strata[key] += 1
                found[key] += index in hits
    return {
        "metrics": metrics,
        "recall_by_stratum": {
            key: {
                "ground_truth_boxes": strata[key],
                "share_of_boxes_percent": 100
                * strata[key]
                / sum(
                    v for k, v in strata.items() if k.split("_")[0] == key.split("_")[0]
                ),
                "recall": found[key] / strata[key],
            }
            for key in sorted(strata)
        },
        "reported": reported,
    }


def tracking_section(
    gt: dict,
    detections,
    tracks,
    processed: list[int],
    stride: int,
    reported: dict,
    video: dict,
) -> dict:
    """Phase U: IoU tracking metrics (Phase 15 code), track durations and
    per-player identity coverage (one-to-one IoU association per frame; several
    tracks may cover one player; no stitching). ``reported`` holds the reported
    detections per frame."""
    step_seconds = stride / CAPTURE_FPS
    tracking_iou, _ = evaluate_tracking(
        [clip_data(gt, detections, tracks, processed, video)], IOU
    )
    pairs = []
    for k in processed:
        frame_tracks = tracks.get(k, [])
        for a, b, overlap in match_boxes(
            [g[1] for g in gt[k]], [t.box for t in frame_tracks], IOU
        ):
            pairs.append((k, gt[k][a][0], frame_tracks[b].track, overlap))
    identity = {(k, track): c for k, c, track, _ in pairs}
    track_of = {(k, c): track for k, c, track, _ in pairs}
    visible = Counter(c for k in processed for c, _, _ in gt[k])
    coverage = identity_coverage(visible, [(k, c, t) for k, c, t, _ in pairs])
    lifespans = track_lifespans(
        (t.track, t.timestamp) for k in processed for t in tracks.get(k, [])
    )
    spans_seconds = np.array(list(lifespans.values()))
    reported_total = sum(len(reported[k]) for k in processed)
    entering = sum(
        len(match_boxes(reported[k], [t.box for t in tracks.get(k, [])], IOU))
        for k in processed
    )
    longest_run: dict[int, float] = defaultdict(float)
    tracks_per_player: dict[int, set] = defaultdict(set)
    for c in visible:
        current, previous = 0, None
        for k in processed:
            track = track_of.get((k, c))
            if track is not None:
                tracks_per_player[c].add(track)
            current = (
                current + 1
                if track is not None and track == previous
                else int(track is not None)
            )
            previous = track
            longest_run[c] = max(longest_run[c], (current - 1) * step_seconds)
    summary = {
        "iou_metrics": tracking_iou,
        "ground_truth_identities": len(visible),
        "predicted_track_ids": len(lifespans),
        "total_track_observations": sum(len(tracks.get(k, [])) for k in processed),
        "track_duration_seconds": {
            "mean": float(spans_seconds.mean()),
            "median": float(np.median(spans_seconds)),
            "p25": float(np.percentile(spans_seconds, 25)),
            "p75": float(np.percentile(spans_seconds, 75)),
            "p90": float(np.percentile(spans_seconds, 90)),
            "max": float(spans_seconds.max()),
        },
        "tracks_shorter_than_percent": {
            f"{limit:g}s": float(100 * np.mean(spans_seconds < limit))
            for limit in (2.0, 5.0, 15.0)
        },
        "identity_coverage": coverage_summary(coverage),
        "detections_entering_tracks_percent": 100 * entering / max(1, reported_total),
        "association": f"one-to-one IoU >= {IOU:g} between ground-truth and track "
        "boxes on every processed frame; several tracks may cover one player; "
        "no stitching",
    }
    return {
        "summary": summary,
        "pairs": pairs,
        "identity": identity,
        "track_of": track_of,
        "visible": visible,
        "coverage": coverage,
        "lifespans": lifespans,
        "longest_run": longest_run,
        "tracks_per_player": tracks_per_player,
        "reported_total": reported_total,
    }


BREAK_NAMES = {
    "A": "detection absent beyond tracker memory",
    "B": "usable detection present but association failed (new track)",
    "C": "short detection gap within tracker memory (new track)",
    "D": "handover to another existing Track ID",
    "E": "identity swap with a nearby player",
    "F": "other (player not annotated during the gap)",
}


def break_section(
    gt: dict,
    detections,
    tracks,
    processed: list[int],
    stride: int,
    pairs: list,
    visible: Counter,
    memory: int,
    low_threshold: float,
    camera_y: float,
) -> tuple[dict, list[dict]]:
    """Phase V: each change of a player's matched track, classified with the
    precedence E > D > F > A > C > B (``memory``: tracker memory in updates;
    a usable detection is stored at ``low_threshold`` or above)."""
    step_seconds = stride / CAPTURE_FPS
    spans: dict[int, tuple[int, int]] = {}
    for k in processed:
        for t in tracks.get(k, []):
            spans[t.track] = (spans.get(t.track, (k, k))[0], k)
    transitions = identity_transitions(
        [(k, c, t) for k, c, t, _ in pairs], spans, stride, memory * stride
    )
    usable, usable_loose = set(), set()
    for k in processed:
        stored = [b for b, c in detections.get(k, []) if c >= low_threshold]
        for found, threshold in ((usable, IOU), (usable_loose, LOOSE_IOU)):
            found.update(
                (k, gt[k][a][0])
                for a, _, _ in match_boxes([g[1] for g in gt[k]], stored, threshold)
            )
    position_of = {(k, c): p for k in processed for c, _, p in gt[k]}
    matches_of_track: dict[int, list] = defaultdict(list)
    for k, c, track, _ in pairs:
        matches_of_track[track].append((k, c))
    breaks = []
    for item in transitions:
        gap = range(item.previous_frame + stride, item.frame, stride)
        present = [(f, item.reference_id) in usable for f in gap]
        annotated = all((f, item.reference_id) in position_of for f in gap)
        absence = longest_absence(present)
        earlier = [
            (f, c)
            for f, c in matches_of_track[item.track]
            if item.frame - memory * stride <= f < item.frame
        ]
        separation = None
        if earlier and earlier[-1][1] != item.reference_id:
            f, other = earlier[-1]
            here, there = (
                position_of.get((f, item.reference_id)),
                position_of.get((f, other)),
            )
            if here and there:
                separation = math.dist(here, there)
        if separation is not None and separation <= NEARBY_METRES:
            category = "E"
        elif not item.new_track:
            category = "D"
        elif not annotated:
            category = "F"
        elif absence > memory:
            category = "A"
        elif absence:
            category = "C"
        else:
            category = "B"
        loose = longest_absence([(f, item.reference_id) in usable_loose for f in gap])
        breaks.append(
            {
                "category": category,
                "category_iou_0_3": category
                if category in ("D", "E", "F")
                else "A"
                if loose > memory
                else "C"
                if loose
                else "B",
                "detections_present_iou_0_3": loose == 0 and annotated,
                "player": item.reference_id,
                "frame": item.frame,
                "gap_seconds": (item.frame - item.previous_frame) / CAPTURE_FPS,
                "timing": item.timing,
                "new_track": item.new_track,
                "detections_present_throughout": absence == 0 and annotated,
                "longest_detection_absence_updates": absence,
                "region": region_of(
                    position_of[(item.frame, item.reference_id)], camera_y
                ),
                "swap_partner_distance_m": separation,
                # Where the new track came from: its most recent earlier match.
                "new_track_origin": "never_matched"
                if not (
                    history := [
                        c for f, c in matches_of_track[item.track] if f < item.frame
                    ]
                )
                else "same_player"
                if history[-1] == item.reference_id
                else "other_player"
                if team_of(history[-1]) == team_of(item.reference_id)
                else "opponent",
                "previous_track_continued": item.previous_track_continued,
            }
        )
    counts = Counter(b["category"] for b in breaks)
    summary = {
        "breaks": len(breaks),
        "per_player": summarize(
            Counter(b["player"] for b in breaks)[c] for c in visible
        ),
        "categories": {
            key: {
                "name": BREAK_NAMES[key],
                "count": counts[key],
                "percent": 100 * counts[key] / len(breaks) if breaks else None,
            }
            for key in BREAK_NAMES
        },
        "detections_present_throughout_percent": 100
        * sum(b["detections_present_throughout"] for b in breaks)
        / max(1, len(breaks)),
        "by_category": {
            key: {
                "detections_present_throughout": sum(
                    b["detections_present_throughout"] for b in own
                ),
                "new_track_origin": dict(Counter(b["new_track_origin"] for b in own)),
                "detections_present_by_origin": dict(
                    Counter(
                        b["new_track_origin"]
                        for b in own
                        if b["detections_present_throughout"]
                    )
                ),
                "previous_track_continued": sum(
                    b["previous_track_continued"] for b in own
                ),
                "timing": dict(Counter(b["timing"] for b in own)),
            }
            for key in BREAK_NAMES
            if (own := [b for b in breaks if b["category"] == key])
        },
        "by_region": {
            area: dict(Counter(b["category"] for b in breaks if b["region"] == area))
            for area in ("near", "middle", "far")
        },
        # Sensitivity only: a detection counts as usable from IoU 0.3 (slightly
        # misaligned boxes on 15 px players that ByteTrack could still associate).
        "sensitivity_usable_detection_iou_0_3": {
            "detections_present_throughout": sum(
                b["detections_present_iou_0_3"] for b in breaks
            ),
            "categories": dict(Counter(b["category_iou_0_3"] for b in breaks)),
        },
        "transition_summary": transition_summary(transitions, visible, CAPTURE_FPS),
        "rules": {
            "usable_detection": f"stored detection >= TRACK_LOW_THRESH "
            f"({low_threshold:g}) with IoU >= {IOU:g} to the player's box",
            "tracker_memory": f"{memory} updates ({memory * step_seconds:g} s)",
            "E": f"the new track's last match within the tracker memory was "
            f"another player within {NEARBY_METRES:g} m",
            "D": "the new track existed before the previous matched frame",
            "A_C_B": "new track: longest run of processed frames without a usable "
            "detection > memory (A), > 0 (C), none (B)",
            "precedence": "E > D > F > A > C > B",
        },
    }
    return summary, breaks


def run_sprints(windows: list[MovementWindow], settings: Settings):
    """Production sustained-peak and sprint rule (``run_metrics``) on one run."""
    production = [
        Window(
            w.track_id,
            w.start_frame,
            w.end_frame,
            w.start_time,
            w.end_time,
            w.dt,
            w.distance,
        )
        for w in windows
    ]
    return run_metrics(windows[0].track_id, production, settings)


def series_events(
    series: dict[int, Series], to_wide, settings: Settings, minimum: float
) -> tuple[list[dict], dict[int, list[float]]]:
    """Sprint events and run peaks of reference series (sample times mapped to
    capture time by ``to_wide``), with the production windows and rule."""
    events, peaks = [], defaultdict(list)
    for code, (times, points) in sorted(series.items()):
        for windows in movement_windows(code, times, points, minimum):
            metrics = run_sprints(windows, settings)
            if metrics.peak is not None:
                peaks[code].append(metrics.peak)
            for event in metrics.sprints:
                start = float(to_wide(times[event.start_frame]))
                end = float(to_wide(times[event.end_frame]))
                events.append(
                    {
                        "player": code,
                        "first_frame": round((start - WINDOW[0]) * CAPTURE_FPS),
                        "last_frame": round((end - WINDOW[0]) * CAPTURE_FPS),
                        "capture_start_s": start,
                        "capture_end_s": end,
                        "duration_s": event.duration_seconds,
                        "max_sustained_speed_mps": event.max_speed_mps,
                    }
                )
    return events, peaks


def evaluate(args) -> int:
    clock = begin()
    gate = json.loads((OUTPUT / "sync_gate.json").read_text(encoding="utf-8"))
    if not gate["gate"]["passed"]:
        raise SystemExit("The synchronization gate has not passed")
    run = json.loads((RUN / "run.json").read_text(encoding="utf-8"))
    settings = detector_settings(RUN / "storage")
    for key, value in run["settings"].items():
        if key != "yolo_model" and getattr(settings, key) != value:
            raise SystemExit(f"Setting {key} differs from the run")
    model = TimeModel(
        gate["time_model"]["wide_offset_at_300_s"],
        gate["time_model"]["wide_drift_s_per_s"],
        gate["time_model"]["gnss_offset_s"],
    )
    geometry = Geometry()
    boxes, _ = load_wide(geometry)
    drone_labels = [int(key[:4]) for key in gate["drone_clips_used"]]
    drone = merge(load_drone(geometry), drone_labels)
    gnss = load_gnss(geometry)
    out = load_outputs(run)
    stride = settings.detection_frame_stride
    total = len(WIDE_LABELS) * CLIP_FRAMES
    processed = list(range(0, total, stride))
    step_seconds = stride / CAPTURE_FPS
    gt, camera_y, codes = ground_truth(geometry, boxes, processed)
    identities = sorted(codes)

    def region(point) -> str:
        return region_of(point, camera_y)

    # Phase T: detection at IoU 0.5 (Phase 15 metric code).
    section = detection_section(
        gt, out.detections, processed, settings.yolo_confidence, camera_y, run["video"]
    )
    detection, reported = section["metrics"], section["reported"]
    detection_strata = section["recall_by_stratum"]
    # Phases U and V: tracking, identity coverage and identity breaks.
    tracked = tracking_section(
        gt, out.detections, out.tracks, processed, stride, reported, run["video"]
    )
    tracking, pairs = tracked["summary"], tracked["pairs"]
    identity, track_of = tracked["identity"], tracked["track_of"]
    visible, coverage = tracked["visible"], tracked["coverage"]
    lifespans, longest_run = tracked["lifespans"], tracked["longest_run"]
    tracks_per_player = tracked["tracks_per_player"]
    reported_total = tracked["reported_total"]
    identity_breaks, breaks = break_section(
        gt,
        out.detections,
        out.tracks,
        processed,
        stride,
        pairs,
        visible,
        run["tracking"]["summary"]["track_buffer_updates"],
        settings.track_low_thresh,
        camera_y,
    )
    names = BREAK_NAMES

    # Phase W: position against the drone (consistent drone clips only).
    t_wide = WINDOW[0] + np.array(processed) / CAPTURE_FPS
    index_of = {k: n for n, k in enumerate(processed)}
    drone_at = {
        codes[i]: interpolate_series(*drone[i], model.drone(t_wide), MAX_GAP)
        for i in identities
        if i in drone
    }
    eligible = Counter()
    observations = []
    for k in processed:
        n = index_of[k]
        for c, _, point in gt[k]:
            truth = drone_at.get(c, np.full((len(processed), 2), np.nan))[n]
            if not np.isfinite(truth).all():
                continue
            eligible[c] += 1
            track = track_of.get((k, c))
            raw = out.coordinates.get((k, track)) if track is not None else None
            if raw is None:
                continue
            observations.append(
                {
                    "frame": k,
                    "player": c,
                    "track": track,
                    "raw": raw,
                    "clean": out.clean.get((k, track)),
                    "drone": (float(truth[0]), float(truth[1])),
                    "ground_truth_foot": point,
                }
            )

    def position_block(items) -> dict:
        raw = np.array([o["raw"] for o in items])
        truth = np.array([o["drone"] for o in items])
        floor = np.array([o["ground_truth_foot"] for o in items])
        cleaned = [o for o in items if o["clean"] is not None]
        return {
            "matched_observations": len(items),
            "error_m": stats(np.hypot(*(raw - truth).T)),
            "x_bias_m": float(np.mean(raw[:, 0] - truth[:, 0])),
            "y_bias_m": float(np.mean(raw[:, 1] - truth[:, 1])),
            "cleaned_error_m": stats(
                np.hypot(
                    *(
                        np.array([o["clean"] for o in cleaned])
                        - np.array([o["drone"] for o in cleaned])
                    ).T
                )
            )
            if cleaned
            else {"count": 0},
            "annotation_and_calibration_floor_m": stats(np.hypot(*(floor - truth).T)),
        }

    eligible_total = sum(eligible.values())
    position = {
        "reference": "drone box centres through the drone keypoints, at the "
        "time-model drone time; clip 0570_0600 excluded (inconsistent labels)",
        "eligible_observations": eligible_total,
        **position_block(observations),
        "matched_percent": 100 * len(observations) / max(1, eligible_total),
        "player_time_represented_s": len(observations) * step_seconds,
        "eligible_player_time_s": eligible_total * step_seconds,
        "by_region": {
            area: position_block(
                [o for o in observations if region(o["drone"]) == area]
            )
            for area in ("near", "middle", "far")
            if any(region(o["drone"]) == area for o in observations)
        },
    }

    # Phase X: GNSS position quality against the drone (not a FOOTLYTICS score).
    lag = round(1.0 / step_seconds)
    gnss_rows, gnss_errors, gnss_errors_raw = {}, [], []
    for i in identities:
        c = codes[i]
        times, _ = gnss["raw"][i]
        ticks = np.round((times - times[0]) / GNSS_STEP).astype(int)
        grid, regular = gnss["regular"][i]
        unique = len(np.unique(ticks))
        cleaned = reject_implausible(regular, GNSS_STEP, GNSS_MAX_SPEED)
        smooth_times, smooth = gnss["smooth"][i]
        both = np.isfinite(smooth).all(axis=1) & np.isfinite(regular).all(axis=1)
        g = interpolate_series(
            smooth_times, smooth, model.gnss(t_wide), GNSS_STEP * 1.5
        )
        g_raw = interpolate_series(grid, regular, model.gnss(t_wide), GNSS_STEP * 1.5)
        d = drone_at.get(c, np.full((len(processed), 2), np.nan))
        ok = np.isfinite(g).all(axis=1) & np.isfinite(d).all(axis=1)
        ok_raw = np.isfinite(g_raw).all(axis=1) & np.isfinite(d).all(axis=1)
        error = np.hypot(*(g[ok] - d[ok]).T)
        bias = (g[ok] - d[ok]).mean(axis=0) if ok.any() else np.array([np.nan, np.nan])
        corrected = np.hypot(*((g[ok] - d[ok]) - bias).T)
        moved_g, moved_d = g[lag:] - g[:-lag], d[lag:] - d[:-lag]
        moving = np.isfinite(moved_g).all(axis=1) & np.isfinite(moved_d).all(axis=1)
        displacement = np.hypot(*(moved_g[moving] - moved_d[moving]).T)
        gnss_errors.extend(error)
        gnss_errors_raw.extend(np.hypot(*(g_raw[ok_raw] - d[ok_raw]).T))
        median_error = float(np.median(error)) if error.size else math.inf
        median_displacement = (
            float(np.median(displacement)) if displacement.size else math.inf
        )
        gnss_rows[c] = {
            "player": label_of(c),
            "team": team_of(c),
            "gnss_unit": f"{i[0]}/{(int(i[1]) - 2) % 11}",
            "raw_samples": len(times),
            "duplicate_timestamps": len(times) - unique,
            "grid_samples": len(grid),
            "missing_grid_samples": len(grid) - unique,
            "interpolated_single_gaps": int(np.isfinite(regular).all(axis=1).sum())
            - unique,
            "unfilled_gap_samples": int((~np.isfinite(regular).all(axis=1)).sum()),
            "implausible_steps_removed": int(np.isfinite(regular).all(axis=1).sum())
            - int(np.isfinite(cleaned).all(axis=1).sum()),
            "smoothing_shift_rms_m": float(
                np.sqrt(np.mean(np.sum((smooth[both] - regular[both]) ** 2, axis=1)))
            ),
            "compared_samples": int(ok.sum()),
            "median_error_m": median_error,
            "mean_error_m": float(error.mean()) if error.size else None,
            "rmse_m": float(np.sqrt(np.mean(error**2))) if error.size else None,
            "p90_error_m": float(np.percentile(error, 90)) if error.size else None,
            "bias_x_m": float(bias[0]),
            "bias_y_m": float(bias[1]),
            "bias_corrected_rmse_m": float(np.sqrt(np.mean(corrected**2)))
            if corrected.size
            else None,
            "median_1s_displacement_error_m": median_displacement,
            "movement_reference_eligible": median_error
            <= GNSS_RULE["max_median_position_m"]
            and median_displacement <= GNSS_RULE["max_median_displacement_1s_m"],
        }
    usable_gnss = {
        c for c, row in gnss_rows.items() if row["movement_reference_eligible"]
    }
    gnss_quality = {
        "processed_gnss_vs_drone_m": stats(gnss_errors),
        "unsmoothed_gnss_vs_drone_m": stats(gnss_errors_raw),
        "players_eligible_as_movement_reference": len(usable_gnss),
        "ineligible_players": sorted(
            label_of(c) for c in gnss_rows if c not in usable_gnss
        ),
        "rule": GNSS_RULE,
        "note": "GNSS against drone positions at matched player times; this "
        "measures the GNSS reference, not FOOTLYTICS",
    }

    # Phases Z-AB: movement over identity-matched continuous segments.
    gnss_series = {
        codes[i]: gnss["smooth"][i] for i in identities if codes[i] in usable_gnss
    }
    drone_series = {codes[i]: drone[i] for i in identities if i in drone}

    def displacement_fn(series, to_source, max_gap):
        def distance(c: int, start: int, end: int) -> float | None:
            if c not in series:
                return None
            query = to_source(WINDOW[0] + np.array([start, end]) / CAPTURE_FPS)
            points = interpolate_series(*series[c], query, max_gap)
            if not np.isfinite(points).all():
                return None
            return float(np.hypot(*(points[1] - points[0])))

        return distance

    runs = matched_runs(out.windows, identity)
    comparisons = compare_runs(
        runs, displacement_fn(gnss_series, model.gnss, GNSS_STEP * 1.5), settings
    )
    drone_kpis = {
        (c.track_id, c.first_frame): c
        for c in compare_runs(
            runs, displacement_fn(drone_series, model.drone, MAX_GAP), settings
        )
    }
    segments = []
    for c in comparisons:
        p, g = c.predicted, c.reference
        d = drone_kpis.get((c.track_id, c.first_frame))
        segments.append(
            {
                "track_id": c.track_id,
                "player": label_of(c.reference_id),
                "first_frame": c.first_frame,
                "last_frame": c.last_frame,
                "capture_start_s": WINDOW[0] + c.first_frame / CAPTURE_FPS,
                "duration_s": p.duration,
                "footlytics_distance_m": p.distance,
                "gnss_distance_m": g.distance,
                "signed_error_m": p.distance - g.distance,
                "absolute_error_m": abs(p.distance - g.distance),
                "percent_error": 100 * (p.distance - g.distance) / g.distance
                if g.distance >= MIN_PERCENT_REFERENCE_M
                else None,
                "footlytics_average_speed_mps": p.average_speed,
                "gnss_average_speed_mps": g.average_speed,
                "footlytics_peak_1s_mps": p.peak_speed,
                "gnss_peak_1s_mps": g.peak_speed,
                "drone_distance_m": d.reference.distance if d else None,
                "drone_average_speed_mps": d.reference.average_speed if d else None,
                "drone_peak_1s_mps": d.reference.peak_speed if d else None,
                "footlytics_sprints": len(p.sprints),
                "gnss_sprints": len(g.sprints),
            }
        )
    reference_seconds = sum(visible[c] for c in usable_gnss) * step_seconds

    def movement_block(items) -> dict:
        if not items:
            return {"segments": 0}
        seconds = sum(s["duration_s"] for s in items)
        percent = [s["percent_error"] for s in items if s["percent_error"] is not None]
        predicted = sum(s["footlytics_distance_m"] for s in items)
        reference = sum(s["gnss_distance_m"] for s in items)
        return {
            "segments": len(items),
            "seconds": seconds,
            "players": len({s["player"] for s in items}),
            "player_time_coverage_percent": 100 * seconds / reference_seconds,
            "distance": {
                "footlytics_m": predicted,
                "gnss_m": reference,
                "pooled_percent_error": 100 * (predicted - reference) / reference,
                "segments_with_percent_error": len(percent),
                "median_percent_error": float(np.median(percent)) if percent else None,
                "mean_percent_error": float(np.mean(percent)) if percent else None,
                "median_absolute_error_m": float(
                    np.median([s["absolute_error_m"] for s in items])
                ),
                "mean_absolute_error_m": float(
                    np.mean([s["absolute_error_m"] for s in items])
                ),
                "bias_m": float(np.mean([s["signed_error_m"] for s in items])),
            },
            "average_speed_mps": signed(
                s["footlytics_average_speed_mps"] - s["gnss_average_speed_mps"]
                for s in items
                if s["gnss_average_speed_mps"] is not None
                and s["footlytics_average_speed_mps"] is not None
            ),
        }

    peak_items = [
        s
        for s in segments
        if s["footlytics_peak_1s_mps"] is not None and s["gnss_peak_1s_mps"] is not None
    ]
    with_drone = [s for s in segments if s["drone_distance_m"] is not None]
    drone_peaks = [
        s
        for s in with_drone
        if s["drone_peak_1s_mps"] is not None and s["gnss_peak_1s_mps"] is not None
    ]
    reference_peak = signed(
        s["gnss_peak_1s_mps"] - s["drone_peak_1s_mps"] for s in drone_peaks
    )
    peak = {
        "eligible_segments": len(peak_items),
        "eligible_seconds": sum(s["duration_s"] for s in peak_items),
        "players": len({s["player"] for s in peak_items}),
        "error_mps": signed(
            s["footlytics_peak_1s_mps"] - s["gnss_peak_1s_mps"] for s in peak_items
        ),
        "reference_gnss_minus_drone_mps": reference_peak,
    }
    peak["exploratory"] = bool(
        len(peak_items) < EXPLORATORY["min_peak_segments"]
        or reference_peak.get("mae", math.inf)
        >= EXPLORATORY["max_reference_peak_mae_mps"]
    )
    movement = {
        "all_segments": movement_block(segments),
        "segments_at_least_5s": movement_block(
            [s for s in segments if s["duration_s"] >= 5.0]
        ),
        "matched_runs_before_reference_filter": len(runs),
        "reference_uncertainty_gnss_vs_drone": {
            "segments": len(with_drone),
            "distance_pooled_percent": 100
            * (
                sum(s["gnss_distance_m"] for s in with_drone)
                - sum(s["drone_distance_m"] for s in with_drone)
            )
            / max(1e-9, sum(s["drone_distance_m"] for s in with_drone)),
            "average_speed_mps": signed(
                s["gnss_average_speed_mps"] - s["drone_average_speed_mps"]
                for s in with_drone
                if s["drone_average_speed_mps"] is not None
            ),
            "footlytics_vs_drone_distance_pooled_percent": 100
            * (
                sum(s["footlytics_distance_m"] for s in with_drone)
                - sum(s["drone_distance_m"] for s in with_drone)
            )
            / max(1e-9, sum(s["drone_distance_m"] for s in with_drone)),
        },
        "peak_1s": peak,
        "reference_player_seconds": reference_seconds,
        "terminology": "distance over matched observed segment (never a full-match "
        "player distance)",
    }

    # Phase AC: sprints with the production rule on processed GNSS.
    tolerance = round(SPRINT_TOLERANCE_S * CAPTURE_FPS)
    reference_events, gnss_peaks = series_events(
        gnss_series,
        model.wide_from_gnss,
        settings,
        settings.player_speed_window_seconds,
    )
    predicted_events = []
    for row in out.sprints:
        start, end = int(row["start_frame"]), int(row["end_frame"])
        player = event_identity(int(row["track_id"]), start, end, identity, processed)
        predicted_events.append(
            {
                "track_id": int(row["track_id"]),
                "player": player,
                "first_frame": start,
                "last_frame": end,
                "duration_s": float(row["duration_seconds"]),
                "max_sustained_speed_mps": float(row["max_speed_mps"]),
            }
        )
    scored = [
        e for e in predicted_events if e["player"] is None or e["player"] in usable_gnss
    ]
    sprint_pairs = pair_events(
        [(e["player"], e["first_frame"], e["last_frame"]) for e in scored],
        [(e["player"], e["first_frame"], e["last_frame"]) for e in reference_events],
        tolerance,
    )
    full_window = match_events_with_tolerance(
        [(e["player"], e["first_frame"], e["last_frame"]) for e in scored],
        [(e["player"], e["first_frame"], e["last_frame"]) for e in reference_events],
        tolerance,
    )
    within = match_events_with_tolerance(
        [(c.reference_id, *e) for c in comparisons for e in c.predicted.sprints],
        [(c.reference_id, *e) for c in comparisons for e in c.reference.sprints],
        tolerance,
    )
    # Reference uncertainty: the same rule on drone positions where both exist.
    drone_window = (
        model.wide_from_drone(min(drone_labels)),
        model.wide_from_drone(max(drone_labels) + 30),
    )
    drone_events, _ = series_events(
        {c: s for c, s in drone_series.items() if c in usable_gnss},
        model.wide_from_drone,
        settings,
        settings.player_speed_window_seconds,
    )

    def inside(event) -> bool:
        return drone_window[0] + 1 <= event["capture_start_s"] <= drone_window[1] - 1

    agreement = match_events_with_tolerance(
        [
            (e["player"], e["first_frame"], e["last_frame"])
            for e in reference_events
            if inside(e)
        ],
        [
            (e["player"], e["first_frame"], e["last_frame"])
            for e in drone_events
            if inside(e)
        ],
        tolerance,
    )
    threshold = settings.player_sprint_speed_threshold_mps
    near = [
        e
        for e in reference_events
        if e["max_sustained_speed_mps"] < threshold + NEAR_THRESHOLD_MPS
    ]
    near_miss = sum(
        threshold - NEAR_THRESHOLD_MPS <= value < threshold
        for values in gnss_peaks.values()
        for value in values
    )
    exploratory = bool(
        len(reference_events) < EXPLORATORY["min_reference_sprints"]
        or (agreement["f1"] or 0) < EXPLORATORY["min_reference_sprint_agreement_f1"]
    )
    sprints = {
        "rule": f"production run_metrics: mean speed >= {threshold:g} m/s over spans "
        f">= {settings.player_peak_speed_window_seconds:g} s, trimmed, lasting >= "
        f"{settings.player_sprint_min_duration_seconds:g} s; windows >= "
        f"{settings.player_speed_window_seconds:g} s",
        "matching": f"same player, intervals overlapping after widening each "
        f"reference event by {SPRINT_TOLERANCE_S:g} s; one-to-one, larger "
        "overlaps first; unassigned predicted events are false positives",
        "full_window": full_window,
        "within_matched_segments": within,
        "predicted_events_total": len(predicted_events),
        "predicted_events_unassigned": sum(
            e["player"] is None for e in predicted_events
        ),
        "predicted_events_excluded_ineligible_gnss": len(predicted_events)
        - len(scored),
        "reference_events_near_threshold": len(near),
        "reference_runs_peaking_just_below_threshold": int(near_miss),
        "reference_gnss_vs_drone_agreement": agreement,
        "exploratory": exploratory,
    }
    matched_predicted = {i for i, _ in sprint_pairs}
    matched_reference = {j for _, j in sprint_pairs}

    def during(first: int, last: int) -> list[int]:
        return [k for k in processed if first <= k <= last]

    def votes(track: int, first: int, last: int) -> str:
        """Ground-truth identities the track matched over the event (diagnostic)."""
        counts = Counter(identity.get((k, track)) for k in during(first, last))
        return ";".join(
            f"{label_of(c) if c is not None else 'unmatched'}:{n}"
            for c, n in counts.most_common()
        )

    def observed(player: int, first: int, last: int) -> str:
        """Share of the reference event any track represented, and by which."""
        frames = during(first, last)
        tracks = Counter(track_of.get((k, player)) for k in frames)
        covered = sum(n for t, n in tracks.items() if t is not None)
        names = ",".join(str(t) for t in tracks if t is not None)
        share = f"{100 * covered / max(1, len(frames)):.0f}%"
        return f"{share} by tracks {names}" if names else f"{share} (no track)"

    sprint_rows = [
        {
            "source": "gnss_reference",
            "player": label_of(e["player"]),
            "track_id": None,
            "first_frame": e["first_frame"],
            "last_frame": e["last_frame"],
            "capture_start_s": WINDOW[0] + e["first_frame"] / CAPTURE_FPS,
            "duration_s": e["duration_s"],
            "max_sustained_speed_mps": e["max_sustained_speed_mps"],
            "near_threshold": e["max_sustained_speed_mps"]
            < threshold + NEAR_THRESHOLD_MPS,
            "matched": index in matched_reference,
            "footlytics_view": observed(e["player"], e["first_frame"], e["last_frame"]),
        }
        for index, e in enumerate(reference_events)
    ] + [
        {
            "source": "footlytics",
            "player": label_of(e["player"]) if e["player"] is not None else None,
            "track_id": e["track_id"],
            "first_frame": e["first_frame"],
            "last_frame": e["last_frame"],
            "capture_start_s": WINDOW[0] + e["first_frame"] / CAPTURE_FPS,
            "duration_s": e["duration_s"],
            "max_sustained_speed_mps": e["max_sustained_speed_mps"],
            "near_threshold": e["max_sustained_speed_mps"]
            < threshold + NEAR_THRESHOLD_MPS,
            "matched": scored.index(e) in matched_predicted if e in scored else None,
            "footlytics_view": votes(e["track_id"], e["first_frame"], e["last_frame"]),
        }
        for e in predicted_events
    ]

    # Phase AD: per-player KPI eligibility.
    positions_by_player = Counter(o["player"] for o in observations)
    by_player_segments: dict[str, list] = defaultdict(list)
    for s in segments:
        by_player_segments[s["player"]].append(s)
    eligibility_rows = []
    for item in coverage:
        c = item.reference_id
        own = by_player_segments.get(label_of(c), [])
        seconds = sum(s["duration_s"] for s in own)
        long_segments = [s for s in own if s["duration_s"] >= 1.0]
        reference_ok = c in usable_gnss
        eligibility_rows.append(
            {
                "player": label_of(c),
                "team": team_of(c),
                "predicted_track_ids": len(tracks_per_player[c]),
                "fragment_count": item.fragments,
                "best_track_coverage_percent": 100 * item.best_track_share,
                "all_track_coverage_percent": 100 * item.matched_share,
                "longest_single_track_run_s": longest_run[c],
                "position_samples": positions_by_player[c],
                "movement_seconds": seconds,
                "gnss_reference_eligible": reference_ok,
                "position_comparable": positions_by_player[c]
                >= ELIGIBILITY["position_samples"],
                "distance_comparable": reference_ok
                and seconds >= ELIGIBILITY["movement_seconds"],
                "average_speed_comparable": reference_ok
                and seconds >= ELIGIBILITY["movement_seconds"],
                "peak_comparable": reference_ok
                and len(long_segments) >= ELIGIBILITY["peak_segments_of_1s"],
                "sprint_comparable": reference_ok
                and sum(s["duration_s"] for s in long_segments)
                >= ELIGIBILITY["sprint_window_share"] * (WINDOW[1] - WINDOW[0]),
                "window_kpi_defensible": item.best_track_share
                >= ELIGIBILITY["window_kpi_best_track_share"],
            }
        )
    eligibility = {
        key: sum(bool(r[key]) for r in eligibility_rows)
        for key in (
            "position_comparable",
            "distance_comparable",
            "average_speed_comparable",
            "peak_comparable",
            "sprint_comparable",
            "window_kpi_defensible",
        )
    }

    # Result files (small, derived; raw data stays in ignored folders).
    coverage_rows = [
        {
            "player": label_of(item.reference_id),
            "team": team_of(item.reference_id),
            "visible_processed_frames": item.visible_frames,
            "matched_processed_frames": item.matched_frames,
            "all_track_coverage_percent": 100 * item.matched_share,
            "best_track_coverage_percent": 100 * item.best_track_share,
            "fragments": item.fragments,
            "best_track_id": item.best_track,
            "best_track_observed_seconds": lifespans.get(item.best_track)
            if item.best_track is not None
            else None,
            "longest_single_track_run_s": longest_run[item.reference_id],
            "identity_breaks": sum(b["player"] == item.reference_id for b in breaks),
            **{
                f"breaks_{key}": sum(
                    b["player"] == item.reference_id and b["category"] == key
                    for b in breaks
                )
                for key in names
            },
        }
        for item in coverage
    ]
    position_rows = []
    for c in sorted(visible):
        own = [o for o in observations if o["player"] == c]
        if not own:
            position_rows.append(
                {"player": label_of(c), "eligible": eligible[c], "matched": 0}
            )
            continue
        block = position_block(own)
        position_rows.append(
            {
                "player": label_of(c),
                "eligible": eligible[c],
                "matched": len(own),
                "matched_percent": 100 * len(own) / max(1, eligible[c]),
                "median_error_m": block["error_m"]["median"],
                "mean_error_m": block["error_m"]["mean"],
                "rmse_m": block["error_m"]["rmse"],
                "p90_error_m": block["error_m"]["p90"],
                "max_error_m": block["error_m"]["max"],
                "x_bias_m": block["x_bias_m"],
                "y_bias_m": block["y_bias_m"],
                "floor_median_m": block["annotation_and_calibration_floor_m"]["median"],
            }
        )
    for row in position_rows:
        for key in (
            "matched_percent",
            "median_error_m",
            "mean_error_m",
            "rmse_m",
            "p90_error_m",
            "max_error_m",
            "x_bias_m",
            "y_bias_m",
            "floor_median_m",
        ):
            row.setdefault(key, None)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    write_table(OUTPUT / "identity_coverage.csv", coverage_rows)
    write_table(OUTPUT / "position_errors.csv", position_rows)
    write_table(OUTPUT / "gnss_quality.csv", [gnss_rows[c] for c in sorted(gnss_rows)])
    if segments:
        write_table(OUTPUT / "movement_segments.csv", segments)
    if sprint_rows:
        write_table(OUTPUT / "sprint_events.csv", sprint_rows)
    write_table(OUTPUT / "player_kpi_eligibility.csv", eligibility_rows)
    detection_metrics = {
        "frames": len(processed),
        "frame_stride": stride,
        "iou_threshold": IOU,
        "reported_confidence": settings.yolo_confidence,
        "ground_truth_boxes": sum(len(gt[k]) for k in processed),
        "reported_predictions": reported_total,
        "stored_predictions_incl_candidates": sum(
            len(out.detections.get(k, [])) for k in processed
        ),
        "metrics": detection,
        "recall_by_stratum": detection_strata,
        "height_bins_px": {name: [low, high] for name, low, high in HEIGHT_BINS},
        "regions": f"thirds of the pitch width from the camera-side touchline "
        f"(y = {camera_y:g} m), ground-truth foot through the official calibration",
    }
    (OUTPUT / "detection_metrics.json").write_text(
        json.dumps(detection_metrics, indent=1, default=float) + "\n", encoding="utf-8"
    )
    timings: dict = {}
    stage(timings, "evaluation", *clock)
    summary = {
        "generated_at": datetime.now(UTC).isoformat(),
        "window_capture_seconds": list(WINDOW),
        "processed_frames": len(processed),
        "detection": {
            k: detection_metrics[k]
            for k in ("ground_truth_boxes", "reported_predictions", "recall_by_stratum")
        }
        | {
            k: detection[k]
            for k in ("tp", "fp", "fn", "precision", "recall", "f1", "ap50")
        },
        "tracking": tracking,
        "identity_breaks": identity_breaks,
        "position_vs_drone": position,
        "gnss_position_quality": gnss_quality,
        "movement_vs_gnss": movement,
        "sprints": sprints,
        "eligibility_counts": eligibility,
        "eligibility_rules": ELIGIBILITY,
        "runtime": {
            "run": run["timings"],
            "run_total_seconds": run["total_seconds"],
            "run_peak_rss_mb": run["peak_rss_mb"],
            "evaluation": timings["evaluation"],
            "evaluation_peak_rss_mb": usage()[1],
        },
    }
    (OUTPUT / "summary.json").write_text(
        json.dumps(summary, indent=1, default=float) + "\n", encoding="utf-8"
    )
    write_records(run, gate)
    print(json.dumps(summary, indent=1, default=float)[:20000])
    return 0


def relative(value):
    """Repository-relative copies of recorded paths (no local folder names)."""
    if isinstance(value, str):
        return value.replace(str(ROOT) + "/", "").replace(str(ROOT), ".")
    if isinstance(value, list):
        return [relative(v) for v in value]
    if isinstance(value, dict):
        return {k: relative(v) for k, v in value.items()}
    return value


def capture_span(remote: str) -> list[float] | None:
    """Capture seconds covered by a downloaded clip file (wide labels are
    25 fps cuts of 30 fps footage)."""
    parts = Path(remote).stem.split("_")
    if len(parts) < 4 or not parts[-1].isdigit():
        return None
    start, end = int(parts[-2]), int(parts[-1])
    if remote.startswith("wide_view/"):
        return [wide_time(start, 1), wide_time(end, 1)]
    return [float(start), float(end)]


def write_records(run: dict, gate: dict) -> None:
    """dataset_manifest.json and processing_config.json (small, no raw data)."""
    download = json.loads((DATA / "download_manifest.json").read_text(encoding="utf-8"))
    used = {wide_paths(label)[i].name for label in WIDE_LABELS for i in (0, 1)}
    used |= {drone_path(label).name for label in REFERENCE_LABELS}
    used |= {gnss_path(label).name for label in REFERENCE_LABELS}
    used |= {f"{kind}_keypoints.json" for kind in ("fisheye", "drone", "gnss")}
    excluded_drone = {
        f"D_20220220_1_{key}.csv"
        for key, value in gate["reference_clips"].items()
        if not value["drone_consistent"]
    }
    files = []
    for item in download["files"]:
        file_name = Path(item["remote_path"]).name
        files.append(
            {
                "remote_path": item["remote_path"],
                "bytes": item["bytes"],
                "sha256": item["sha256"],
                "category": item["category"],
                "capture_seconds": capture_span(item["remote_path"]),
                "used": file_name in used,
                "note": "identity labels inconsistent with the other clips; "
                "excluded from drone-based metrics"
                if file_name in excluded_drone
                else None
                if file_name in used
                else "capture 250-300 s (outside the window): downloaded under "
                "the 25 fps label assumption before the timing defect was measured",
            }
        )
    manifest = {
        "kaggle_dataset": download["kaggle_dataset"],
        "dataset_version": download["dataset_version"],
        "licence": download["licence"],
        "recording": download["recording"],
        "window_capture_seconds": list(WINDOW),
        "retrieved_at": download["retrieved_at"],
        "method": download["method"],
        "files": files,
        "files_downloaded": len(files),
        "bytes_downloaded": sum(f["bytes"] for f in files),
        "files_used": sum(f["used"] for f in files),
        "bytes_used": sum(f["bytes"] for f in files if f["used"]),
        "prefixes": "F_20200220_1 (wide view), D_20220220_1 (drone) and "
        "G_20200220_1 (GNSS) are one session: identical identities and formations "
        "after the timing correction (sync_gate.json)",
        "timing_defect": "wide-view clips are 750-frame cuts tagged 25 fps of 30 "
        "fps footage; capture 300-600 s is wide-view labels 0360-0720",
        "raw_data_location": "data/external/soccertrack_2022/ (git-ignored)",
    }
    (OUTPUT / "dataset_manifest.json").write_text(
        json.dumps(manifest, indent=1) + "\n", encoding="utf-8"
    )
    video = json.loads(VIDEO_RECORD.read_text(encoding="utf-8"))
    config = {
        "footlytics_settings": run["settings"],
        "overrides_of_live_defaults": run["overrides_of_live_defaults"],
        "fixed_in_code": {
            "fuse_score": True,
            "new_track_thresh": "TRACK_HIGH_THRESH",
            "track_buffer_updates": run["tracking"]["summary"]["track_buffer_updates"],
            "track_buffer_seconds": run["tracking"]["summary"]["track_buffer_seconds"],
        },
        "weights": run["weights"],
        "hardware": run["hardware"],
        "code_revision_at_run": run["code_revision"],
        "processing_video": relative(
            {
                "inputs": [
                    {
                        k: item[k]
                        for k in ("file", "sha256", "width", "height", "tagged_fps")
                    }
                    | {"frames": item["frames"]}
                    for item in video["inputs"]
                ],
                "command": video["command"],
                "output": video["output"],
                "scale_x": video["scale_x"],
                "scale_y": video["scale_y"],
                "timing": video["timing"],
                "frame_order_verification": {
                    k: v
                    for k, v in video["frame_order_verification"].items()
                    if k != "rows"
                },
            }
        ),
        "calibration": {
            key: run["calibration"][key]
            for key in ("homography_matrix", "roi_polygon", "method", "placeholders")
        }
        | {"keypoints": len(run["calibration"]["image_points"])},
        "time_model": {k: v for k, v in gate["time_model"].items() if k != "windows"},
        "drone_clips_used": gate["drone_clips_used"],
        "gnss_preprocessing": {
            "identity": "GNSS player p -> wide-view/drone player (p + 2) mod 11",
            "coordinates": "lat/lon -> local equirectangular metres around the mean "
            "keypoint -> least-squares homography from the 65 official GNSS keypoints",
            "regularisation": f"{GNSS_STEP:g} s grid; duplicate timestamps averaged; a "
            "single missing sample linearly interpolated; longer gaps left open",
            "implausible_steps": f"removed above {GNSS_MAX_SPEED:g} m/s (the "
            "production plausibility limit)",
            "smoothing": f"centred moving average over {GNSS_SMOOTHING_SAMPLES} "
            f"samples ({GNSS_SMOOTHING_SAMPLES * GNSS_STEP:g} s); fixed before any "
            "comparison",
        },
        "evaluation_rules": {
            "iou": IOU,
            "height_bins_px": {name: [low, high] for name, low, high in HEIGHT_BINS},
            "nearby_swap_metres": NEARBY_METRES,
            "gnss_movement_reference": GNSS_RULE,
            "percent_error_minimum_reference_m": MIN_PERCENT_REFERENCE_M,
            "sprint_tolerance_s": SPRINT_TOLERANCE_S,
            "near_threshold_mps": NEAR_THRESHOLD_MPS,
            "exploratory_if": EXPLORATORY,
            "eligibility": ELIGIBILITY,
            "fixed_before_results": True,
        },
    }
    (OUTPUT / "processing_config.json").write_text(
        json.dumps(config, indent=1, default=str) + "\n", encoding="utf-8"
    )


def write_gate(report: dict) -> None:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    (OUTPUT / "sync_gate.json").write_text(
        json.dumps(report, indent=1, default=float) + "\n", encoding="utf-8"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    steps = {
        "sync-gate": sync_gate,
        "prepare-video": prepare_video,
        "run": run_pipeline,
        "evaluate": evaluate,
    }
    parser.add_argument("step", choices=list(steps))
    args = parser.parse_args()
    return steps[args.step](args)


if __name__ == "__main__":
    raise SystemExit(main())
