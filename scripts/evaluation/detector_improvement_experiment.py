"""Detector-only experiment on the SoccerTrack 2022 development window.

YOLO11s against the YOLO11n baseline. Everything except the weights is the
selected configuration (2560 px, stride 2, reported confidence 0.25,
candidates from 0.10, pitch ROI) on the same processing video, calibration,
ground truth and evaluation code (scripts/evaluation/
soccertrack2022_validation.py). The YOLO11n baseline is the committed
validation run: it is read, never rerun. Capture 300-600 s is a development
window from now on, not held-out data.

Steps (in order):
    weights             yolo11s.pt through Ultralytics' own asset download into
                        isolated storage; size, SHA-256 and versions
    gate                the detector decision gate, written before any result
    benchmark           inference cost of both models on the same 60 frames,
                        one process per model and round, in rotating order
    detect              YOLO11s production detection of the five minutes
    evaluate-detection  identical detection metrics for both models, the
                        common-frame comparison and the gate decision
    track               only after a passed gate: the same tuned ByteTrack
                        on the YOLO11s detections
    evaluate-tracking   identical tracking, coverage and identity-break
                        metrics for both models

    python scripts/evaluation/detector_improvement_experiment.py weights
"""

import argparse
import csv
import inspect
import json
import os
import platform
import statistics
import subprocess
import sys
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import soccertrack2022_validation as validation  # noqa: E402

from app.core.config import Settings  # noqa: E402
from app.cv.detector import YoloPlayerDetector  # noqa: E402
from app.schemas.detection import DetectionSummary  # noqa: E402

WORK = ROOT / "storage/evaluation/detector-improvement"
OUTPUT = ROOT / "docs/detector_improvement"
CANDIDATE_WEIGHTS = WORK / "models/yolo11s.pt"
CANDIDATE_RUN = WORK / "yolo11s-2560-s2"
MODELS = ("yolo11n", "yolo11s")
BENCHMARK_FRAMES = 60
BENCHMARK_ROUNDS = 3
# Continuous inference before timing: beyond the laptop CPU's short turbo window,
# so the benchmark measures the sustained speed of a long detection run (a
# 20-second burst measured YOLO11n 10 % faster than its sustained speed).
WARM_UP_SECONDS = 120.0
NINETY_MINUTES = 18  # five-minute windows
# The detector decision gate, fixed before any YOLO11s result (decision_gate.json).
GATE = {
    "precision_floor": 0.60,
    "max_precision_drop": 0.10,
    "overall_recall_gain": 0.05,
    "small_recall_target": 0.10,
    "far_recall_target": 0.10,
}


def weights_of(model: str) -> Path:
    return validation.live_weights() if model == "yolo11n" else CANDIDATE_WEIGHTS


def settings_for(model: str, storage: Path) -> Settings:
    """The selected configuration with one model's weights, isolated storage."""
    return Settings(
        storage_dir=storage,
        yolo_model=str(weights_of(model).relative_to(ROOT)),
        **validation.SELECTED,
    )


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=1, default=str) + "\n", encoding="utf-8")


def versions() -> dict:
    import numpy
    import torch
    import ultralytics

    return {
        "ultralytics": ultralytics.__version__,
        "torch": torch.__version__,
        "cv2": cv2.__version__,
        "numpy": numpy.__version__,
        "python": platform.python_version(),
        "torch_threads": torch.get_num_threads(),
        "logical_cpus": os.cpu_count(),
        "processor": platform.processor() or platform.machine(),
    }


