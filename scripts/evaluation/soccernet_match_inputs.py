"""Verify one downloaded SoccerNet raw HQ match, write its manifest, prepare a
pilot gameplay segment and measure the camera's behaviour on it.

Only numbers are written to the output folder: frames and clips stay in the
git-ignored work folder (the footage is NDA-protected and must not be shared).

    python scripts/evaluation/soccernet_match_inputs.py \\
        --match-dir data/external/soccernet_raw_hq/2016-09-20_ac-milan_2-0_lazio \\
        --pilot-half 1 --pilot-start 430 --pilot-seconds 300
"""

import argparse
import configparser
import json
import subprocess
import sys
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
REPOSITORY = "SoccerNet/SoccerNet_raw_HQ"
ENCODER = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-threads", "4"]
ENCODER += ["-pix_fmt", "yuv420p", "-movflags", "+faststart", "-an"]


def run(command: list[str]) -> str:
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout


def probe(path: Path) -> dict:
    data = json.loads(
        run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_format",
                "-show_streams",
                "-of",
                "json",
                str(path),
            ]
        )
    )
    video = next(s for s in data["streams"] if s["codec_type"] == "video")
    packets = int(
        run(
            [
                "ffprobe",
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-count_packets",
                "-show_entries",
                "stream=nb_read_packets",
                "-of",
                "csv=p=0",
                str(path),
            ]
        )
        .strip()
        .strip(",")
    )
    rate = Fraction(video["avg_frame_rate"])
    duration = float(data["format"]["duration"])
    measured = packets / duration
    return {
        "measured_fps": measured,
        "missing_frames_percent_vs_nominal": 100 * (1 - measured / float(rate)),
        "codec": video["codec_name"],
        "profile": video.get("profile"),
        "pixel_format": video.get("pix_fmt"),
        "field_order": video.get("field_order", "unknown"),
        "width": video["width"],
        "height": video["height"],
        "display_aspect_ratio": video.get("display_aspect_ratio"),
        "fps": float(rate),
        "fps_fraction": str(rate),
        "duration_seconds": duration,
        "frame_count": packets,
        "frame_count_method": "ffprobe -count_packets (video packets)",
        "container": data["format"]["format_name"],
        "bit_rate": int(data["format"].get("bit_rate", 0)) or None,
        "audio_streams": sum(s["codec_type"] == "audio" for s in data["streams"]),
    }


def decode_checks(path: Path, facts: dict, work: Path, label: str) -> dict:
    """Decode the first, middle and final frames with ffmpeg (exact seeks)."""
    result = {}
    last = facts["duration_seconds"] - 2 / facts["fps"]
    for name, seconds in (
        ("first", 0.0),
        ("middle", facts["duration_seconds"] / 2),
        ("final", last),
    ):
        image = work / f"{label}-{name}.jpg"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-ss",
                f"{seconds:.3f}",
                "-i",
                str(path),
                "-frames:v",
                "1",
                "-q:v",
                "3",
                str(image),
            ],
            check=True,
        )
        frame = cv2.imread(str(image))
        result[name] = {
            "seconds": round(seconds, 3),
            "decoded": frame is not None and frame.size > 0,
            "shape": list(frame.shape) if frame is not None else None,
        }
    return result


def prepare_pilot(
    source: Path, facts: dict, start: float, seconds: float, out: Path
) -> dict:
    """Cut by time and keep the source's frame timestamps: the recording drops
    frames, so a frame-count cut would span more than the requested time."""
    filters = ["yadif=0"] if facts["field_order"] in ("tt", "bb", "tb", "bt") else []
    if not out.exists():
        partial = out.with_suffix(".partial.mp4")
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-ss",
                f"{start:.3f}",
                "-i",
                str(source),
                *(["-vf", ",".join(filters)] if filters else []),
                "-t",
                f"{seconds:.3f}",
                "-fps_mode",
                "passthrough",
                *ENCODER,
                str(partial),
            ],
            check=True,
        )
        partial.rename(out)
    check = probe(out)
    if abs(check["duration_seconds"] - seconds) > 0.5:
        raise SystemExit(f"Pilot lasts {check['duration_seconds']} s, not {seconds} s")
    return {
        "source_half_seconds": [start, start + seconds],
        "frames": check["frame_count"],
        "filters": filters or None,
        "timing": "source frame timestamps kept (no frames duplicated or dropped)",
        "encoder": " ".join(ENCODER),
        **{
            k: check[k]
            for k in (
                "width",
                "height",
                "fps",
                "measured_fps",
                "duration_seconds",
                "codec",
            )
        },
    }


