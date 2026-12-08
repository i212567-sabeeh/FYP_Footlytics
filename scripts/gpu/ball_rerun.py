"""Rerun a match's ball tracking, match events and video exports on another machine.

The jobs run in this process through the normal API, workers and database, with
no Redis or separate worker. Commands, in the order they are used:

  export  on the source machine: one match's database, stored files and the
          detector weights in a tar (every password hash is replaced)
  unpack  on the target machine: unpack that tar into this checkout's storage
  check   check the GPU, ffmpeg, power, settings, database and files
  run     run the jobs and write storage/gpu-runs/<time>/results.md
  pack    pack a run's results and its jobs' files to bring back

docs/GPU_BALL_RERUN.md describes the whole procedure.
"""

import argparse
import base64
import csv
import hashlib
import importlib
import io
import json
import logging
import math
import os
import secrets
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Any
from urllib.parse import quote

PROJECT_ROOT = Path(__file__).resolve().parents[2]
STORAGE = PROJECT_ROOT / "storage"
# Paths in a bundle, such as storage/raw/..., are relative to STORAGE.parent.
DATABASE = STORAGE / "footlytics.db"
RUNS = STORAGE / "gpu-runs"
# Written by unpack. check and run refuse a storage folder without it, so run
# never adds jobs to a database that was not unpacked from a bundle.
BUNDLE_MANIFEST = RUNS / "bundle-manifest.json"
BUNDLE_FORMAT = 1
CHUNK_BYTES = 1 << 20
MIN_FREE_BYTES = 3 * 1024**3
ACTIVE = ("queued", "running")
DONE = ("completed", "completed_with_warnings")
# Source-video pixel positions of the objects that held earlier ball tracks of
# a match. The share of a track within NEAR_PX of one shows whether it is back.
NEAR_PX = 15.0
KNOWN_OBJECTS = {
    5: {
        "spare ball beside the pitch (held job 29)": (2050.0, 587.0),
        "object 1.3 m beyond the near touchline (held job 33)": (3143.0, 472.0),
    },
}
# Settings that change what the jobs find or draw; check expects their defaults.
MEASURED_PREFIXES = ("ball_", "event_", "video_export_")
MEASURED_NAMES = ("yolo_model", "pitch_boundary_tolerance_metres")
CROP_HALF_PX = 80
CROP_SCALE = 3
POWER_ONLINE = (
    "(Get-CimInstance -Namespace root/wmi -ClassName BatteryStatus "
    "-ErrorAction SilentlyContinue).PowerOnline"
)
# Asks Windows not to sleep (ES_CONTINUOUS | ES_SYSTEM_REQUIRED) until this
# script closes the PowerShell process's input, which also happens if it dies.
KEEP_AWAKE = """
$api = Add-Type -PassThru -Name Power -Namespace BallRerun -MemberDefinition '[DllImport("kernel32.dll")] public static extern uint SetThreadExecutionState(uint flags);'
[void]$api::SetThreadExecutionState([uint32]2147483649)
[void][Console]::In.ReadToEnd()
"""  # noqa: E501

logger = logging.getLogger("ball_rerun")


class Stop(Exception):
    """A step cannot go on; the message says why and what to do."""


def require(condition: object, message: str) -> None:
    if not condition:
        raise Stop(message)


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK_BYTES), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(
        f"file:{quote(path.as_posix())}?mode=ro", uri=True, timeout=10
    )


def use_local_storage() -> None:
    """Point the app at this checkout's storage before it first reads its settings.

    The signing key exists only in this process, which signs its own requests.
    """
    os.environ["DATABASE_URL"] = f"sqlite:///{DATABASE.as_posix()}"
    os.environ["STORAGE_DIR"] = str(STORAGE)
    os.environ["JWT_SECRET"] = secrets.token_urlsafe(48)
    backend = str(PROJECT_ROOT / "backend")
    if backend not in sys.path:
        sys.path.insert(0, backend)


def command_output(command: list[str] | None) -> str:
    if command is None:
        return ""
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=120, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout if result.returncode == 0 else ""


def git(*arguments: str) -> str | None:
    output = command_output(["git", "-C", str(PROJECT_ROOT), *arguments])
    return output.strip() or None


def code_state() -> dict[str, Any]:
    status = git("status", "--porcelain", "--untracked-files=no")
    return {
        "commit": git("rev-parse", "HEAD"),
        "branch": git("branch", "--show-current"),
        "modified_tracked_files": len(status.splitlines()) if status else 0,
    }


def powershell(script: str) -> list[str] | None:
    """A Windows PowerShell command line, or None where there is none (not WSL)."""
    executable = shutil.which("powershell.exe")
    if executable is None:
        return None
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return [executable, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded]


def package_version(*names: str) -> str | None:
    for name in names:
        try:
            return metadata.version(name)
        except metadata.PackageNotFoundError:
            continue
    return None


def alembic_head() -> str:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    config = Config(str(PROJECT_ROOT / "backend" / "alembic.ini"))
    return ScriptDirectory.from_config(config).get_current_head()


def admin_user() -> int | None:
    with closing(read_only(DATABASE)) as db:
        row = db.execute(
            "select users.id from users"
            " join user_roles on user_roles.user_id = users.id"
            " join roles on roles.id = user_roles.role_id"
            " where roles.name = 'admin' and users.is_active"
            " order by users.id limit 1"
        ).fetchone()
    return row[0] if row else None


def anonymous(info: tarfile.TarInfo) -> tarfile.TarInfo:
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    return info


# --- export (source machine) ------------------------------------------------


def match_files(match_id: int) -> list[Path]:
    """Every stored file of the match: video, tracks, analytics, ball, events..."""
    files: list[Path] = []
    for category in sorted(STORAGE.iterdir()):
        folder = category / "matches" / str(match_id)
        if category.name.startswith(".") or not folder.is_dir():
            continue
        files.extend(
            sorted(p for p in folder.rglob("*") if p.is_file() and p.name != ".gitkeep")
        )
    return files


