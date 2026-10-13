"""Fetch the SoccerTrack v2 ground truth used by the production KPI validation.

Downloads only the start of each large file needed for the requested frames of
one half, from the pinned Hugging Face release (gated, CC BY 4.0), with
resumable range requests, then extracts compact CSVs:

* gsr/<match>/<match>_<half>.json: player boxes, persistent ids, pitch positions;
* raw/<match>/<match>_tracker_box_data.xml: the provider's rounded locations
  and per-frame speed (provider frame numbers; aligned later, not here);
* mot/<match>.txt: the curated 4-minute MOT box subset (whole file).

Outputs go to data/external/soccertrack_v2/<match>/ (git-ignored) with a
manifest of sources, byte counts and checksums. The access token is read from
HF_TOKEN or a token file, is never printed or stored, and is not forwarded on
redirects to another host.

    python scripts/evaluation/fetch_soccertrack_gt.py --last-frame 7510 \
        --token-file ~/.cache/huggingface/token
"""

import argparse
import csv
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.evaluation.soccertrack import (  # noqa: E402
    gsr_objects,
    parse_location,
    parse_speed,
)

REPOSITORY = "atomscott/soccertrack-v2"
REVISION = "325bd4c57ee8e135ab652f3921d274526ada496b"  # release v1.2
BASE = f"https://huggingface.co/datasets/{REPOSITORY}/resolve/{REVISION}"
TREE = f"https://huggingface.co/api/datasets/{REPOSITORY}/tree/{REVISION}"
# Frames read past the requested range before stopping, to confirm ordering.
OVERRUN_FRAMES = 25
CHUNK_BYTES = 16 * 1024 * 1024
ATTEMPTS = 8


class SameHostAuthorization(urllib.request.HTTPRedirectHandler):
    """Drop the token when a redirect leaves the original host (signed CDN URLs)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        host = urllib.parse.urlsplit(req.full_url).hostname
        if new is not None and urllib.parse.urlsplit(newurl).hostname != host:
            new.remove_header("Authorization")
        return new


OPENER = urllib.request.build_opener(SameHostAuthorization())


def token(path: str | None) -> str:
    value = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN")
    if not value:
        candidate = Path(path).expanduser() if path else None
        if candidate is None or not candidate.is_file():
            raise SystemExit("Set HF_TOKEN or pass --token-file (gated dataset)")
        value = candidate.read_text(encoding="utf-8").strip()
    if not value.startswith("hf_"):
        raise SystemExit("The Hugging Face token is not in the expected format")
    return value


def request(url: str, secret: str, byte_range: tuple[int, int] | None = None):
    headers = {"Authorization": f"Bearer {secret}"}
    if byte_range:
        headers["Range"] = f"bytes={byte_range[0]}-{byte_range[1]}"
    return OPENER.open(urllib.request.Request(url, headers=headers), timeout=120)


def inventory(secret: str, folder: str) -> dict[str, dict]:
    with request(f"{TREE}/{folder}?recursive=true", secret) as response:
        return {entry["path"]: entry for entry in json.load(response)}


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def download_prefix(
    remote: str,
    secret: str,
    target: Path,
    size: int,
    reached: Callable[[bytes], bool],
) -> int:
    """Grow ``target`` from the start of ``remote`` until ``reached(tail)``.

    Each chunk is a range request; an interrupted chunk resumes from the bytes
    already written, with capped exponential backoff.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("ab") as stream:
        while True:
            start = stream.tell()
            if start >= size:
                return start
            end = min(size, start + CHUNK_BYTES) - 1
            for attempt in range(ATTEMPTS):
                if start > end:
                    break
                try:
                    with request(f"{BASE}/{remote}", secret, (start, end)) as reply:
                        if reply.status != 206:
                            raise SystemExit(f"{remote}: range request refused")
                        while data := reply.read(1 << 20):
                            stream.write(data)
                    break
                except (TimeoutError, urllib.error.URLError, ConnectionError) as error:
                    stream.flush()
                    start = stream.tell()
                    if attempt == ATTEMPTS - 1:
                        raise SystemExit(
                            f"{remote}: download failed ({error})"
                        ) from None
                    time.sleep(min(2**attempt, 30))
            stream.flush()
            with target.open("rb") as check:
                check.seek(max(0, stream.tell() - 2 * 1024 * 1024))
                if reached(check.read()):
                    return stream.tell()


def last_number(pattern: str) -> Callable[[bytes], int | None]:
    compiled = re.compile(pattern.encode())

    def find(tail: bytes) -> int | None:
        matches = compiled.findall(tail)
        return int(matches[-1]) if matches else None

    return find