def fetch_weights(args) -> int:
    """yolo11s.pt by Ultralytics' asset download (the mechanism behind
    YOLO("yolo11s.pt")) into isolated storage; the live weights are untouched."""
    CANDIDATE_WEIGHTS.parent.mkdir(parents=True, exist_ok=True)
    # Ultralytics keeps its settings next to the weights, as the production
    # loader does, and never installs packages. Torch is imported first, as in
    # the production detector: Ultralytics sets OMP_NUM_THREADS=1 on import,
    # which would otherwise pin torch to one thread.
    os.environ.setdefault(
        "YOLO_CONFIG_DIR", str(CANDIDATE_WEIGHTS.parent / ".ultralytics")
    )
    os.environ.setdefault("YOLO_AUTOINSTALL", "false")
    import torch  # noqa: F401
    from ultralytics import YOLO
    from ultralytics.utils.downloads import (
        GITHUB_ASSETS_REPO,
        attempt_download_asset,
    )

    release = inspect.signature(attempt_download_asset).parameters["release"].default
    previous_path = OUTPUT / "weights.json"
    previous = (
        json.loads(previous_path.read_text(encoding="utf-8"))["models"]["yolo11s"]
        if previous_path.is_file()
        else {}
    )
    present = CANDIDATE_WEIGHTS.is_file()
    path = Path(attempt_download_asset(CANDIDATE_WEIGHTS))
    if path.resolve() != CANDIDATE_WEIGHTS.resolve() or not path.is_file():
        raise SystemExit("yolo11s.pt was not obtained")
    models = {}
    for model in MODELS:
        weights = weights_of(model)
        # The production detector must accept the weights (detect task, one
        # person class); the parameter count comes from Ultralytics directly.
        detector = YoloPlayerDetector(settings_for(model, WORK / "weights-check"))
        models[model] = {
            "file": weights.name,
            "path": str(weights.relative_to(ROOT)),
            "bytes": weights.stat().st_size,
            "sha256": validation.sha256(weights),
            "parameters": sum(p.numel() for p in YOLO(str(weights)).model.parameters()),
            "production_detector_loads": detector.model_name == weights.name,
            "person_class_id": detector.person_class_id,
        }
    downloaded = "downloaded by ultralytics.utils.downloads.attempt_download_asset"
    same_file = previous.get("sha256") == models["yolo11s"]["sha256"]
    models["yolo11s"]["obtained"] = (
        previous["obtained"]
        if present and same_file and previous.get("obtained")
        else "already present"
        if present
        else downloaded
    )
    models["yolo11s"]["source_url"] = (
        f"https://github.com/{GITHUB_ASSETS_REPO}/releases/download/{release}/"
        f"{CANDIDATE_WEIGHTS.name}"
    )
    record = {
        "created_at": datetime.now(UTC).isoformat(),
        "models": models,
        "software": versions(),
        "note": "The live default (yolo11n.pt in storage/models) is unchanged; "
        "yolo11s.pt lives only in the experiment's git-ignored storage.",
    }
    write_json(OUTPUT / "weights.json", record)
    print(json.dumps(record, indent=1))
    return 0


def write_gate(args) -> int:
    """The decision gate, before any YOLO11s detection exists; never rewritten."""
    path = OUTPUT / "decision_gate.json"
    if path.exists():
        raise SystemExit("The decision gate is fixed; it is never rewritten")
    if CANDIDATE_RUN.exists():
        raise SystemExit("YOLO11s detections exist; the gate must come first")
    baseline = json.loads(
        (validation.OUTPUT / "detection_metrics.json").read_text(encoding="utf-8")
    )
    strata = baseline["recall_by_stratum"]
    record = {
        "written_at": datetime.now(UTC).isoformat(),
        "written_before": "any YOLO11s detection, benchmark or evaluation",
        "baseline_yolo11n": {
            "precision": baseline["metrics"]["precision"],
            "recall": baseline["metrics"]["recall"],
            "small_recall": strata["height_small"]["recall"],
            "far_recall": strata["region_far"]["recall"],
        },
        "criteria": GATE,
        "rule": "YOLO11s passes only if precision >= max(precision_floor, "
        "baseline precision - max_precision_drop) AND at least one of: recall >= "
        "baseline recall + overall_recall_gain; small recall >= "
        "small_recall_target; far recall >= far_recall_target. Otherwise stop: "
        "no tracking run, model size alone is not the solution.",
        "strata": "unchanged from the validation: box height small < 12, medium "
        "12-24, large >= 24 px (processing video); thirds of the pitch width from "
        "the camera-side touchline",
    }
    write_json(path, record)
    print(json.dumps(record, indent=1))
    return 0


def benchmark_one(args) -> int:
    """One model in a fresh process on every 150th frame (60 frames on the
    stride-2 grid), held in memory: continuous inference for WARM_UP_SECONDS,
    then one timed back-to-back pass, like the production detection loop.
    Decoding of the whole video is timed separately."""
    detector = YoloPlayerDetector(settings_for(args.model, WORK / "benchmark-storage"))
    capture = cv2.VideoCapture(str(validation.VIDEO))
    total = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
    step = total // BENCHMARK_FRAMES
    frames, decode, decoded = [], 0.0, 0
    while True:
        started = time.perf_counter()
        ok, frame = capture.read()
        decode += time.perf_counter() - started
        if not ok:
            break
        if decoded % step == 0 and len(frames) < BENCHMARK_FRAMES:
            frames.append(frame)
        decoded += 1
    capture.release()
    warm_up, deadline = 0, time.perf_counter() + WARM_UP_SECONDS
    while time.perf_counter() < deadline:
        detector.detect(frames[warm_up % len(frames)])
        warm_up += 1
    timed, cpu_total = [], 0.0
    for frame in frames:
        started, cpu = time.perf_counter(), validation.usage()[0]
        detector.detect(frame)
        timed.append(time.perf_counter() - started)
        cpu_total += validation.usage()[0] - cpu
    print(
        json.dumps(
            {
                "model": args.model,
                "frames": len(timed),
                "seconds_per_frame": sum(timed) / len(timed),
                "median_seconds_per_frame": statistics.median(timed),
                "cpu_seconds_per_frame": cpu_total / len(timed),
                "warm_up_inferences": warm_up,
                "decoded_frames": decoded,
                "decode_seconds_per_frame": decode / decoded,
                "held_frames_mb": sum(f.nbytes for f in frames) / 2**20,
                "peak_rss_mb": validation.usage()[1],
                "torch_threads": versions()["torch_threads"],
            }
        )
    )
    return 0


