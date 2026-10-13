"""Render a window of the SoccerTrack v2 128058 first-half panorama onto the
rectified canvas of the five-minute production example (held-out footage).

Same procedure as the example's preparation: the published fisheye model
(K, D, Knew), the pitch-containing canvas (app.evaluation.soccertrack.
canvas_intrinsics), bilinear remap, and libx264 veryfast CRF 18 yuv420p at
25 fps without audio. The raw video is only read; output goes to a new file.

    python scripts/evaluation/render_soccertrack_window.py --start-frame 7500 \\
        --frames 7500 --output storage/evaluation/production-kpi/heldout/clip.mp4
"""

import argparse
import hashlib
import json
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.evaluation.soccertrack import canvas_intrinsics  # noqa: E402

RAW = ROOT / "storage/raw/soccertrack_v2/128058"
SOURCE = RAW / "128058_panorama_1st_half.mp4"
FPS = 25.0
ENCODER = [
    "-an",
    "-c:v",
    "libx264",
    "-preset",
    "veryfast",
    "-crf",
    "18",
    "-threads",
    "4",
    "-pix_fmt",
    "yuv420p",
    "-movflags",
    "+faststart",
]


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def canvas_maps() -> tuple[tuple[np.ndarray, np.ndarray], tuple[int, int]]:
    keypoints = json.loads(
        (RAW / "calibration/128058_keypoints.json").read_text(encoding="utf-8")
    )
    image_points = np.array(list(keypoints.values()), dtype=np.float64)
    with np.load(
        RAW / "calibration/128058_camera_intrinsics.npz", allow_pickle=False
    ) as data:
        camera, distortion, published = data["K"], data["D"], data["Knew"]
    matrix, size = canvas_intrinsics(image_points, camera, distortion, published)
    maps = cv2.fisheye.initUndistortRectifyMap(
        camera, distortion, np.eye(3), matrix, size, cv2.CV_16SC2
    )
    return maps, size


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--start-frame", type=int, required=True)
    parser.add_argument("--frames", type=int, required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    output = (ROOT / args.output).resolve()
    partial = output.with_suffix(".partial.mp4")
    if output.exists() or partial.exists():
        raise SystemExit(f"{output.name} (or a partial render) exists; not replaced")
    cv2.setNumThreads(4)
    maps, size = canvas_maps()
    capture = cv2.VideoCapture(str(SOURCE))
    if not capture.isOpened() or capture.get(cv2.CAP_PROP_FPS) != FPS:
        raise SystemExit("The raw first-half video is unavailable or not 25 fps")
    if int(capture.get(cv2.CAP_PROP_FRAME_COUNT)) < args.start_frame + args.frames:
        raise SystemExit("The raw video is shorter than the requested window")
    output.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    # Decode sequentially up to the window: exact frame indices, no seek drift.
    for _ in range(args.start_frame):
        if not capture.grab():
            raise SystemExit("The raw video ended before the window")
    command = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "warning",
        "-nostdin",
        "-n",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "bgr24",
        "-s",
        f"{size[0]}x{size[1]}",
        "-r",
        "25",
        "-i",
        "pipe:0",
        *ENCODER,
        str(partial),
    ]
    written = 0
    encoder = subprocess.Popen(command, stdin=subprocess.PIPE)
    try:
        while written < args.frames:
            ok, frame = capture.read()
            if not ok:
                raise SystemExit(f"Raw decode stopped at window frame {written}")
            encoder.stdin.write(
                cv2.remap(frame, *maps, interpolation=cv2.INTER_LINEAR).tobytes()
            )
            written += 1
            if written % 750 == 0:
                print(json.dumps({"rendered": written, "of": args.frames}), flush=True)
    finally:
        capture.release()
        encoder.stdin.close()
        code = encoder.wait()
    if code != 0 or written != args.frames:
        raise SystemExit("Encoding failed; the partial render is kept for inspection")
    check = cv2.VideoCapture(str(partial))
    try:
        frames = int(check.get(cv2.CAP_PROP_FRAME_COUNT))
        if frames != args.frames or check.get(cv2.CAP_PROP_FPS) != FPS:
            raise SystemExit("The render has the wrong frame count or rate")
        for index in (0, frames // 2, frames - 1):
            check.set(cv2.CAP_PROP_POS_FRAMES, index)
            if not check.read()[0]:
                raise SystemExit(f"Render frame {index} does not decode")
    finally:
        check.release()
    partial.rename(output)
    record = {
        "rendered_at": datetime.now(UTC).isoformat(),
        "source": str(SOURCE.relative_to(ROOT)),
        "source_bytes": SOURCE.stat().st_size,
        "start_frame": args.start_frame,
        "frames": args.frames,
        "fps": FPS,
        "duration_seconds": args.frames / FPS,
        "width": size[0],
        "height": size[1],
        "bytes": output.stat().st_size,
        "sha256": sha256(output),
        "elapsed_seconds": round(time.monotonic() - started, 1),
        "method": "published fisheye K/D/Knew; canvas_intrinsics (4096 px, 0.94 "
        "fill); cv2.remap INTER_LINEAR; ffmpeg " + " ".join(ENCODER),
    }
    output.with_suffix(".json").write_text(
        json.dumps(record, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(record), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
