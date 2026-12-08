"""scripts/gpu/ball_rerun.py: the match bundle, track metrics and results summary.

A bundle carries a match to another machine. Saved results name their input
files by size and modification time, so each time must arrive to the
nanosecond, and no password hash may leave the source machine.
"""

import csv
import importlib.util
import io
import json
import os
import sqlite3
import tarfile
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest
import test_football
import test_jobs
from sqlalchemy import select

from app.auth.passwords import hash_password
from app.models.signup_request import SignupRequest
from app.models.user import User

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/gpu/ball_rerun.py"
spec = importlib.util.spec_from_file_location("script_ball_rerun", SCRIPT)
rerun = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rerun)

domain = test_football.domain
source_video = test_jobs.source_video
# An odd nanosecond, which ext4 keeps (Windows drives keep 100 ns steps).
MTIME_NS = 1_796_725_418_395_227_901
SPARE_BALL, NEAR_LINE = rerun.KNOWN_OBJECTS[5]
COLUMNS = (
    "frame_number,timestamp_seconds,state,pixel_x,pixel_y,pixel_size,confidence,"
    "segment,pitch_x,pitch_y,pitch_status"
).split(",")


def use_storage(monkeypatch, storage: Path) -> None:
    monkeypatch.setattr(rerun, "STORAGE", storage)
    monkeypatch.setattr(rerun, "DATABASE", storage / "footlytics.db")
    monkeypatch.setattr(rerun, "RUNS", storage / "gpu-runs")
    manifest = storage / "gpu-runs" / "bundle-manifest.json"
    monkeypatch.setattr(rerun, "BUNDLE_MANIFEST", manifest)


def test_a_bundle_moves_a_match_with_exact_file_times_and_no_password_hash(
    source_video, settings, session, coach, monkeypatch, tmp_path
):
    video, video_path = source_video
    source = settings.storage_dir
    ball = source / f"ball/matches/{video.match_id}/jobs/1/ball_positions.csv"
    ball.parent.mkdir(parents=True)
    ball.write_text("frame_number\n0\n", encoding="utf-8")
    os.utime(ball, ns=(MTIME_NS, MTIME_NS))
    other_match = source / f"ball/matches/{video.match_id + 1}/ball_positions.csv"
    other_match.parent.mkdir(parents=True)
    other_match.write_text("frame_number\n", encoding="utf-8")
    (source / "models").mkdir()
    (source / "models" / "weights.pt").write_bytes(b"weights")
    # A pending request holds a password hash; a reviewed one must hold none.
    session.add_all(
        [
            SignupRequest(
                email="pending@example.com",
                full_name="Pending",
                hashed_password=hash_password("Pending-password-1"),
            ),
            SignupRequest(
                email="approved@example.com", full_name="Approved", status="approved"
            ),
        ]
    )
    session.commit()
    hashes = session.scalars(select(User.hashed_password)).all()
    hashes += session.scalars(select(SignupRequest.hashed_password)).all()
    session.commit()
    use_storage(monkeypatch, source)
    bundle = tmp_path / "bundle.tar"

    arguments = SimpleNamespace(
        database=str(tmp_path / "auth-test.db"),
        output=str(bundle),
        match=video.match_id,
        model="weights.pt",
    )
    assert rerun.export(arguments) == 0

    with tarfile.open(bundle) as archive:
        names = archive.getnames()
    # The database comes last, so an interrupted unpack leaves none behind.
    assert names[0] == "manifest.json" and names[-1] == "media/footlytics.db"
    assert other_match.relative_to(tmp_path).as_posix() not in names
    target = tmp_path / "target" / "media"
    use_storage(monkeypatch, target)

    assert rerun.unpack(SimpleNamespace(bundle=str(bundle))) == 0

    for original in (video_path, ball, source / "models" / "weights.pt"):
        copy = target / original.relative_to(source)
        assert copy.read_bytes() == original.read_bytes()
        assert copy.stat().st_mtime_ns == original.stat().st_mtime_ns
    assert (target / ball.relative_to(source)).stat().st_mtime_ns == MTIME_NS
    manifest = json.loads((target / "gpu-runs/bundle-manifest.json").read_text())
    assert manifest["match_id"] == video.match_id
    database = target / "footlytics.db"
    with closing(sqlite3.connect(database)) as db:
        replaced = [row[0] for row in db.execute("select hashed_password from users")]
        requests = dict(
            db.execute("select status, hashed_password from signup_requests")
        )
    assert len(replaced) == 2 and all(value.startswith("$argon2") for value in replaced)
    assert requests["pending"].startswith("$argon2") and requests["approved"] is None
    stored = database.read_bytes()
    assert not any(value.encode() in stored for value in hashes if value)
    with pytest.raises(rerun.Stop, match="never replaces a database"):
        rerun.unpack(SimpleNamespace(bundle=str(bundle)))


def test_unpack_refuses_an_entry_outside_storage(monkeypatch, tmp_path):
    use_storage(monkeypatch, tmp_path / "target" / "storage")
    entry = {"path": "storage/../escaped.txt", "size": 1, "sha256": "0" * 64}
    database = {"path": "storage/footlytics.db", "size": 1, "sha256": "0" * 64}
    manifest = {"format": 1, "match_id": 5, "files": [entry], "database": database}
    bundle = tmp_path / "bundle.tar"
    with tarfile.open(bundle, "w") as archive:
        for name, data in (
            ("manifest.json", json.dumps(manifest)),
            (entry["path"], "x"),
        ):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data.encode()))

    with pytest.raises(rerun.Stop, match="outside storage"):
        rerun.unpack(SimpleNamespace(bundle=str(bundle)))

    assert not (tmp_path / "target" / "escaped.txt").exists()