def benchmark(args) -> int:
    """Both models on the same frames, one process per model and round, in
    rotating order, so drift and caching affect both alike."""
    record = json.loads(validation.VIDEO_RECORD.read_text(encoding="utf-8"))
    if validation.sha256(validation.VIDEO) != record["output"]["sha256"]:
        raise SystemExit("The processing video changed")
    rounds = []
    for index in range(BENCHMARK_ROUNDS):
        for model in MODELS if index % 2 == 0 else MODELS[::-1]:
            result = subprocess.run(
                [sys.executable, __file__, "benchmark-one", "--model", model],
                check=True,
                capture_output=True,
                text=True,
            )
            line = [x for x in result.stdout.splitlines() if x.startswith("{")][-1]
            rounds.append({"round": index, **json.loads(line)})
            print(json.dumps(rounds[-1]), flush=True)
    inferred = len(
        range(
            0, record["output"]["frames"], validation.SELECTED["detection_frame_stride"]
        )
    )
    decoded = record["output"]["frames"]
    summary = {}
    for model in MODELS:
        own = [r for r in rounds if r["model"] == model]
        seconds = statistics.median(r["seconds_per_frame"] for r in own)
        decode = statistics.median(r["decode_seconds_per_frame"] for r in own)
        five = decode * decoded + seconds * inferred
        summary[model] = {
            "seconds_per_frame": seconds,
            "seconds_per_frame_rounds": [r["seconds_per_frame"] for r in own],
            "cpu_seconds_per_frame": statistics.median(
                r["cpu_seconds_per_frame"] for r in own
            ),
            "decode_seconds_per_frame": decode,
            "peak_rss_mb": max(r["peak_rss_mb"] for r in own),
            "predicted_detection_seconds_5_min": five,
            "predicted_detection_hours_90_min": five * NINETY_MINUTES / 3600,
        }
    summary["relative_slowdown"] = (
        summary["yolo11s"]["seconds_per_frame"]
        / summary["yolo11n"]["seconds_per_frame"]
    )
    measured = json.loads((validation.RUN / "run.json").read_text(encoding="utf-8"))
    result = {
        "generated_at": datetime.now(UTC).isoformat(),
        "video": record["output"]["path"],
        "sample": f"every {decoded // BENCHMARK_FRAMES}th frame ({BENCHMARK_FRAMES} "
        "frames on the stride-2 grid), held in memory (same frames, same held "
        f"memory for both models); {WARM_UP_SECONDS:g} s of continuous inference "
        "before one timed back-to-back pass (sustained clocks); "
        f"{BENCHMARK_ROUNDS} rounds, one fresh process per model and round, "
        "rotating order",
        "rounds": rounds,
        "summary": summary,
        "yolo11n_measured_detection_seconds_5_min": measured["timings"]["detection"][
            "seconds"
        ],
        "estimate": "detection seconds = decoded frames x decode cost + inferred "
        f"frames x inference cost ({decoded} decoded, {inferred} inferred per five "
        "minutes); 90 minutes = 18 five-minute windows. Tracking, mapping, cleaning "
        "and analytics add about 16 s per five minutes (YOLO11n run).",
        "software": versions(),
    }
    write_json(OUTPUT / "runtime_benchmark.json", result)
    print(json.dumps(summary, indent=1))
    return 0