def camera_characteristics(path: Path) -> dict:
    """Shot cuts (every frame), camera motion and zoom (every 0.2 s), pitch
    visibility and frame timing, all on the frames' own timestamps."""
    capture = cv2.VideoCapture(str(path))
    orb = cv2.ORB_create(1500)
    previous_hist = previous_points = None
    previous_cut, previous_sample = -1.0, None
    cuts, pans, zooms, green, times = [], [], [], [], []
    while True:
        ok, frame = capture.read()
        if not ok:
            break
        now = capture.get(cv2.CAP_PROP_POS_MSEC) / 1000
        times.append(now)
        small = cv2.resize(frame, (320, 180), interpolation=cv2.INTER_AREA)
        hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
        hist = cv2.calcHist([hsv], [0, 1], None, [32, 16], [0, 180, 0, 256])
        cv2.normalize(hist, hist)
        if previous_hist is not None:
            distance = cv2.compareHist(previous_hist, hist, cv2.HISTCMP_BHATTACHARYYA)
            if distance > 0.45:
                cuts.append(now)
        previous_hist = hist
        if previous_sample is None or now - previous_sample >= 0.2:
            mask = cv2.inRange(hsv, (30, 40, 40), (90, 255, 255))
            green.append(float(np.count_nonzero(mask)) / mask.size)
            gray = cv2.cvtColor(cv2.resize(frame, (640, 360)), cv2.COLOR_BGR2GRAY)
            keypoints, descriptors = orb.detectAndCompute(gray, None)
            last_cut = cuts[-1] if cuts else -1.0
            # Only pairs inside one shot: no cut since the previous sample.
            same_shot = last_cut == previous_cut
            elapsed = now - previous_sample if previous_sample is not None else None
            if previous_points is not None and descriptors is not None and same_shot:
                matches = cv2.BFMatcher(cv2.NORM_HAMMING, crossCheck=True).match(
                    previous_points[1], descriptors
                )
                if len(matches) >= 30:
                    a = np.float32([previous_points[0][m.queryIdx].pt for m in matches])
                    b = np.float32([keypoints[m.trainIdx].pt for m in matches])
                    matrix, inliers = cv2.estimateAffinePartial2D(
                        a, b, method=cv2.RANSAC
                    )
                    if (
                        matrix is not None
                        and inliers is not None
                        and inliers.sum() >= 20
                    ):
                        scale = float(np.hypot(matrix[0, 0], matrix[1, 0]))
                        shift = float(np.hypot(matrix[0, 2], matrix[1, 2]))
                        pans.append(shift / elapsed)
                        zooms.append(abs(scale - 1) / elapsed)
            previous_points = (keypoints, descriptors)
            previous_cut, previous_sample = last_cut, now
    capture.release()
    pans_array, zooms_array, green_array = map(np.asarray, (pans, zooms, green))
    stamps = np.asarray(times)
    span = stamps[-1] - stamps[0]
    shots = np.diff([stamps[0], *cuts, stamps[-1]])
    gaps = np.diff(stamps)
    return {
        "frames_analyzed": len(stamps),
        "seconds_analyzed": float(span),
        "frame_interval_ms": {
            "share_40_ms_percent": float(100 * np.mean(np.abs(gaps - 0.04) < 0.005)),
            "share_over_50_ms_percent": float(100 * np.mean(gaps > 0.05)),
            "max": float(gaps.max() * 1000),
        },
        "shot_cuts_detected": len(cuts),
        "cuts_per_minute": len(cuts) / (span / 60),
        "median_shot_seconds": float(np.median(shots)),
        "longest_shot_seconds": float(shots.max()),
        "cut_method": "HSV histogram Bhattacharyya distance > 0.45 between "
        "consecutive frames (approximate)",
        "pan_pixels_per_second_640px": {
            "median": float(np.median(pans_array)),
            "p90": float(np.percentile(pans_array, 90)),
        },
        "static_share_percent": float(100 * np.mean(pans_array < 3.0)),
        "zoom_change_share_percent": float(100 * np.mean(zooms_array > 0.01)),
        "motion_method": "ORB + RANSAC similarity between samples at least "
        "0.2 s apart within a shot, at 640x360; static = under 3 px/s",
        "green_pitch_fraction": {
            "median": float(np.median(green_array)),
            "share_below_0_3_percent": float(100 * np.mean(green_array < 0.3)),
        },
        "green_method": "HSV hue 30-90, saturation and value >= 40, sampled at "
        "5 Hz; below 0.3 suggests a close-up, crowd or replay graphic",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--match-dir", required=True)
    parser.add_argument("--pilot-half", type=int, choices=(1, 2), default=1)
    parser.add_argument("--pilot-start", type=float, required=True)
    parser.add_argument("--pilot-seconds", type=float, default=300.0)
    parser.add_argument("--output", default="docs/soccernet_match_run")
    parser.add_argument("--work", default="storage/evaluation/soccernet-match")
    parser.add_argument(
        "--pilot-only",
        action="store_true",
        help="Prepare the pilot and camera measurement only (cached for later)",
    )
    args = parser.parse_args()
    folder = ROOT / args.match_dir
    work, output = ROOT / args.work, ROOT / args.output
    for path in (work / "frames", output):
        path.mkdir(parents=True, exist_ok=True)
    if args.pilot_only:
        # Pilot and camera measurement from one verified half before the rest
        # of the download completes; both are cached for the full pass.
        (source,) = folder.glob(f"*/*/*/{args.pilot_half}_HQ.mkv")
        pilot = prepare_pilot(
            source,
            probe(source),
            args.pilot_start,
            args.pilot_seconds,
            work / "pilot.mp4",
        )
        camera = camera_characteristics(work / "pilot.mp4")
        (work / "camera.json").write_text(
            json.dumps(camera, indent=2), encoding="utf-8"
        )
        print(json.dumps({"pilot": pilot, "camera": camera}, indent=1))
        return 0
    record = json.loads((folder / "download_record.json").read_text(encoding="utf-8"))
    game = str(Path(record["files"][0]["remote"]).parent)
    league, season, name = game.split("/")
    local = {Path(f["remote"]).name: f for f in record["files"]}
    ini = configparser.ConfigParser()
    ini.read(folder / game / "video.ini")
    halves = {}
    for half in (1, 2):
        file = local[f"{half}_HQ.mkv"]
        path = Path(file["local"])
        facts = probe(path)
        halves[f"{half}_HQ.mkv"] = {
            "remote_path": file["remote"],
            "bytes": file["bytes"],
            "sha256": file["sha256"],
            "sha256_matches_hub_lfs_metadata": file["matches_hub_metadata"],
            "kickoff_offset_seconds_video_ini": float(
                ini[f"{half}_HQ.mkv"]["start_time_second"]
            ),
            **facts,
            "decode_checks": decode_checks(path, facts, work / "frames", f"half{half}"),
        }
    pilot_source = Path(local[f"{args.pilot_half}_HQ.mkv"]["local"])
    pilot = prepare_pilot(
        pilot_source,
        halves[f"{args.pilot_half}_HQ.mkv"],
        args.pilot_start,
        args.pilot_seconds,
        work / "pilot.mp4",
    )
    pilot["half"] = args.pilot_half
    pilot["path"] = str((work / "pilot.mp4").relative_to(ROOT))
    cached = work / "camera.json"
    pilot["camera"] = (
        json.loads(cached.read_text(encoding="utf-8"))
        if cached.exists()
        else camera_characteristics(work / "pilot.mp4")
    )
    manifest = {
        "repository": REPOSITORY,
        "revision": record["revision"],
        "branch": "videos-HQ",
        "match_identifier": game,
        "league": league,
        "season": season,
        "game": name,
        "files": {**halves, "video.ini": local["video.ini"] | {"local": None}},
        "total_bytes": sum(f["bytes"] for f in record["files"]),
        "retrieval_date": datetime.now(UTC).date().isoformat(),
        "licence": "SoccerNet NDA (gated; research and non-commercial use only; "
        "no redistribution of videos, clips or frames). Hub card licence: other.",
        "local_folder": args.match_dir,
        "purpose": "FOOTLYTICS new-match application test",
        "pilot_segment": pilot,
        "notes": [
            "Credentials are not recorded. Frames and clips stay in git-ignored "
            "storage.",
            "video.ini start_time_second is the kick-off offset of each half in "
            "the HQ file.",
        ],
    }
    (output / "dataset_manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {k: manifest[k] for k in ("match_identifier", "total_bytes")}, indent=1
        )
    )
    for half_name, half in halves.items():
        print(
            half_name,
            {
                k: half[k]
                for k in (
                    "codec",
                    "width",
                    "height",
                    "fps",
                    "field_order",
                    "duration_seconds",
                    "frame_count",
                )
            },
        )
    print("pilot", json.dumps(pilot, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