def test_track_metrics_show_where_a_track_sat_still(monkeypatch, tmp_path):
    use_storage(monkeypatch, tmp_path)
    folder = tmp_path / "ball" / "job"
    folder.mkdir(parents=True)
    x, y = rerun.KNOWN_OBJECTS[5][SPARE_BALL]
    rows = [
        [i, i * 0.08, "detected", x + (i % 2) * 0.2, y, 12, 0.8, 0, 1, 2, "inside"]
        for i in range(60)
    ]
    rows += [  # Moving: 20 px apart, so no two share a spot.
        [i, i * 0.08, "interpolated", 1000 + 20 * i, 300, "", "", 0, 3, 4, "outside"]
        for i in range(60, 90)
    ]
    rows += [[i, i * 0.08, "missing", "", "", "", "", "", "", "", ""] for i in (90, 91)]
    with (folder / "ball_positions.csv").open("w", newline="") as handle:
        csv.writer(handle).writerows([COLUMNS, *rows])

    metrics = rerun.track_metrics("ball/job", 5)

    assert metrics["states"] == {"detected": 60, "interpolated": 30, "missing": 2}
    assert metrics["pitch_status"] == {"inside": 60, "outside": 30}
    assert metrics["at_known_objects"] == {SPARE_BALL: 0.6667, NEAR_LINE: 0.0}
    assert metrics["busiest_spot"] == {
        "pixel_x": 2050.1,
        "pixel_y": y,
        "share": 0.6667,
        "first_seconds": 0.0,
    }


def ball_column(job_id, filter_seconds, stationary, share, spots=()):
    summary = {
        "device": "cuda:0",
        "processed_frames": 3750,
        "detected_frames": 3000,
        "interpolated_frames": 500,
        "missing_frames": 250,
        "coverage": 0.9333,
        "mapped_frames": 3500,
        "inside_frames": 1750,
        "total_candidates": 4000,
        "off_pitch_candidates": 12000,
        "stationary_seconds": filter_seconds,
        "stationary_candidates": stationary,
        "stationary_spots": list(spots),
    }
    track = {
        "at_known_objects": {NEAR_LINE: share, SPARE_BALL: 0.0},
        "busiest_spot": {"pixel_x": 3143.2, "pixel_y": 472.1, "share": share},
    }
    return {
        "job_id": job_id,
        "status": "completed",
        "ok": True,
        "warning": None,
        "summary": summary,
        "track": track,
        "seconds": 600.0,
    }


def test_results_summary_compares_the_runs():
    spot = {
        "pixel_x": 3143.2,
        "pixel_y": 472.1,
        "first_seconds": 0.0,
        "last_seconds": 299.9,
        "candidates": 3600,
    }
    before = ball_column(33, None, None, 0.6917)
    control = {"step": "ball_control", "title": "Off", **ball_column(37, 0, 0, 0.69)}
    ball = {"step": "ball", "title": "On", **ball_column(38, 60, 3600, 0.0, [spot])}
    events = {"step": "events", "title": "Events", "job_id": 39, "ok": True}
    events["summary"] = {"possession_coverage": 0.4, "passes": 12}
    results = {
        "run": "20261209-100000",
        "match_id": 5,
        "started_at": "2026-12-09T05:00:00+00:00",
        "environment": {"gpu": {"name": "GPU"}},
        "code": {"commit": "abc", "branch": "b", "modified_tracked_files": 0},
        "before": {
            "ball": before,
            "events": {"job_id": 34, "summary": {"possession_coverage": 0.07}},
        },
        "steps": [control, ball, events],
        "crops": [{**spot, "label": "dropped spot 1", "seconds": 0.0, "file": "c.png"}],
    }

    text = rerun.render(results)

    assert "|  | Before (job 33) | Filter off | Filter on |" in text
    assert "| Job | 33 (completed) | 37 (completed) | 38 (completed) |" in text
    assert (
        "| Dropped at stationary spots | no filter yet | filter off | 3600 (60 s) |"
        in text
    )
    assert f"| Track at the {NEAR_LINE} | 69.2 % | 69.0 % | 0.0 % |" in text
    assert "| Located positions on the pitch | 1750 of 3500 (50.0 %) |" in text
    assert "| (3143, 472) | 0.0 to 299.9 | 3600 |" in text
    assert "![dropped spot 1](c.png)" in text
    assert "| Possession attributed (share of analysed time) | 7.0 % | 40.0 % |" in text


def test_results_summary_reports_a_run_stopped_at_its_first_step():
    step = {"step": "ball", "title": "Ball", "ok": False, "error": "HTTP 409: busy"}
    results = {
        "run": "20261209-100000",
        "match_id": 5,
        "started_at": "2026-12-09T05:00:00+00:00",
        "environment": {},
        "code": {"commit": None, "branch": None, "modified_tracked_files": 0},
        "before": {"ball": None, "events": None},
        "steps": [step],
    }

    text = rerun.render(results)

    assert "| Ball | n/a | not started | n/a | HTTP 409: busy |" in text
    assert "## Ball track" not in text and "## Match events" not in text