def detect(args) -> int:
    """YOLO11s through the production detection stage of the validation run."""
    if not (OUTPUT / "decision_gate.json").is_file():
        raise SystemExit("Write the decision gate first")
    record = json.loads(validation.VIDEO_RECORD.read_text(encoding="utf-8"))
    if validation.sha256(validation.VIDEO) != record["output"]["sha256"]:
        raise SystemExit("The processing video changed")
    if CANDIDATE_RUN.exists():
        raise SystemExit(f"{CANDIDATE_RUN} exists; results are kept")
    settings = settings_for("yolo11s", CANDIDATE_RUN / "storage")
    calibration = validation.calibration_inputs(validation.Geometry())
    CANDIDATE_RUN.mkdir(parents=True)
    timings: dict = {}
    started = time.monotonic()
    detection, artifact, device = validation.detection_stage(
        settings, calibration, datetime.now(UTC).isoformat(), timings
    )
    result = {
        "created_at": datetime.now(UTC).isoformat(),
        "code_revision": subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True
        ).stdout.strip(),
        "model": "yolo11s",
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
            )
        },
        "weights": {
            "path": str(CANDIDATE_WEIGHTS.relative_to(ROOT)),
            "sha256": validation.sha256(CANDIDATE_WEIGHTS),
        },
        "video": {
            "path": record["output"]["path"],
            "sha256": record["output"]["sha256"],
        },
        "calibration": {
            "roi_polygon": calibration["roi_polygon"],
            "homography_matrix": calibration["homography_matrix"],
            "method": "the validation run's: production compute_homography on the "
            "65 official keypoints scaled to the processing video",
        },
        "detection": {"summary": detection, "artifact": artifact},
        "timings": timings,
        "total_seconds": time.monotonic() - started,
        "peak_rss_mb": validation.usage()[1],
        "hardware": versions() | {"device": device},
    }
    write_json(CANDIDATE_RUN / "run.json", result)
    print(json.dumps({k: result[k] for k in ("timings", "peak_rss_mb")}, indent=1))
    return 0


def change(old: float | None, new: float | None) -> tuple:
    if old is None or new is None:
        return None, None
    return new - old, (new - old) / old if old else None


def decide(gate: dict, candidate: dict) -> dict:
    """The fixed gate applied to YOLO11s (baseline values from the gate file)."""
    base, rule = gate["baseline_yolo11n"], gate["criteria"]
    needed = max(
        rule["precision_floor"], base["precision"] - rule["max_precision_drop"]
    )
    checks = {
        "precision_usable": candidate["precision"] >= needed,
        "overall_recall_gain": candidate["recall"]
        >= base["recall"] + rule["overall_recall_gain"],
        "small_recall_target": candidate["small_recall"] >= rule["small_recall_target"],
        "far_recall_target": candidate["far_recall"] >= rule["far_recall_target"],
    }
    passed = checks["precision_usable"] and (
        checks["overall_recall_gain"]
        or checks["small_recall_target"]
        or checks["far_recall_target"]
    )
    return {
        "precision_needed": needed,
        "recall_needed": base["recall"] + rule["overall_recall_gain"],
        "checks": checks,
        "passed": passed,
    }