def manifest_entry(path: Path) -> dict[str, Any]:
    stat = path.stat()
    return {
        "path": path.relative_to(STORAGE.parent).as_posix(),
        "size": stat.st_size,
        "mtime_ns": stat.st_mtime_ns,
        "sha256": sha256(path),
    }


def copy_database(source: Path, copy: Path, match_id: int) -> str:
    """A consistent copy of the database without password hashes; its revision."""
    from app.auth.passwords import hash_password

    with closing(read_only(source)) as live, closing(sqlite3.connect(copy)) as target:
        live.backup(target)
    with closing(sqlite3.connect(copy)) as db:
        revision = db.execute("select version_num from alembic_version").fetchone()[0]
        head = alembic_head()
        require(
            revision == head,
            f"The database is at {revision}, but this checkout's migrations end "
            f"at {head}",
        )
        active = db.execute(
            "select count(*) from processing_jobs where match_id = ? and status in"
            " (?, ?)",
            (match_id, *ACTIVE),
        ).fetchone()[0]
        require(active == 0, f"Match {match_id} has a queued or running job")
        # The bundle leaves this machine, so no password hash goes with it: each
        # becomes the hash of a random password that nobody knows. Reviewed
        # signup requests hold none.
        db.execute("pragma secure_delete = on")
        for table in ("users", "signup_requests"):
            held = f"select id from {table} where hashed_password is not null"
            for (row_id,) in db.execute(held).fetchall():
                db.execute(
                    f"update {table} set hashed_password = ? where id = ?",
                    (hash_password(secrets.token_urlsafe(32)), row_id),
                )
        db.commit()
        db.execute("vacuum")
        integrity = db.execute("pragma integrity_check").fetchone()[0]
        require(integrity == "ok", f"The database copy is damaged: {integrity}")
    return revision


def export(args: argparse.Namespace) -> int:
    source = Path(args.database).resolve()
    output = Path(args.output).resolve()
    require(source.is_file(), f"No database at {source}")
    require(not output.exists(), f"{output} already exists: choose another name")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as folder:
        copy = Path(folder) / "footlytics.db"
        revision = copy_database(source, copy, args.match)
        with closing(sqlite3.connect(copy)) as db:
            video = db.execute(
                "select relative_storage_path from match_videos"
                " where match_id = ? and is_active",
                (args.match,),
            ).fetchone()
        require(video is not None, f"Match {args.match} has no current video")
        files = match_files(args.match)
        require(STORAGE / video[0] in files, f"The video {video[0]} is missing")
        model = STORAGE / "models" / args.model
        require(model.is_file(), f"No detector weights at {model}")
        entries = [manifest_entry(path) for path in [*files, model]]
        database = {
            "path": DATABASE.relative_to(STORAGE.parent).as_posix(),
            "size": copy.stat().st_size,
            "sha256": sha256(copy),
        }
        manifest = {
            "format": BUNDLE_FORMAT,
            "match_id": args.match,
            "created_at": now(),
            "code": code_state(),
            "alembic_revision": revision,
            "source_database_sha256": sha256(source),
            "database": database,
            "files": entries,
        }
        partial = output.with_name(output.name + ".partial")
        with tarfile.open(partial, "w", format=tarfile.PAX_FORMAT) as bundle:
            data = json.dumps(manifest, indent=2).encode("utf-8")
            info = tarfile.TarInfo("manifest.json")
            info.size, info.mtime = len(data), int(time.time())
            bundle.addfile(info, io.BytesIO(data))
            for entry in entries:
                bundle.add(
                    STORAGE.parent / entry["path"],
                    arcname=entry["path"],
                    recursive=False,
                    filter=anonymous,
                )
            # Last, so an interrupted unpack leaves no database behind.
            bundle.add(copy, arcname=database["path"], filter=anonymous)
        os.replace(partial, output)
    size = output.stat().st_size / 1024**2
    print(f"Wrote {output} ({size:.0f} MB): match {args.match}, {len(entries)} files")
    print("and the database without password hashes. It still holds the video,")
    print("user emails and match data: keep it private and out of Git.")
    return 0


# --- unpack (target machine) ------------------------------------------------


def write_checked(source: io.BufferedReader, target: Path, entry: dict) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".partial")
    digest = hashlib.sha256()
    with partial.open("wb") as handle:
        for chunk in iter(lambda: source.read(CHUNK_BYTES), b""):
            digest.update(chunk)
            handle.write(chunk)
    if digest.hexdigest() != entry["sha256"]:
        partial.unlink()
        raise Stop(f"{entry['path']} is damaged in the bundle: copy the bundle again")
    os.replace(partial, target)
    if "mtime_ns" in entry:
        # Saved results name their input files by size and modification time,
        # so each time must equal the source's to the nanosecond.
        os.utime(target, ns=(entry["mtime_ns"], entry["mtime_ns"]))
        require(
            target.stat().st_mtime_ns == entry["mtime_ns"],
            f"This file system cannot keep {entry['path']}'s modification time: "
            "use a folder inside WSL, such as ~/footlytics-ball-rerun",
        )