def extract_gsr(prefix: Path, last: int, target: Path) -> dict:
    columns = ["frame", "player_id", "role", "team", "jersey", "x1", "y1", "x2", "y2"]
    rows = previous = 0
    frames: set[int] = set()
    with (
        # The prefix may end mid-character; parsing stops well before that point.
        prefix.open(encoding="utf-8", errors="replace") as source,
        target.open("w", newline="", encoding="utf-8") as stream,
    ):
        writer = csv.writer(stream)
        writer.writerow([*columns, "pitch_x", "pitch_y"])
        for item in gsr_objects(source):
            if item.frame < previous:
                raise SystemExit("GSR annotations are not in frame order")
            previous = item.frame
            if item.frame > last + OVERRUN_FRAMES:
                break
            if item.frame <= last:
                writer.writerow(
                    [item.frame, item.player_id, item.role, item.team, item.jersey]
                    + [round(v, 3) for v in item.box]
                    + list(item.pitch)
                )
                rows += 1
                frames.add(item.frame)
    if previous <= last + OVERRUN_FRAMES:
        raise SystemExit("The downloaded GSR prefix ended before the requested frames")
    return {
        "frames": [min(frames), max(frames)],
        "frame_count": len(frames),
        "rows": rows,
    }


def extract_provider(prefix: Path, half: str, last_frame: int, target: Path) -> dict:
    period = {"1st": "FIRST_HALF", "2nd": "SECOND_HALF"}[half]
    rows = frames = 0
    first = latest = None
    with (
        prefix.open("rb") as source,
        target.open("w", newline="", encoding="utf-8") as stream,
    ):
        writer = csv.writer(stream)
        writer.writerow(
            ["provider_frame", "match_time_ms", "period", "player_id"]
            + ["loc_x", "loc_y", "speed"]
        )
        root = None
        try:
            for event, element in ET.iterparse(source, events=("start", "end")):
                if root is None and event == "start":
                    root = element
                if event != "end" or element.tag != "frame":
                    continue
                if element.get("eventPeriod") == period:
                    number = int(element.get("frameNumber"))
                    if number > last_frame:
                        break
                    first = number if first is None else first
                    latest, frames = number, frames + 1
                    time_ms = int(float(element.get("matchTime")))
                    for player in element.iter("player"):
                        writer.writerow(
                            [number, time_ms, period, int(player.get("playerId"))]
                            + list(parse_location(player.get("loc")))
                            + [parse_speed(player.get("speed"))]
                        )
                        rows += 1
                elif first is not None:
                    break  # The requested half ended.
                root.clear()
        except ET.ParseError:
            pass  # The prefix may end mid-element; frames are checked below.
    if latest is None or latest < last_frame:
        raise SystemExit("The downloaded provider prefix ended before the range")
    return {"provider_frames": [first, latest], "frame_count": frames, "rows": rows}


