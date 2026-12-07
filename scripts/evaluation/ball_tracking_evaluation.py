"""Phase 16 evaluation: pretrained ball candidates and the ball tracker vs labels.

Ground truth (numbers only leave git-ignored storage; SoccerNet NDA):

- SoccerNet GSR broadcast clips: the contiguous frames 000001-000150 kept on
  disk (6 s at 25 fps), ball = category 4;
- SoccerTrack (2022) wide-view panorama clips (6500x1000): the first
  ``--st-seconds`` of each clip, ball = the ``BALL`` columns. Times are the
  container's 25 fps, as production sees these files.

Clips are split in advance into development (tracker settings may be chosen on
them with the ``sweep`` step) and held-out (run once with the chosen settings).

Steps:
    detect     run the production ball detector once per clip at
               BALL_FRAME_STRIDE; cache candidates as JSON
    evaluate   score candidates and the tracked ball per dataset and split
    sweep      score tracker settings on the development clips only

    python scripts/evaluation/ball_tracking_evaluation.py detect --name defaults
    python scripts/evaluation/ball_tracking_evaluation.py evaluate --name defaults
"""

import argparse
import itertools
import json
import platform
import sys
import time
from dataclasses import asdict
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.config import Settings  # noqa: E402
from app.cv.ball_detector import YoloBallDetector  # noqa: E402
from app.cv.ball_tracker import (  # noqa: E402
    BallCandidate,
    BallFrame,
    BallTrackParameters,
    track_ball,
)
from app.evaluation.ball import (  # noqa: E402
    DetectionScore,
    TrackScore,
    read_soccernet_balls,
    read_soccertrack_balls,
    score_detection,
    score_track,
)

DATA = ROOT / "data/external"
OUTPUT = ROOT / "storage/evaluation/ball-tracking"
FPS = 25.0
SOCCERNET = {
    "SNGS-021": "dev",
    "SNGS-039": "dev",
    "SNGS-022": "held-out",
    "SNGS-023": "held-out",
    "SNGS-078": "held-out",
}
SOCCERTRACK = {
    "F_20200220_1_0300_0330": "dev",
    "F_20200220_1_0450_0480": "dev",
    "F_20200220_1_0600_0630": "held-out",
    "F_20200220_1_0690_0720": "held-out",
}
SOCCERNET_FRAMES = 150  # Contiguous labelled frames on disk per clip.
TRACKER_SETTINGS = (
    "ball_confidence",
    "ball_max_speed_widths_per_second",
    "ball_jitter_px",
    "ball_max_gap_seconds",
    "ball_restart_penalty",
    "ball_min_segment_detections",
)


def settings_for(args) -> Settings:
    values = {"yolo_model": args.model, "device": "cpu"}
    for item in args.set or []:
        key, value = item.split("=", 1)
        values[key.lower()] = value
    return Settings(_env_file=None, storage_dir=ROOT / "storage", **values)


def soccernet_frames(clip: str, stride: int):
    folder = DATA / "soccernet_gsr/raw" / clip / "img1"
    for index in range(0, SOCCERNET_FRAMES, stride):
        image = cv2.imread(str(folder / f"{index + 1:06d}.jpg"))
        if image is None:
            raise SystemExit(f"{clip}: frame {index + 1} is missing")
        yield index, index / FPS, image


def soccertrack_frames(clip: str, stride: int, seconds: float):
    video = cv2.VideoCapture(
        str(DATA / "soccertrack_2022/wide_view/videos" / f"{clip}.mp4")
    )
    try:
        for number in range(1, int(seconds * FPS) + 1):
            ok, image = video.read()
            if not ok:
                raise SystemExit(f"{clip}: video ended at frame {number}")
            if (number - 1) % stride == 0:
                yield number, (number - 1) / FPS, image
    finally:
        video.release()


def clips(args):
    for clip, split in SOCCERNET.items():
        yield "soccernet", clip, split
    for clip, split in SOCCERTRACK.items():
        yield "soccertrack2022", clip, split