def unpack(args: argparse.Namespace) -> int:
    path = Path(args.bundle).resolve()
    require(path.is_file(), f"No bundle at {path}")
    require(
        not DATABASE.exists(),
        f"{DATABASE} already exists, and unpack never replaces a database: "
        "see 'If something fails' in docs/GPU_BALL_RERUN.md",
    )
    with tarfile.open(path) as bundle:
        try:
            manifest = json.load(bundle.extractfile("manifest.json"))
        except KeyError as error:
            raise Stop(f"{path} is not a bundle made by export") from error
        require(
            manifest.get("format") == BUNDLE_FORMAT,
            "The bundle was made by another version of this script",
        )
        expected = {e["path"]: e for e in [*manifest["files"], manifest["database"]]}
        written: set[str] = set()
        for member in bundle:
            if member.name == "manifest.json":
                continue
            entry = expected.get(member.name)
            require(
                entry is not None and member.isfile(),
                f"Unexpected bundle entry {member.name!r}",
            )
            target = (STORAGE.parent / member.name).resolve()
            require(
                target.is_relative_to(STORAGE.resolve()),
                f"Bundle entry outside storage: {member.name!r}",
            )
            write_checked(bundle.extractfile(member), target, entry)
            written.add(member.name)
        missing = sorted(set(expected) - written)
        require(not missing, f"The bundle lacks {len(missing)} files: {missing[:3]}")
    RUNS.mkdir(parents=True, exist_ok=True)
    BUNDLE_MANIFEST.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    code = manifest["code"]
    print(
        f"Unpacked match {manifest['match_id']}: {len(manifest['files'])} files and "
        f"the database, checksums verified and modification times restored."
    )
    print(f"Bundle made {manifest['created_at']} from commit {code['commit']}.")
    print("Next: python scripts/gpu/ball_rerun.py check")
    return 0


# --- check ------------------------------------------------------------------


@dataclass
class Checks:
    failures: list[str] = field(default_factory=list)
    facts: dict[str, Any] = field(default_factory=dict)

    def ok(self, label: str, detail: str) -> None:
        print(f"  ok    {label}: {detail}")

    def note(self, label: str, detail: str) -> None:
        print(f"  note  {label}: {detail}")

    def fail(self, label: str, detail: str) -> None:
        print(f"  FAIL  {label}: {detail}")
        self.failures.append(f"{label}: {detail}")


def check_gpu(checks: Checks, settings: Any, allow_cpu: bool) -> None:
    from app.cv.detector import DetectionError, select_device

    try:
        import torch
    except ImportError as error:
        checks.fail("PyTorch", f"cannot be imported ({error}): see step 3")
        return
    gpu: dict[str, Any] = {
        "torch": torch.__version__,
        "torch_cuda": torch.version.cuda,
        "cuda_available": torch.cuda.is_available(),
    }
    checks.facts["gpu"] = gpu
    if gpu["cuda_available"]:
        try:
            gpu["name"] = torch.cuda.get_device_name(0)
            memory = torch.cuda.get_device_properties(0).total_memory
            gpu["memory_gb"] = round(memory / 1024**3, 1)
            sample = torch.randn((256, 256), device="cuda")
            float((sample @ sample)[0, 0])
            torch.cuda.synchronize()
        except RuntimeError as error:
            checks.fail("GPU", f"CUDA is present but cannot run: {error}")
            return
    try:
        gpu["device"] = select_device(settings.device, gpu["cuda_available"])
    except DetectionError as error:
        checks.fail("Detector device", str(error))
        return
    detail = (
        f"{gpu['device']} ({gpu.get('name', 'no CUDA GPU')}), PyTorch "
        f"{gpu['torch']}, CUDA {gpu['torch_cuda']}"
    )
    if gpu["device"].startswith("cuda"):
        checks.ok("Detector device", detail)
    elif allow_cpu:
        checks.note("Detector device", f"{detail}; the CPU (--allow-cpu)")
    else:
        checks.fail(
            "Detector device",
            f"{detail}. Install the CUDA build of PyTorch "
            "(docs/GPU_BALL_RERUN.md, step 3)",
        )


def check_ffmpeg(checks: Checks, settings: Any) -> None:
    executable = shutil.which(settings.ffmpeg_path)
    if executable is None:
        checks.fail(
            "ffmpeg", f"{settings.ffmpeg_path!r} not found: sudo apt-get install ffmpeg"
        )
        return
    version = command_output([executable, "-hide_banner", "-version"])
    encoders = command_output([executable, "-hide_banner", "-encoders"])
    checks.facts["ffmpeg"] = version.splitlines()[0] if version else executable
    if " libx264 " in encoders:
        checks.ok("ffmpeg", f"{checks.facts['ffmpeg']}, with libx264")
    else:
        checks.fail(
            "ffmpeg",
            "no libx264 encoder: the exports would be MPEG-4 Part 2, not H.264 "
            "like the earlier ones",
        )


def check_power(checks: Checks, allow_battery: bool) -> None:
    values = command_output(powershell(POWER_ONLINE)).split()
    checks.facts["mains_power"] = (
        None if not values else all(value == "True" for value in values)
    )
    if checks.facts["mains_power"] is None:
        checks.note("Power", "unknown: make sure the charger is connected")
    elif checks.facts["mains_power"]:
        checks.ok("Power", "on mains power")
    else:
        report = checks.note if allow_battery else checks.fail
        report("Power", "on battery: connect the charger (or pass --allow-battery)")


def check_settings(checks: Checks, settings: Any, allow_custom: bool) -> None:
    measured: dict[str, Any] = {}
    changed: dict[str, Any] = {}
    for name, info in type(settings).model_fields.items():
        if not (name.startswith(MEASURED_PREFIXES) or name in MEASURED_NAMES):
            continue
        measured[name] = getattr(settings, name)
        if info.default_factory is None and measured[name] != info.default:
            changed[name] = {"value": measured[name], "default": info.default}
    checks.facts["settings"] = measured
    checks.facts["changed_settings"] = changed
    if not changed:
        checks.ok("Settings", f"all {len(measured)} ball, event and export defaults")
    elif allow_custom:
        checks.note(
            "Settings", f"changed: {', '.join(changed)} (--allow-custom-settings)"
        )
    else:
        checks.fail(
            "Settings",
            f"changed: {', '.join(changed)}. Remove them from .env and the environment",
        )


def check_disk(checks: Checks) -> None:
    free = shutil.disk_usage(STORAGE if STORAGE.exists() else PROJECT_ROOT).free
    detail = f"{free / 1024**3:.1f} GB free"
    if free >= MIN_FREE_BYTES:
        checks.ok("Disk", detail)
    else:
        checks.fail("Disk", f"{detail}; the run needs about 3 GB")