def evaluate_detection_step(args) -> int:
    """The validation's detection code on both runs, on the same frames."""
    started = validation.begin()
    gate = json.loads((OUTPUT / "decision_gate.json").read_text(encoding="utf-8"))
    runs = {
        "yolo11n": validation.RUN,
        "yolo11s": CANDIDATE_RUN,
    }
    records = {
        name: json.loads((folder / "run.json").read_text(encoding="utf-8"))
        for name, folder in runs.items()
    }
    # Identical inputs apart from the weights.
    for key in (
        "frame_stride",
        "decoded_frames",
        "processed_frames",
        "confidence_threshold",
        "candidate_confidence_threshold",
        "inference_image_size",
        "frame_width",
        "frame_height",
        "roi_filter_applied",
    ):
        values = {n: r["detection"]["summary"][key] for n, r in records.items()}
        if len(set(values.values())) != 1:
            raise SystemExit(f"STOP: {key} differs between the runs: {values}")
    for key in ("video",):
        if len({json.dumps(r[key], sort_keys=True) for r in records.values()}) != 1:
            raise SystemExit("STOP: the runs used different videos")
    if (
        len({json.dumps(r["calibration"]["roi_polygon"]) for r in records.values()})
        != 1
    ):
        raise SystemExit("STOP: the runs used different ROIs")
    summary = records["yolo11n"]["detection"]["summary"]
    processed = list(range(0, summary["decoded_frames"], summary["frame_stride"]))
    if len(processed) != summary["processed_frames"]:
        raise SystemExit("STOP: unexpected processed-frame grid")
    geometry = validation.Geometry()
    boxes, _ = validation.load_wide(geometry)
    gt, camera_y, _ = validation.ground_truth(geometry, boxes, processed)
    results = {}
    for name, folder in runs.items():
        record = records[name]
        detections = validation.read_detections(
            folder / "storage" / record["detection"]["artifact"]
        )
        if set(detections) - set(processed):
            raise SystemExit(f"STOP: {name} has detections on unprocessed frames")
        section = validation.detection_section(
            gt,
            detections,
            processed,
            record["detection"]["summary"]["confidence_threshold"],
            camera_y,
            record["video"],
        )
        timing = record["timings"]["detection"]
        results[name] = {
            "metrics": section["metrics"],
            "recall_by_stratum": section["recall_by_stratum"],
            "reported_predictions": sum(len(v) for v in section["reported"].values()),
            "stored_predictions": sum(len(v) for v in detections.values()),
            "processed_frames": len(processed),
            "detection_seconds": timing["seconds"],
            "detection_cpu_seconds": timing["cpu_seconds"],
            "run_peak_rss_mb": record["peak_rss_mb"],
            "run_scope": "full pipeline process"
            if name == "yolo11n"
            else "detection-only process",
        }
    # The frozen baseline must come out exactly as committed.
    committed = json.loads(
        (validation.OUTPUT / "detection_metrics.json").read_text(encoding="utf-8")
    )
    mismatches = [
        key
        for key in ("tp", "fp", "fn", "precision", "recall", "f1", "ap50")
        if results["yolo11n"]["metrics"][key] != committed["metrics"][key]
    ] + [
        key
        for key, value in committed["recall_by_stratum"].items()
        if results["yolo11n"]["recall_by_stratum"][key]["recall"] != value["recall"]
    ]
    if mismatches:
        raise SystemExit(
            f"STOP: the shared code does not reproduce YOLO11n: {mismatches}"
        )
    benchmark_path = OUTPUT / "runtime_benchmark.json"
    bench = (
        json.loads(benchmark_path.read_text(encoding="utf-8"))["summary"]
        if benchmark_path.is_file()
        else {}
    )

    def stratum(name: str, key: str) -> float:
        return results[name]["recall_by_stratum"][key]["recall"]

    rows = []
    for label, getter in (
        ("Precision", lambda n: results[n]["metrics"]["precision"]),
        ("Recall", lambda n: results[n]["metrics"]["recall"]),
        ("F1", lambda n: results[n]["metrics"]["f1"]),
        ("AP50", lambda n: results[n]["metrics"]["ap50"]),
        ("TP", lambda n: results[n]["metrics"]["tp"]),
        ("FP", lambda n: results[n]["metrics"]["fp"]),
        ("FN", lambda n: results[n]["metrics"]["fn"]),
        ("Mean matched IoU", lambda n: results[n]["metrics"]["mean_matched_iou"]),
        ("Small recall (< 12 px)", lambda n: stratum(n, "height_small")),
        ("Medium recall (12-24 px)", lambda n: stratum(n, "height_medium")),
        ("Large recall (>= 24 px)", lambda n: stratum(n, "height_large")),
        ("Near recall", lambda n: stratum(n, "region_near")),
        ("Middle recall", lambda n: stratum(n, "region_middle")),
        ("Far recall", lambda n: stratum(n, "region_far")),
        (
            "Reported predictions per frame",
            lambda n: results[n]["reported_predictions"] / len(processed),
        ),
        (
            "Stored boxes per frame (incl. candidates)",
            lambda n: results[n]["stored_predictions"] / len(processed),
        ),
        (
            "Detection seconds per processed frame (full run)",
            lambda n: results[n]["detection_seconds"] / len(processed),
        ),
        (
            "Detection CPU seconds per processed frame (full run)",
            lambda n: results[n]["detection_cpu_seconds"] / len(processed),
        ),
        (
            "Inference seconds per frame (benchmark)",
            lambda n: bench.get(n, {}).get("seconds_per_frame"),
        ),
        (
            "Peak memory MB (benchmark process)",
            lambda n: bench.get(n, {}).get("peak_rss_mb"),
        ),
    ):
        old, new = getter("yolo11n"), getter("yolo11s")
        absolute, relative = change(old, new)
        rows.append(
            {
                "metric": label,
                "yolo11n": old,
                "yolo11s": new,
                "absolute_change": absolute,
                "relative_change": relative,
            }
        )
    decision = decide(
        gate,
        {
            "precision": results["yolo11s"]["metrics"]["precision"],
            "recall": results["yolo11s"]["metrics"]["recall"],
            "small_recall": stratum("yolo11s", "height_small"),
            "far_recall": stratum("yolo11s", "region_far"),
        },
    )
    timings: dict = {}
    validation.stage(timings, "evaluation", *started)
    comparison = {
        "generated_at": datetime.now(UTC).isoformat(),
        "window": "SoccerTrack 2022 recording 20200220_1, capture 300-600 s "
        "(development window)",
        "processed_frames": len(processed),
        "common_frames": "identical: every second frame of the same processing "
        "video for both models",
        "baseline_reproduced_exactly": True,
        "results": results,
        "comparison": rows,
        "gate": gate,
        "decision": decision,
        "evaluation_runtime": timings["evaluation"],
    }
    write_json(OUTPUT / "detection_comparison.json", comparison)
    with (OUTPUT / "detection_comparison.csv").open(
        "w", newline="", encoding="utf-8"
    ) as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(
            {k: round(v, 4) if isinstance(v, float) else v for k, v in row.items()}
            for row in rows
        )
    print(json.dumps({"comparison": rows, "decision": decision}, indent=1))
    return 0