def fetch_whole(secret: str, remote: str, target: Path, expected: dict) -> dict:
    oid = (expected.get("lfs") or {}).get("oid")
    # Reuse a local copy that already matches the pinned inventory.
    if (
        target.is_file()
        and target.stat().st_size == expected["size"]
        and (not oid or sha256(target) == oid)
    ):
        return {"remote": remote, "bytes": expected["size"], "publisher_sha256": oid}
    for attempt in range(ATTEMPTS):
        try:
            with request(f"{BASE}/{urllib.parse.quote(remote)}", secret) as response:
                data = response.read()
            break
        except (TimeoutError, urllib.error.URLError, ConnectionError) as error:
            if attempt == ATTEMPTS - 1:
                raise SystemExit(f"{remote}: download failed ({error})") from None
            time.sleep(min(2**attempt, 30))
    digest = hashlib.sha256(data).hexdigest()
    if len(data) != expected["size"] or (oid and digest != oid):
        raise SystemExit(f"{remote} does not match the pinned release inventory")
    target.write_bytes(data)
    return {"remote": remote, "bytes": len(data), "publisher_sha256": oid}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--match", default="128058")
    parser.add_argument("--half", choices=["1st", "2nd"], default="1st")
    parser.add_argument(
        "--last-frame", type=int, default=7510, help="1-based GSR frame"
    )
    parser.add_argument(
        "--provider-margin",
        type=int,
        default=600,
        help="Extra provider frames beyond the range (alignment search)",
    )
    parser.add_argument("--token-file", default="~/.cache/huggingface/token")
    parser.add_argument("--output", default=None)
    parser.add_argument(
        "--keep-partial", action="store_true", help="Keep downloaded file prefixes"
    )
    parser.add_argument(
        "--mot-clip",
        action="store_true",
        help="Also download the curated MOT clip (~290 MB; needed only to "
        "re-verify where the clip sits in the half)",
    )
    args = parser.parse_args()
    secret = token(args.token_file)
    output = Path(args.output or ROOT / "data/external/soccertrack_v2" / args.match)
    partial = output / ".partial"
    files = {
        **inventory(secret, f"gsr/{args.match}"),
        **inventory(secret, f"raw/{args.match}"),
        **inventory(secret, "mot"),
    }
    stem = f"{args.match}_{args.half}"
    gsr_remote = f"gsr/{args.match}/{stem}.json"
    provider_remote = f"raw/{args.match}/{args.match}_tracker_box_data.xml"
    mot_remote = f"mot/{args.match}.txt"
    # Provider frames start near 251 and run ahead of video frames; read enough
    # to cover the range plus a margin for the alignment search.
    provider_last = 251 + args.last_frame + args.provider_margin
    # Object annotation ids are the 10-digit image id plus a 2-digit rank; the
    # leading "images" index has image ids for every frame and must not count.
    gsr_frame = last_number(r'"id": "3\d{3}(\d{6})\d{2}"')
    provider_frame = last_number(r'frameNumber="(\d+)"')
    prefixes = {
        "gsr": download_prefix(
            gsr_remote,
            secret,
            partial / f"{stem}.json.part",
            files[gsr_remote]["size"],
            lambda tail: (gsr_frame(tail) or 0) > args.last_frame + OVERRUN_FRAMES,
        ),
        "provider": download_prefix(
            provider_remote,
            secret,
            partial / f"{args.match}_tracker_box_data.xml.part",
            files[provider_remote]["size"],
            lambda tail: (provider_frame(tail) or 0) > provider_last,
        ),
    }
    gsr_path = output / f"gsr_{stem}_frames_1-{args.last_frame}.csv"
    provider_path = output / f"provider_{stem}_tracking.csv"
    mot_path = output / f"mot_{args.match}.txt"
    gsr = {"remote": gsr_remote, "bytes_read": prefixes["gsr"]} | extract_gsr(
        partial / f"{stem}.json.part", args.last_frame, gsr_path
    )
    provider = {
        "remote": provider_remote,
        "bytes_read": prefixes["provider"],
    } | extract_provider(
        partial / f"{args.match}_tracker_box_data.xml.part",
        args.half,
        provider_last,
        provider_path,
    )
    mot = fetch_whole(secret, mot_remote, mot_path, files[mot_remote])
    clip = None
    if args.mot_clip:
        clip_remote = f"mot/clips/{args.match}.mp4"
        clip_path = output / f"mot_clip_{args.match}.mp4"
        expected = files[clip_remote]
        if not clip_path.exists():
            part = partial / f"mot_clip_{args.match}.mp4.part"
            download_prefix(
                clip_remote, secret, part, expected["size"], lambda _: False
            )
            part.rename(clip_path)
        oid = (expected.get("lfs") or {}).get("oid")
        digest = sha256(clip_path)
        if clip_path.stat().st_size != expected["size"] or (oid and digest != oid):
            raise SystemExit(f"{clip_remote} does not match the pinned release")
        clip = {"remote": clip_remote, "file": clip_path.name, "sha256": digest}
    for record, path in ((gsr, gsr_path), (provider, provider_path), (mot, mot_path)):
        record["file"] = path.name
        record["sha256"] = sha256(path)
        source = files.get(record["remote"]) or {}
        record["source_bytes"] = source.get("size")
        record["source_lfs_sha256"] = (source.get("lfs") or {}).get("oid")
    manifest = {
        "dataset": "SoccerTrack v2",
        "repository": REPOSITORY,
        "revision": REVISION,
        "release": "v1.2",
        "license": "CC BY 4.0",
        "retrieved_at": datetime.now(UTC).isoformat(),
        "match": args.match,
        "half": args.half,
        "requested_last_gsr_frame": args.last_frame,
        "gsr": gsr,
        "provider": provider,
        "mot": mot,
        "mot_clip": clip,
        "notes": [
            "gsr/raw files were read only up to bytes_read (the requested frames); "
            "source checksums refer to the whole published files.",
            "GSR frame k is 1-based video frame k of the half (release v1.2).",
        ],
    }
    (output / f"manifest_{stem}.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    if not args.keep_partial and partial.exists():
        for path in partial.glob("*.part"):
            path.unlink()
        partial.rmdir()
    print(json.dumps({k: manifest[k] for k in ("gsr", "provider", "mot")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