def check_database(checks: Checks, match_id: int) -> bool:
    if not DATABASE.is_file():
        checks.fail("Database", f"{DATABASE} does not exist: run unpack first")
        return False
    if not BUNDLE_MANIFEST.is_file():
        checks.fail(
            "Database",
            "this storage was not made by unpack, and run adds jobs to no other "
            "database",
        )
        return False
    head = alembic_head()
    with closing(read_only(DATABASE)) as db:
        revision = db.execute("select version_num from alembic_version").fetchone()[0]
        integrity = db.execute("pragma quick_check").fetchone()[0]
        video = db.execute(
            "select relative_storage_path, width, height, fps, duration_seconds"
            " from match_videos where match_id = ? and is_active",
            (match_id,),
        ).fetchone()
        active = db.execute(
            "select count(*) from processing_jobs where match_id = ? and status in"
            " (?, ?)",
            (match_id, *ACTIVE),
        ).fetchone()[0]
    failures = len(checks.failures)
    if revision != head:
        checks.fail(
            "Database",
            f"at {revision}, but this checkout's migrations end at {head}: check "
            "out the branch named in docs/GPU_BALL_RERUN.md",
        )
    if integrity != "ok":
        checks.fail("Database", f"damaged: {integrity}")
    if video is None:
        checks.fail("Database", f"match {match_id} has no current video")
    else:
        path, width, height, fps, seconds = video
        checks.facts["video"] = {
            "path": path,
            "width": width,
            "height": height,
            "fps": fps,
            "seconds": seconds,
        }
        if not (STORAGE / path).is_file():
            checks.fail("Video", f"{path} is missing: unpack again")
    if active:
        checks.fail(
            "Jobs",
            f"match {match_id} has {active} queued or running job(s) from an "
            "interrupted run: see 'If something fails' in docs/GPU_BALL_RERUN.md",
        )
    if admin_user() is None:
        checks.fail("Database", "it has no active administrator")
    if len(checks.failures) > failures:
        return False
    checks.ok(
        "Database",
        f"{revision}; match {match_id} has a {width}x{height} video of "
        f"{seconds:.0f} s and no active job",
    )
    return True


def check_files(checks: Checks, match_id: int) -> None:
    manifest = json.loads(BUNDLE_MANIFEST.read_text(encoding="utf-8"))
    checks.facts["bundle"] = {
        key: manifest[key]
        for key in ("created_at", "code", "match_id", "source_database_sha256")
    }
    if manifest["match_id"] != match_id:
        checks.fail("Files", f"the bundle holds match {manifest['match_id']}")
        return
    differing = []
    for entry in manifest["files"]:
        try:
            stat = (STORAGE.parent / entry["path"]).stat()
        except FileNotFoundError:
            differing.append(entry["path"])
            continue
        if (stat.st_size, stat.st_mtime_ns) != (entry["size"], entry["mtime_ns"]):
            differing.append(entry["path"])
    if differing:
        checks.fail(
            "Files",
            f"{len(differing)} unpacked files are missing or changed, such as "
            f"{differing[0]}",
        )
    else:
        checks.ok(
            "Files",
            f"{len(manifest['files'])} files with the source's sizes and times",
        )


def check_saved_ball(checks: Checks, settings: Any, match_id: int) -> None:
    with app_client(settings, InlineQueue()) as api:
        response = api.get(f"/api/matches/{match_id}/ball")
    if response.status_code == 200:
        checks.ok("Saved results", "the current ball result reads as current")
    else:
        checks.fail(
            "Saved results",
            f"the current ball result does not read (HTTP {response.status_code}: "
            f"{response.text[:300]}), so the files do not match the database",
        )


def run_checks(args: argparse.Namespace) -> Checks:
    from app.core.config import get_settings

    settings = get_settings()
    checks = Checks()
    checks.facts["python"] = sys.version.split()[0]
    checks.facts["ultralytics"] = package_version(
        "ultralytics-opencv-headless", "ultralytics"
    )
    checks.facts["opencv"] = package_version("opencv-python-headless", "opencv-python")
    print("Checks:")
    check_gpu(checks, settings, args.allow_cpu)
    check_ffmpeg(checks, settings)
    check_power(checks, args.allow_battery)
    check_settings(checks, settings, args.allow_custom_settings)
    check_disk(checks)
    if check_database(checks, args.match):
        check_files(checks, args.match)
        if not checks.failures:
            check_saved_ball(checks, settings, args.match)
    return checks


def check(args: argparse.Namespace) -> int:
    checks = run_checks(args)
    if checks.failures:
        print(f"{len(checks.failures)} check(s) failed.")
        return 1
    print("All checks passed.")
    return 0


# --- run --------------------------------------------------------------------


class InlineQueue:
    """Stands in for Redis: the API queues a job here, then this process runs it."""

    def __init__(self) -> None:
        self.queued: list[tuple[int, int]] = []

    def _queue(self, job_id: int, attempt: int, *_: object, **__: object) -> None:
        self.queued.append((job_id, attempt))

    enqueue_ball_tracking = _queue
    enqueue_match_events = _queue
    enqueue_video_export = _queue

    def discard(self, rq_job_id: str) -> None:
        """Nothing to remove: a job queued here exists only in this process."""


class Api:
    """The app in this process, signed in as the database's first administrator.

    Every request gets a new token, because a run can outlast one.
    """

    def __init__(self, client: Any, settings: Any, user_id: int) -> None:
        from app.auth.tokens import create_access_token

        self._client = client
        self._token = lambda: create_access_token(user_id, settings)

    def get(self, path: str, **options: Any) -> Any:
        headers = {"Authorization": f"Bearer {self._token()}"}
        return self._client.get(path, headers=headers, **options)

    def post(self, path: str, **options: Any) -> Any:
        headers = {"Authorization": f"Bearer {self._token()}"}
        return self._client.post(path, headers=headers, **options)