TRACKER_KEYS = (
    "track_high_thresh",
    "track_low_thresh",
    "track_match_thresh",
    "track_buffer",
)


def track(args) -> int:
    """Only after a passed gate: the validation run's tracking stage (the tuned
    ByteTrack, unchanged) on the saved YOLO11s detections."""
    decision = json.loads(
        (OUTPUT / "detection_comparison.json").read_text(encoding="utf-8")
    )["decision"]
    if not decision["passed"]:
        raise SystemExit("The detector gate failed: no tracking run")
    target = CANDIDATE_RUN / "tracking.json"
    if target.exists():
        raise SystemExit(f"{target} exists; results are kept")
    record = json.loads((CANDIDATE_RUN / "run.json").read_text(encoding="utf-8"))
    baseline = json.loads((validation.RUN / "run.json").read_text(encoding="utf-8"))
    settings = settings_for("yolo11s", CANDIDATE_RUN / "storage")
    for key in TRACKER_KEYS:
        if getattr(settings, key) != baseline["settings"][key]:
            raise SystemExit(f"STOP: {key} differs from the YOLO11n run")
    timings: dict = {}
    summary, artifact = validation.tracking_stage(
        settings,
        DetectionSummary.model_validate(record["detection"]["summary"]),
        record["detection"]["artifact"],
        timings,
    )
    result = {
        "created_at": datetime.now(UTC).isoformat(),
        "tracker": {key: getattr(settings, key) for key in TRACKER_KEYS}
        | {"fuse_score": True, "note": "fuse_score is fixed in app.cv.tracker"},
        "summary": summary,
        "artifact": artifact,
        "timings": timings,
        "peak_rss_mb": validation.usage()[1],
    }
    write_json(target, result)
    print(json.dumps({k: result[k] for k in ("timings", "peak_rss_mb")}, indent=1))
    return 0


def normalised(value):
    """JSON round trip, as the committed summary was written."""
    return json.loads(json.dumps(value, default=float))


def differences(new, old, path: str = "") -> list[str]:
    if isinstance(old, dict) and isinstance(new, dict):
        keys = set(old) | set(new)
        return [
            d
            for k in sorted(keys)
            for d in differences(new.get(k), old.get(k), f"{path}/{k}")
        ]
    return [] if new == old else [f"{path}: {new!r} != {old!r}"]


