"""Controlled CPU runtime benchmark for the production detector on the example clip.

Each inference size runs on the same decoded frames, in rotating order over
several rounds, so drift affects every size alike; decoding is timed separately
over the whole clip. The per-frame costs predict the detection stage of any
stride (decoded frames x decode cost + inferred frames x inference cost), which
is checked against clean measured runs. Production detector code, live weights.

    python scripts/evaluation/benchmark_detection_runtime.py \\
        --output docs/production_kpi_validation/experiments/runtime_benchmark.json
"""

import argparse
import json
import os
import platform
import resource
import sqlite3
import statistics
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.config import Settings  # noqa: E402
from app.cv.detector import YoloPlayerDetector  # noqa: E402


def cpu_seconds() -> float:
    used = resource.getrusage(resource.RUSAGE_SELF)
    return used.ru_utime + used.ru_stime


def match_video(settings: Settings, match_id: int) -> Path:
    database = Path(settings.database_url.removeprefix("sqlite:///")).resolve()
    db = sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)
    try:
        (relative,) = db.execute(
            "SELECT relative_storage_path FROM match_videos "
            "WHERE match_id = ? AND is_active = 1",
            (match_id,),
        ).fetchone()
    finally:
        db.close()
    return settings.storage_dir / relative


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sizes", default="1280,1920,2560")
    # 60 decoded 4096 x 734 frames hold about 0.5 GB.
    parser.add_argument("--frames", type=int, default=60)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--match-id", type=int, default=5)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    live = Settings()
    weights = live.storage_dir / "models" / Path(live.yolo_model).name
    path = match_video(live, args.match_id)

    # Decode cost over the whole clip (every frame is decoded at any stride).
    capture = cv2.VideoCapture(str(path))
    total = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
    wanted = set(range(0, total, max(1, total // args.frames)))
    frames, started, cpu = [], time.monotonic(), cpu_seconds()
    decoded = 0
    while True:
        ok, frame = capture.read()
        if not ok:
            break
        if decoded in wanted and len(frames) < args.frames:
            frames.append(frame)
        decoded += 1
    decode = {
        "frames": decoded,
        "seconds_per_frame": (time.monotonic() - started) / decoded,
        "cpu_seconds_per_frame": (cpu_seconds() - cpu) / decoded,
    }
    capture.release()

    sizes = [int(size) for size in args.sizes.split(",")]
    detectors = {
        size: YoloPlayerDetector(
            Settings(yolo_model=str(weights.relative_to(ROOT)), yolo_image_size=size)
        )
        for size in sizes
    }
    for detector in detectors.values():  # warm-up
        for frame in frames[:3]:
            detector.detect(frame)
    samples = {size: {"seconds": [], "cpu": []} for size in sizes}
    for round_index in range(args.rounds):
        order = sizes[round_index % len(sizes) :] + sizes[: round_index % len(sizes)]
        for size in order:
            started, cpu = time.monotonic(), cpu_seconds()
            for frame in frames:
                detectors[size].detect(frame)
            samples[size]["seconds"].append((time.monotonic() - started) / len(frames))
            samples[size]["cpu"].append((cpu_seconds() - cpu) / len(frames))
    inference = {
        size: {
            "seconds_per_frame_median": statistics.median(values["seconds"]),
            "seconds_per_frame_rounds": values["seconds"],
            "cpu_seconds_per_frame_median": statistics.median(values["cpu"]),
        }
        for size, values in samples.items()
    }
    predicted = {
        f"{size}-s{stride}": decode["seconds_per_frame"] * decoded
        + inference[size]["seconds_per_frame_median"] * len(range(0, decoded, stride))
        for size in sizes
        for stride in (1, 2, 5)
    }
    import torch

    record = {
        "generated_at": datetime.now(UTC).isoformat(),
        "video": str(path.relative_to(ROOT)),
        "benchmark_frames": len(frames),
        "rounds": args.rounds,
        "decode": decode,
        "inference": inference,
        "predicted_detection_seconds": predicted,
        "hardware": {
            "processor": platform.processor() or platform.machine(),
            "logical_cpus": os.cpu_count(),
            "torch_threads": torch.get_num_threads(),
            "device": next(iter(detectors.values())).device,
        },
        "note": "Detection stage only (decode, inference, ROI filtering excluded); "
        "tracking and mapping add about 5-15 s per five-minute clip.",
    }
    Path(args.output).write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"decode": decode, "predicted": predicted}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