@contextmanager
def app_client(settings: Any, queue: InlineQueue) -> Iterator[Api]:
    from fastapi.testclient import TestClient

    from app.main import create_app
    from app.services.system_status import WorkerAvailability, get_worker_status
    from app.workers.queue import get_job_queue

    user_id = admin_user()
    require(user_id is not None, "The database has no active administrator")
    application = create_app(settings)
    idle = WorkerAvailability(
        redis="ok", workers=1, busy=0, last_heartbeat_age_seconds=1.0
    )
    # The jobs run in this process: one idle worker, and a queue in memory.
    application.dependency_overrides[get_worker_status] = lambda: lambda: idle
    application.dependency_overrides[get_job_queue] = lambda: queue
    with TestClient(application) as client:
        yield Api(client, settings, user_id)


@dataclass(frozen=True)
class Step:
    name: str
    title: str
    endpoint: str  # Under /api/matches/<id>/jobs/
    worker: str  # module:function under app.workers
    summary: str  # The job field that holds the step's summary
    params: dict[str, str] = field(default_factory=dict)
    settings: dict[str, Any] = field(default_factory=dict)


STEPS = (
    # Job 33's settings on this machine, so the filter's effect is measured on
    # one machine and not mixed with CPU and GPU differences.
    Step(
        "ball_control",
        "Ball tracking, stationary filter off",
        "ball-tracking",
        "ball_tracking:track_match_ball",
        "ball_summary",
        settings={"ball_stationary_seconds": 0},
    ),
    Step(
        "ball",
        "Ball tracking, stationary filter on",
        "ball-tracking",
        "ball_tracking:track_match_ball",
        "ball_summary",
    ),
    # The events and the trail use the newest ball result: the one just above.
    Step(
        "events",
        "Match events",
        "match-events",
        "match_events:infer_match_events",
        "event_summary",
    ),
    Step(
        "export_trail",
        "Annotated video with the ball trail",
        "video-export",
        "video_export:export_video",
        "export_summary",
        params={"ball_trail": "true"},
    ),
    Step(
        "export_plain",
        "Annotated video without the ball trail",
        "video-export",
        "video_export:export_video",
        "export_summary",
    ),
)


@contextmanager
def progress_log(job_id: int, title: str, every: float = 60) -> Iterator[None]:
    """Log the job's progress each minute while its worker runs in this thread."""
    done = threading.Event()

    def report() -> None:
        last = None
        while not done.wait(every):
            try:
                with closing(read_only(DATABASE)) as db:
                    row = db.execute(
                        "select progress_percent, current_stage from processing_jobs"
                        " where id = ?",
                        (job_id,),
                    ).fetchone()
            except sqlite3.Error:
                continue
            if row and row != last:
                logger.info("%s: %s %% (%s)", title, *row)
                last = row

    thread = threading.Thread(target=report, daemon=True)
    thread.start()
    try:
        yield
    finally:
        done.set()
        thread.join()


@contextmanager
def keep_awake(enabled: bool) -> Iterator[bool]:
    command = powershell(KEEP_AWAKE) if enabled else None
    process = None
    if command is not None:
        try:
            process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            process = None
    try:
        yield process is not None
    finally:
        if process is not None:
            process.stdin.close()
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()


def artifact_path(job_id: int) -> str | None:
    with closing(read_only(DATABASE)) as db:
        row = db.execute(
            "select artifact_relative_path from processing_jobs where id = ?",
            (job_id,),
        ).fetchone()
    return row[0] if row else None


def latest_done(match_id: int, job_type: str, column: str) -> dict[str, Any] | None:
    """The match's newest completed job of a type, as the database holds it."""
    with closing(read_only(DATABASE)) as db:
        row = db.execute(
            f"select id, status, warning_message, {column}, artifact_relative_path"
            " from processing_jobs where match_id = ? and job_type = ?"
            " and status in (?, ?) order by id desc limit 1",
            (match_id, job_type, *DONE),
        ).fetchone()
    if row is None:
        return None
    job_id, status, warning, summary, artifact = row
    return {
        "job_id": job_id,
        "status": status,
        "warning": warning,
        "summary": json.loads(summary) if summary else None,
        "artifact": artifact,
    }


def share_near(points: list[tuple[float, float, float]], x: float, y: float) -> float:
    if not points:
        return 0.0
    near = sum(math.hypot(px - x, py - y) <= NEAR_PX for _, px, py in points)
    return near / len(points)


def busiest_spot(points: list[tuple[float, float, float]]) -> dict[str, Any] | None:
    """Where the track spent most of its time: the share within NEAR_PX of it."""
    if not points:
        return None
    cells = Counter((round(x / NEAR_PX), round(y / NEAR_PX)) for _, x, y in points)
    (cx, cy), _ = cells.most_common(1)[0]
    near = [
        (x, y)
        for _, x, y in points
        if abs(round(x / NEAR_PX) - cx) <= 1 and abs(round(y / NEAR_PX) - cy) <= 1
    ]
    x = statistics.median(px for px, _ in near)
    y = statistics.median(py for _, py in near)
    times = [t for t, px, py in points if math.hypot(px - x, py - y) <= NEAR_PX]
    return {
        "pixel_x": round(x, 1),
        "pixel_y": round(y, 1),
        "share": round(len(times) / len(points), 4),
        "first_seconds": min(times) if times else None,
    }


def track_metrics(artifact: str, match_id: int) -> dict[str, Any]:
    with (STORAGE / artifact / "ball_positions.csv").open(newline="") as handle:
        rows = list(csv.DictReader(handle))
    located = [row for row in rows if row["state"] in ("detected", "interpolated")]
    points = [
        (
            float(row["timestamp_seconds"]),
            float(row["pixel_x"]),
            float(row["pixel_y"]),
        )
        for row in located
    ]
    return {
        "rows": len(rows),
        "states": dict(Counter(row["state"] for row in rows)),
        "pitch_status": dict(Counter(row["pitch_status"] for row in located)),
        "at_known_objects": {
            label: round(share_near(points, *point), 4)
            for label, point in KNOWN_OBJECTS.get(match_id, {}).items()
        },
        "busiest_spot": busiest_spot(points),
    }