def evaluate_tracking_step(args) -> int:
    """The validation's tracking and identity-break code on both runs."""
    started = validation.begin()
    runs = {
        "yolo11n": json.loads(
            (validation.RUN / "run.json").read_text(encoding="utf-8")
        ),
        "yolo11s": json.loads((CANDIDATE_RUN / "run.json").read_text(encoding="utf-8")),
    }
    tracked_s = json.loads(
        (CANDIDATE_RUN / "tracking.json").read_text(encoding="utf-8")
    )
    sources = {
        "yolo11n": (validation.RUN, runs["yolo11n"]["tracking"]),
        "yolo11s": (CANDIDATE_RUN, tracked_s),
    }
    for key in TRACKER_KEYS + ("track_buffer_updates",):
        values = {n: s[1]["summary"][key] for n, s in sources.items()}
        if len(set(values.values())) != 1:
            raise SystemExit(f"STOP: tracker setting {key} differs: {values}")
    summary = runs["yolo11n"]["detection"]["summary"]
    stride = summary["frame_stride"]
    processed = list(range(0, summary["decoded_frames"], stride))
    geometry = validation.Geometry()
    boxes, _ = validation.load_wide(geometry)
    gt, camera_y, _ = validation.ground_truth(geometry, boxes, processed)
    results, players, longest = {}, {}, {}
    for name, (folder, tracking) in sources.items():
        record = runs[name]
        detections = validation.read_detections(
            folder / "storage" / record["detection"]["artifact"]
        )
        tracks = validation.read_tracks(folder / "storage" / tracking["artifact"])
        confidence = record["detection"]["summary"]["confidence_threshold"]
        reported = {
            k: [b for b, c in detections.get(k, []) if c >= confidence]
            for k in processed
        }
        tracked = validation.tracking_section(
            gt, detections, tracks, processed, stride, reported, record["video"]
        )
        breaks, _ = validation.break_section(
            gt,
            detections,
            tracks,
            processed,
            stride,
            tracked["pairs"],
            tracked["visible"],
            tracking["summary"]["track_buffer_updates"],
            tracking["summary"]["track_low_thresh"],
            camera_y,
        )
        results[name] = normalised(
            {"tracking": tracked["summary"], "identity_breaks": breaks}
        )
        players[name] = {item.reference_id: item for item in tracked["coverage"]}
        longest[name] = tracked["longest_run"]
    # The frozen baseline must come out exactly as committed.
    committed = json.loads(
        (validation.OUTPUT / "summary.json").read_text(encoding="utf-8")
    )
    mismatches = differences(
        results["yolo11n"]["tracking"], committed["tracking"]
    ) + differences(results["yolo11n"]["identity_breaks"], committed["identity_breaks"])
    if mismatches:
        raise SystemExit(
            f"STOP: the shared code does not reproduce YOLO11n: {mismatches[:5]}"
        )

    def metric(name: str, *keys):
        value = results[name]
        for key in keys:
            value = value[key]
        return value

    def share(name: str, keys: str) -> float:
        counts = metric(name, "identity_breaks", "categories")
        total = metric(name, "identity_breaks", "breaks")
        return 100 * sum(counts[k]["count"] for k in keys) / total if total else None

    rows = []
    specs = [
        ("IDF1", ("tracking", "iou_metrics", "idf1")),
        ("MOTA", ("tracking", "iou_metrics", "mota")),
        ("ID switches", ("tracking", "iou_metrics", "num_switches")),
        ("Mostly tracked players", ("tracking", "iou_metrics", "mostly_tracked")),
        ("Mostly lost players", ("tracking", "iou_metrics", "mostly_lost")),
        ("Predicted Track IDs", ("tracking", "predicted_track_ids")),
        ("Track observations", ("tracking", "total_track_observations")),
        ("Median track duration s", ("tracking", "track_duration_seconds", "median")),
        ("p90 track duration s", ("tracking", "track_duration_seconds", "p90")),
        ("Max track duration s", ("tracking", "track_duration_seconds", "max")),
        ("Tracks < 2 s %", ("tracking", "tracks_shorter_than_percent", "2s")),
        ("Tracks < 5 s %", ("tracking", "tracks_shorter_than_percent", "5s")),
        ("Tracks < 15 s %", ("tracking", "tracks_shorter_than_percent", "15s")),
        (
            "Fragments per player (median)",
            ("tracking", "identity_coverage", "fragments_per_identity", "median"),
        ),
        (
            "Best-track coverage % (median player)",
            ("tracking", "identity_coverage", "best_track_share_percent", "median"),
        ),
        (
            "All-track coverage % (median player)",
            ("tracking", "identity_coverage", "any_track_share_percent", "median"),
        ),
        (
            "Detections entering tracks %",
            ("tracking", "detections_entering_tracks_percent"),
        ),
        ("Identity breaks", ("identity_breaks", "breaks")),
    ]
    # Better detection tracks players for longer, so break counts are also
    # given per minute of matched player-time.
    minutes = {
        name: sum(item.matched_frames for item in players[name].values())
        * stride
        / validation.CAPTURE_FPS
        / 60
        for name in MODELS
    }

    def per_minute(name: str, keys: str) -> float:
        counts = metric(name, "identity_breaks", "categories")
        return sum(counts[k]["count"] for k in keys) / minutes[name]

    def opponent_share(name: str) -> float | None:
        origins: Counter = Counter()
        for item in metric(name, "identity_breaks", "by_category").values():
            origins.update(item["new_track_origin"])
        crossed = origins["opponent"] + origins["other_player"]
        return 100 * origins["opponent"] / crossed if crossed else None

    def region_share(name: str, area: str, keys: str) -> float | None:
        counts = metric(name, "identity_breaks", "by_region", area)
        total = sum(counts.values())
        return 100 * sum(counts.get(k, 0) for k in keys) / total if total else None

    computed = [
        ("Matched player-time s", lambda n: 60 * minutes[n]),
        ("Breaks per matched player-minute", lambda n: per_minute(n, "ABCDEF")),
        ("A + C per matched player-minute", lambda n: per_minute(n, "AC")),
        ("B + D + E per matched player-minute", lambda n: per_minute(n, "BDE")),
        (
            "Breaks with usable detections throughout %",
            lambda n: metric(
                n, "identity_breaks", "detections_present_throughout_percent"
            ),
        ),
        ("Player-to-player transfers from an opponent %", opponent_share),
        (
            "Far-third breaks",
            lambda n: sum(metric(n, "identity_breaks", "by_region", "far").values()),
        ),
        ("Far-third breaks from A + C %", lambda n: region_share(n, "far", "AC")),
        (
            "Near-third breaks from B + D + E %",
            lambda n: region_share(n, "near", "BDE"),
        ),
    ]
    for label, getter in [
        (label, lambda n, keys=keys: metric(n, *keys)) for label, keys in specs
    ] + computed:
        old, new = getter("yolo11n"), getter("yolo11s")
        absolute, relative = change(old, new)
        rows.append(
            {
                "metric": label,
                "yolo11n": old,
                "yolo11s": new,
                "absolute_change": absolute,
                "relative_change": relative,
            }
        )
    breaks_rows = []
    for key, label in validation.BREAK_NAMES.items():
        item = {
            name: metric(name, "identity_breaks", "categories", key) for name in MODELS
        }
        breaks_rows.append(
            {
                "category": key,
                "name": label,
                "yolo11n_count": item["yolo11n"]["count"],
                "yolo11n_percent": item["yolo11n"]["percent"],
                "yolo11s_count": item["yolo11s"]["count"],
                "yolo11s_percent": item["yolo11s"]["percent"],
            }
        )
    for keys, label in (
        ("AC", "A + C (detector gaps)"),
        ("BDE", "B + D + E (association)"),
    ):
        breaks_rows.append(
            {
                "category": keys,
                "name": label,
                "yolo11n_count": sum(
                    r["yolo11n_count"] for r in breaks_rows if r["category"] in keys
                ),
                "yolo11n_percent": share("yolo11n", keys),
                "yolo11s_count": sum(
                    r["yolo11s_count"] for r in breaks_rows if r["category"] in keys
                ),
                "yolo11s_percent": share("yolo11s", keys),
            }
        )
    per_player = [
        {
            "player": validation.label_of(code),
            **{
                f"{name}_{field}": value
                for name in MODELS
                for field, value in (
                    ("fragments", players[name][code].fragments),
                    ("best_track_percent", 100 * players[name][code].best_track_share),
                    ("all_track_percent", 100 * players[name][code].matched_share),
                    ("longest_single_track_run_s", longest[name][code]),
                )
            },
        }
        for code in sorted(players["yolo11n"])
    ]
    timings: dict = {}
    validation.stage(timings, "evaluation", *started)
    write_json(
        OUTPUT / "tracking_comparison.json",
        {
            "generated_at": datetime.now(UTC).isoformat(),
            "baseline_reproduced_exactly": True,
            "tracker": tracked_s["tracker"],
            "tracking_runtime": {
                "yolo11n": runs["yolo11n"]["timings"]["tracking"],
                "yolo11s": tracked_s["timings"]["tracking"],
            },
            "results": results,
            "comparison": rows,
            "identity_breaks": breaks_rows,
            "evaluation_runtime": timings["evaluation"],
        },
    )
    for file_name, table in (
        ("tracking_comparison.csv", rows),
        ("identity_break_comparison.csv", breaks_rows),
        ("identity_coverage_comparison.csv", per_player),
    ):
        with (OUTPUT / file_name).open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(
                stream, fieldnames=list(table[0]), lineterminator="\n"
            )
            writer.writeheader()
            writer.writerows(
                {k: round(v, 4) if isinstance(v, float) else v for k, v in row.items()}
                for row in table
            )
    print(json.dumps({"comparison": rows, "identity_breaks": breaks_rows}, indent=1))
    return 0


def main() -> int:
    steps = {
        "weights": fetch_weights,
        "gate": write_gate,
        "benchmark": benchmark,
        "benchmark-one": benchmark_one,
        "detect": detect,
        "evaluate-detection": evaluate_detection_step,
        "track": track,
        "evaluate-tracking": evaluate_tracking_step,
    }
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("step", choices=list(steps))
    parser.add_argument("--model", choices=MODELS, help="benchmark-one only")
    args = parser.parse_args()
    return steps[args.step](args)


if __name__ == "__main__":
    raise SystemExit(main())