def detect(args) -> None:
    settings = settings_for(args)
    detector = YoloBallDetector(settings)
    folder = OUTPUT / args.name / "candidates"
    folder.mkdir(parents=True, exist_ok=True)
    for dataset, clip, _split in clips(args):
        source = (
            soccernet_frames(clip, settings.ball_frame_stride)
            if dataset == "soccernet"
            else soccertrack_frames(clip, settings.ball_frame_stride, args.st_seconds)
        )
        frames, seconds, width = [], 0.0, None
        for number, timestamp, image in source:
            width = image.shape[1]
            start = time.perf_counter()
            found = detector.detect(image)
            seconds += time.perf_counter() - start
            frames.append(
                {
                    "frame": number,
                    "time": timestamp,
                    "candidates": [[c.x, c.y, c.confidence, c.size] for c in found],
                }
            )
        (folder / f"{clip}.json").write_text(
            json.dumps(
                {
                    "dataset": dataset,
                    "clip": clip,
                    "frame_width": width,
                    "seconds_per_frame": seconds / len(frames),
                    "settings": {
                        key: getattr(settings, key)
                        for key in (
                            "yolo_model",
                            "ball_image_size",
                            "ball_confidence",
                            "ball_frame_stride",
                            "ball_tiling",
                            "ball_max_candidates",
                        )
                    },
                    "host": platform.node(),
                    "frames": frames,
                }
            )
        )
        print(
            f"{clip}: {len(frames)} frames, {seconds / len(frames):.2f} s/frame",
            flush=True,
        )


def load(name: str, clip: str) -> dict:
    return json.loads((OUTPUT / name / "candidates" / f"{clip}.json").read_text())


def parameters(settings: Settings, width: int) -> BallTrackParameters:
    return BallTrackParameters(
        max_speed_px_per_second=settings.ball_max_speed_widths_per_second * width,
        jitter_px=settings.ball_jitter_px,
        max_gap_seconds=settings.ball_max_gap_seconds,
        restart_penalty=settings.ball_restart_penalty,
        min_segment_detections=settings.ball_min_segment_detections,
    )


def score_clip(cached: dict, truth: dict, settings: Settings, floor: float):
    frames = [
        BallFrame(
            item["frame"],
            item["time"],
            tuple(
                BallCandidate(*values)
                for values in item["candidates"]
                if values[2] >= floor
            ),
        )
        for item in cached["frames"]
    ]
    detection = score_detection(truth, {f.frame_number: f.candidates for f in frames})
    track = track_ball(frames, parameters(settings, cached["frame_width"]))
    return detection, score_track(truth, track)


def add(scores):
    fields = scores[0].__dataclass_fields__
    total = {}
    for key in fields:
        values = [getattr(s, key) for s in scores]
        total[key] = None if key == "median_error_px" else sum(values)
    return total


def report(detections: list[DetectionScore], tracks: list[TrackScore]) -> dict:
    d = DetectionScore(**add(detections))
    errors = [t.median_error_px for t in tracks if t.median_error_px is not None]
    t = TrackScore(
        **{**add(tracks), "median_error_px": max(errors) if errors else None}
    )
    return {
        "detection": {
            **asdict(d),
            "recall": d.recall,
            "top_recall": d.top_recall,
            "precision": d.precision,
        },
        "track": {
            **asdict(t),
            "recall": t.recall,
            "precision": t.precision,
            "coverage": t.coverage,
            "worst_clip_median_error_px": t.median_error_px,
        },
    }


def truth_for(dataset: str, clip: str) -> dict:
    if dataset == "soccernet":
        return read_soccernet_balls(
            DATA / "soccernet_gsr/raw" / clip / "Labels-GameState.json"
        )
    return read_soccertrack_balls(
        DATA / "soccertrack_2022/wide_view/annotations" / f"{clip}.csv"
    )