def crop_spots(record: dict[str, Any]) -> list[dict[str, Any]]:
    """The new track's busiest spot, then the three spots the filter dropped most."""
    spots = []
    busiest = (record.get("track") or {}).get("busiest_spot")
    if busiest and busiest["first_seconds"] is not None:
        spots.append(
            {
                "label": "busiest spot of the new track",
                "pixel_x": busiest["pixel_x"],
                "pixel_y": busiest["pixel_y"],
                "seconds": busiest["first_seconds"],
            }
        )
    dropped = (record.get("summary") or {}).get("stationary_spots") or []
    for number, spot in enumerate(dropped[:3], 1):
        spots.append(
            {
                "label": f"dropped stationary spot {number}",
                "pixel_x": spot["pixel_x"],
                "pixel_y": spot["pixel_y"],
                "seconds": spot["first_seconds"],
            }
        )
    return spots


def save_crops(video: Path, spots: list[dict], folder: Path) -> list[dict[str, Any]]:
    import cv2

    capture = cv2.VideoCapture(str(video))
    saved = []
    try:
        for number, spot in enumerate(spots, 1):
            capture.set(cv2.CAP_PROP_POS_MSEC, spot["seconds"] * 1000)
            ok, frame = capture.read()
            if not ok:
                continue
            x, y = round(spot["pixel_x"]), round(spot["pixel_y"])
            left, top = max(0, x - CROP_HALF_PX), max(0, y - CROP_HALF_PX)
            crop = frame[top : y + CROP_HALF_PX, left : x + CROP_HALF_PX]
            crop = cv2.resize(
                crop,
                None,
                fx=CROP_SCALE,
                fy=CROP_SCALE,
                interpolation=cv2.INTER_CUBIC,
            )
            centre = ((x - left) * CROP_SCALE, (y - top) * CROP_SCALE)
            cv2.circle(crop, centre, int(NEAR_PX * CROP_SCALE), (0, 0, 255), 2)
            name = f"crop-{number}.png"
            cv2.imwrite(str(folder / name), crop)
            saved.append({**spot, "file": name})
    finally:
        capture.release()
    return saved


def run_step(
    api: Api, queue: InlineQueue, settings: Any, step: Step, match_id: int
) -> dict[str, Any]:
    record: dict[str, Any] = {"step": step.name, "title": step.title, "ok": False}
    previous = {name: getattr(settings, name) for name in step.settings}
    try:
        for name, value in step.settings.items():
            setattr(settings, name, value)
        path = f"/api/matches/{match_id}/jobs/{step.endpoint}"
        response = api.post(path, params=step.params)
        if response.status_code != 202:
            record["error"] = f"HTTP {response.status_code}: {response.text[:2000]}"
            return record
        job_id = response.json()["id"]
        queued, attempt = queue.queued.pop()
        require(queued == job_id, f"Job {job_id} was queued as {queued}")
        record["job_id"] = job_id
        module, function = step.worker.split(":")
        worker = getattr(importlib.import_module(f"app.workers.{module}"), function)
        logger.info("%s: job %s started", step.title, job_id)
        started = time.monotonic()
        with progress_log(job_id, step.title):
            try:
                worker(job_id, attempt)
            except Exception:
                # The worker has already marked the job failed, with its reason.
                logger.exception("%s: job %s raised", step.title, job_id)
        record["seconds"] = round(time.monotonic() - started, 1)
        job = api.get(f"/api/jobs/{job_id}").json()
        record.update(
            status=job["status"],
            warning=job["warning_message"],
            error=job["error_message"],
            started_at=job["started_at"],
            finished_at=job["finished_at"],
            summary=job[step.summary],
            artifact=artifact_path(job_id),
        )
        record["ok"] = job["status"] in DONE
        if record["ok"] and step.summary == "ball_summary":
            record["track"] = track_metrics(record["artifact"], match_id)
        minutes = record["seconds"] / 60
        logger.info(
            "%s: job %s %s, %.1f min", step.title, job_id, job["status"], minutes
        )
    finally:
        for name, value in previous.items():
            setattr(settings, name, value)
    return record


def save(folder: Path, results: dict[str, Any]) -> None:
    text = json.dumps(results, indent=2, default=str)
    (folder / "results.json").write_text(text, encoding="utf-8")
    (folder / "results.md").write_text(render(results), encoding="utf-8")


def run(args: argparse.Namespace) -> int:
    checks = run_checks(args)
    if checks.failures:
        print("Nothing was run: fix the failed checks above first.")
        return 1
    from app.core.config import get_settings

    settings = get_settings()
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    folder = RUNS / stamp
    folder.mkdir(parents=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[
            logging.StreamHandler(),
            logging.FileHandler(folder / "run.log", encoding="utf-8"),
        ],
        force=True,
    )
    steps = STEPS if not args.skip_control else STEPS[1:]
    before = {
        "ball": latest_done(args.match, "ball_tracking", "ball_summary"),
        "events": latest_done(args.match, "match_events", "event_summary"),
    }
    if before["ball"] and before["ball"]["artifact"]:
        before["ball"]["track"] = track_metrics(before["ball"]["artifact"], args.match)
    results: dict[str, Any] = {
        "run": stamp,
        "match_id": args.match,
        "started_at": now(),
        "environment": checks.facts,
        "code": code_state(),
        "planned_steps": [step.name for step in steps],
        "before": before,
        "steps": [],
    }
    save(folder, results)
    logger.info("Run %s: %s", stamp, ", ".join(step.title for step in steps))
    queue = InlineQueue()
    with (
        keep_awake(not args.no_keep_awake) as awake,
        app_client(settings, queue) as api,
    ):
        results["kept_awake"] = awake
        for step in steps:
            record = run_step(api, queue, settings, step, args.match)
            results["steps"].append(record)
            save(folder, results)
            if not record["ok"]:
                logger.error("%s failed: %s", step.title, record.get("error"))
                break
    ball = next((s for s in results["steps"] if s["step"] == "ball" and s["ok"]), None)
    if ball:
        video = STORAGE / checks.facts["video"]["path"]
        results["crops"] = save_crops(video, crop_spots(ball), folder)
    results["finished_at"] = now()
    results["ok"] = len(results["steps"]) == len(steps) and all(
        step["ok"] for step in results["steps"]
    )
    save(folder, results)
    print(f"Results: {folder / 'results.md'}")
    return 0 if results["ok"] else 1


# --- results.md -------------------------------------------------------------


def percent(value: float | None) -> str:
    return "n/a" if value is None else f"{100 * value:.1f} %"


def cell(value: object) -> str:
    return "n/a" if value is None else str(value).replace("|", "/").replace("\n", " ")


def table(header: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(header) + " |", "|" + " --- |" * len(header)]
    lines += ["| " + " | ".join(cell(value) for value in row) + " |" for row in rows]
    return [*lines, ""]


def ball_table(columns: list[tuple[str, dict]], match_id: int) -> list[str]:
    def values(get: Callable[[dict, dict], object]) -> list[object]:
        return [get(column.get("summary") or {}, column) for _, column in columns]

    def on_pitch(summary: dict, _: dict) -> str:
        mapped = summary.get("mapped_frames")
        if not mapped:
            return "n/a"
        inside = summary["inside_frames"]
        return f"{inside} of {mapped} ({percent(inside / mapped)})"

    def stationary(summary: dict, _: dict) -> str:
        if summary.get("stationary_seconds") is None:
            return "no filter yet"
        if not summary["stationary_seconds"]:
            return "filter off"
        return (
            f"{summary['stationary_candidates']} ({summary['stationary_seconds']:g} s)"
        )

    def busiest(_: dict, column: dict) -> str:
        spot = (column.get("track") or {}).get("busiest_spot")
        if not spot:
            return "n/a"
        return (
            f"({spot['pixel_x']:.0f}, {spot['pixel_y']:.0f}): {percent(spot['share'])}"
        )

    rows = [
        ["Job", *values(lambda _, c: f"{c['job_id']} ({c['status']})")],
        ["Device", *values(lambda s, _: s.get("device"))],
        ["Processed frames", *values(lambda s, _: s.get("processed_frames"))],
        [
            "Detected / interpolated / missing frames",
            *values(
                lambda s, _: (
                    f"{s.get('detected_frames')} / "
                    f"{s.get('interpolated_frames')} / {s.get('missing_frames')}"
                )
            ),
        ],
        ["Coverage", *values(lambda s, _: percent(s.get("coverage")))],
        ["Located positions on the pitch", *values(on_pitch)],
        [
            "Candidates the tracker chose from",
            *values(lambda s, _: s.get("total_candidates")),
        ],
        ["Dropped off the pitch", *values(lambda s, _: s.get("off_pitch_candidates"))],
        ["Dropped at stationary spots", *values(stationary)],
    ]
    for label in KNOWN_OBJECTS.get(match_id, {}):
        rows.append(
            [
                f"Track at the {label}",
                *values(
                    lambda _, c, label=label: percent(
                        (c.get("track") or {}).get("at_known_objects", {}).get(label)
                    )
                ),
            ]
        )
    rows.append([f"Busiest {NEAR_PX:g} px spot of the track", *values(busiest)])
    rows.append(["Warning", *values(lambda _, c: c.get("warning") or "none")])
    return table(["", *(title for title, _ in columns)], rows)