def evaluate(args) -> None:
    settings = settings_for(args)
    groups: dict[tuple[str, str], list] = {}
    for dataset, clip, split in clips(args):
        cached = load(args.name, clip)
        detection, track = score_clip(
            cached, truth_for(dataset, clip), settings, settings.ball_confidence
        )
        groups.setdefault((dataset, split), []).append(
            (clip, detection, track, cached["seconds_per_frame"])
        )
    results = {}
    for (dataset, split), rows in sorted(groups.items()):
        summary = report([r[1] for r in rows], [r[2] for r in rows])
        summary["seconds_per_frame"] = sum(r[3] for r in rows) / len(rows)
        summary["clips"] = {
            r[0]: {"track_recall": r[2].recall, "track_precision": r[2].precision}
            for r in rows
        }
        results[f"{dataset}/{split}"] = summary
        d, t = summary["detection"], summary["track"]
        print(
            f"{dataset:16} {split:8} frames {t['frames']:4} "
            f"labelled {t['labelled_frames']:4} | det recall {fmt(d['recall'])} "
            f"top {fmt(d['top_recall'])} prec {fmt(d['precision'])} | "
            f"track recall {fmt(t['recall'])} prec {fmt(t['precision'])} "
            f"cover {fmt(t['coverage'])} (interp {t['interpolated']}, "
            f"unlabelled {t['unlabelled_tracked']})"
        )
    used = {key: getattr(settings, key) for key in TRACKER_SETTINGS}
    out = OUTPUT / args.name / "results.json"
    out.write_text(json.dumps({"settings": used, "results": results}, indent=2))
    print(f"wrote {out.relative_to(ROOT)}")


def fmt(value) -> str:
    return "  -  " if value is None else f"{value:.3f}"


def sweep(args) -> None:
    """Tracker settings on development clips only; prints the best by track F1."""
    base = settings_for(args)
    cached = {
        (dataset, clip): (load(args.name, clip), truth_for(dataset, clip))
        for dataset, clip, split in clips(args)
        if split == "dev"
    }
    grid = itertools.product(
        (0.1, 0.2, 0.3),
        (0.5, 1.0, 1.5, 2.0),
        (2, 3, 5),
        (0.3, 0.5, 1.0),
        (0.5, 1.0, 2.0),
    )
    rows = []
    for floor, penalty, segment, gap, speed in grid:
        settings = base.model_copy(
            update={
                "ball_restart_penalty": penalty,
                "ball_min_segment_detections": segment,
                "ball_max_gap_seconds": gap,
                "ball_max_speed_widths_per_second": speed,
            }
        )
        per = {}
        for (dataset, _clip), (data, truth) in cached.items():
            per.setdefault(dataset, []).append(
                score_clip(data, truth, settings, floor)[1]
            )
        f1 = {}
        for dataset, tracks in per.items():
            t = TrackScore(**{**add(tracks), "median_error_px": None})
            p, r = t.precision or 0, t.recall or 0
            f1[dataset] = 2 * p * r / (p + r) if p + r else 0
        rows.append(
            (sum(f1.values()) / len(f1), f1, (floor, penalty, segment, gap, speed))
        )
    rows.sort(key=lambda row: -row[0])
    print(
        "mean F1 | per dataset | floor, restart penalty, min detections, "
        "max gap s, speed widths/s"
    )
    for mean, f1, config in rows[:15]:
        per_dataset = ", ".join(f"{k} {v:.3f}" for k, v in f1.items())
        print(f"{mean:.3f} | {per_dataset} | {config}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("step", choices=("detect", "evaluate", "sweep"))
    parser.add_argument("--name", default="defaults")
    parser.add_argument("--model", default="yolo11n.pt")
    parser.add_argument("--st-seconds", type=float, default=10.0)
    parser.add_argument(
        "--set",
        action="append",
        help="SETTING=value override, e.g. BALL_IMAGE_SIZE=1920",
    )
    args = parser.parse_args()
    {"detect": detect, "evaluate": evaluate, "sweep": sweep}[args.step](args)


if __name__ == "__main__":
    main()