def render(results: dict[str, Any]) -> str:
    match_id = results["match_id"]
    facts = results["environment"]
    gpu = facts.get("gpu", {})
    code = results["code"]
    bundle = facts.get("bundle", {})
    steps = {step["step"]: step for step in results["steps"]}
    lines = [
        f"# Ball rerun of match {match_id}, {results['run']}",
        "",
        f"Started {results['started_at']}, finished "
        f"{results.get('finished_at', '(still running or stopped)')}. "
        "Ball tracking, possession, passes and shots are experimental and "
        "unvalidated: look at the crops before trusting a track.",
        "",
        "## Machine and code",
        "",
    ]
    lines += table(
        ["Item", "Value"],
        [
            ["GPU", f"{gpu.get('name', 'none')} ({gpu.get('memory_gb', '?')} GB)"],
            ["PyTorch", f"{gpu.get('torch')} (CUDA {gpu.get('torch_cuda')})"],
            [
                "Ultralytics, OpenCV",
                f"{facts.get('ultralytics')}, {facts.get('opencv')}",
            ],
            ["ffmpeg", facts.get("ffmpeg")],
            ["Mains power at the start", facts.get("mains_power")],
            ["Kept awake", results.get("kept_awake")],
            [
                "Code",
                f"{code['commit']} on {code['branch']}, "
                f"{code['modified_tracked_files']} modified tracked files",
            ],
            [
                "Bundle",
                f"made {bundle.get('created_at')} from "
                f"{(bundle.get('code') or {}).get('commit')}",
            ],
            [
                "Changed settings",
                ", ".join(facts.get("changed_settings", {})) or "none",
            ],
        ],
    )
    lines += ["## Jobs", ""]
    lines += table(
        ["Step", "Job", "Status", "Minutes", "Warning or error"],
        [
            [
                step["title"],
                step.get("job_id"),
                step.get("status", "not started"),
                f"{step['seconds'] / 60:.1f}" if "seconds" in step else None,
                step.get("error") or step.get("warning") or "",
            ]
            for step in results["steps"]
        ],
    )
    columns = []
    if results["before"].get("ball"):
        before = results["before"]["ball"]
        columns.append((f"Before (job {before['job_id']})", before))
    for name, title in (("ball_control", "Filter off"), ("ball", "Filter on")):
        if steps.get(name, {}).get("ok"):
            columns.append((title, steps[name]))
    if columns:
        lines += ["## Ball track", ""]
        lines += ball_table(columns, match_id)
    filtered = steps.get("ball", {})
    dropped = (filtered.get("summary") or {}).get("stationary_spots") or []
    if dropped:
        lines += ["## Stationary spots dropped (filter on)", ""]
        lines += table(
            ["Pixel (x, y)", "First to last second", "Candidates dropped"],
            [
                [
                    f"({spot['pixel_x']:.0f}, {spot['pixel_y']:.0f})",
                    f"{spot['first_seconds']:.1f} to {spot['last_seconds']:.1f}",
                    spot["candidates"],
                ]
                for spot in dropped
            ],
        )
    if results.get("crops"):
        lines += ["## Crops", ""]
        for crop in results["crops"]:
            lines += [
                f"![{crop['label']}]({crop['file']})",
                "",
                f"{crop['file']}: {crop['label']} at ({crop['pixel_x']:.0f}, "
                f"{crop['pixel_y']:.0f}), frame at {crop['seconds']:.1f} s",
                "",
            ]
    events = [
        ("Before", results["before"].get("events")),
        ("After", steps.get("events")),
    ]
    events = [
        (title, column) for title, column in events if column and column.get("summary")
    ]
    if events:

        def event(key: str) -> list[object]:
            return [column["summary"].get(key) for _, column in events]

        lines += ["## Match events", ""]
        lines += table(
            ["", *(f"{title} (job {column['job_id']})" for title, column in events)],
            [
                [
                    "Possession attributed (share of analysed time)",
                    *(percent(value) for value in event("possession_coverage")),
                ],
                ["Analysed frames", *event("analysed_frames")],
                ["Controlled frames", *event("controlled_frames")],
                ["Loose frames", *event("loose_frames")],
                ["Contested frames", *event("contested_frames")],
                ["No-ball frames", *event("no_ball_frames")],
                ["Spells", *event("spells")],
                ["Passes", *event("passes")],
                ["Turnovers", *event("turnovers")],
                ["Shot candidates", *event("shots")],
            ],
        )
    exports = [
        steps[name] for name in ("export_trail", "export_plain") if name in steps
    ]
    exports = [step for step in exports if step.get("summary")]
    if exports:
        lines += ["## Annotated videos", ""]
        lines += table(
            ["Job", "Ball trail", "Codec", "Size", "Frames", "Ball frames", "Minutes"],
            [
                [
                    step["job_id"],
                    step["summary"]["ball_trail"],
                    step["summary"]["codec"],
                    f"{step['summary']['width']}x{step['summary']['height']}, "
                    f"{step['summary']['size_bytes'] / 1024**2:.1f} MB",
                    step["summary"]["frame_count"],
                    step["summary"]["ball_frames"],
                    f"{step['seconds'] / 60:.1f}",
                ]
                for step in exports
            ],
        )
    return "\n".join(lines)


# --- pack -------------------------------------------------------------------


def pack(args: argparse.Namespace) -> int:
    folders = sorted(p for p in RUNS.iterdir() if p.is_dir()) if RUNS.is_dir() else []
    folder = RUNS / args.run if args.run else (folders[-1] if folders else None)
    require(
        folder is not None and (folder / "results.json").is_file(),
        "No run found under storage/gpu-runs",
    )
    results = json.loads((folder / "results.json").read_text(encoding="utf-8"))
    output = RUNS / f"{folder.name}-results.tar"
    require(not output.exists(), f"{output} already exists")
    partial = output.with_name(output.name + ".partial")
    with tarfile.open(partial, "w", format=tarfile.PAX_FORMAT) as bundle:
        bundle.add(folder, arcname=f"storage/gpu-runs/{folder.name}", filter=anonymous)
        for step in results["steps"]:
            if step.get("artifact"):
                bundle.add(
                    STORAGE / step["artifact"],
                    arcname=f"storage/{step['artifact']}",
                    filter=anonymous,
                )
    os.replace(partial, output)
    size = output.stat().st_size / 1024**2
    print(f"Wrote {output} ({size:.0f} MB): results.md, results.json, run.log,")
    print("the crops and the new jobs' files. It holds no database or password.")
    return 0


COMMANDS = {
    "export": export,
    "unpack": unpack,
    "check": check,
    "run": run,
    "pack": pack,
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    export_parser = commands.add_parser("export", help="write a match bundle")
    export_parser.add_argument("--output", required=True, help="the tar to write")
    export_parser.add_argument("--match", type=int, default=5)
    export_parser.add_argument(
        "--database", default=str(DATABASE), help="read only; never changed"
    )
    export_parser.add_argument(
        "--model", default="yolo11n.pt", help="detector weights in storage/models"
    )
    commands.add_parser("unpack", help="unpack a bundle").add_argument("bundle")
    for name, text in (("check", "check, changing nothing"), ("run", "run the jobs")):
        command = commands.add_parser(name, help=text)
        command.add_argument("--match", type=int, default=5)
        command.add_argument(
            "--allow-cpu", action="store_true", help="accept running on the CPU"
        )
        command.add_argument(
            "--allow-battery", action="store_true", help="accept battery power"
        )
        command.add_argument(
            "--allow-custom-settings",
            action="store_true",
            help="accept ball, event or export settings that differ from defaults",
        )
        if name == "run":
            command.add_argument(
                "--skip-control",
                action="store_true",
                help="leave out the ball tracking with the stationary filter off",
            )
            command.add_argument(
                "--no-keep-awake",
                action="store_true",
                help="do not ask Windows to stay awake during the run",
            )
    pack_parser = commands.add_parser("pack", help="pack a run to bring back")
    pack_parser.add_argument("--run", help="a folder in storage/gpu-runs (newest)")
    args = parser.parse_args(argv)
    use_local_storage()
    try:
        return COMMANDS[args.command](args)
    except Stop as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
