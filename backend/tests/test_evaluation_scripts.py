"""Pure functions of the evaluation scripts that produce published tables.

SYNTHETIC TESTS: these numbers are not real model accuracy.
"""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from app.core.config import Settings
from app.core.teams import TrackTeam
from app.evaluation.schemas import Observation

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
RED, GREEN, BLUE = (0, 0, 200), (0, 160, 0), (200, 0, 0)


def load_script(relative: str):
    path = SCRIPTS / relative
    spec = importlib.util.spec_from_file_location(f"script_{path.stem}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


teams_script = load_script("evaluate_team_classification.py")


def seeded_case(tmp_path, colours, samples):
    """Frame 0 with one uniformly coloured player per identity 1..n."""
    frame = np.zeros((100, 40 * len(colours) + 40, 3), np.uint8)
    annotations = []
    for identity, colour in enumerate(colours, 1):
        box = (40.0 * identity - 30, 20.0, 40.0 * identity, 80.0)
        x1, y1, x2, y2 = map(int, box)
        frame[y1:y2, x1:x2] = colour
        annotations.append(Observation(0, 0.0, box, str(identity), "team_a"))
    mapping = tmp_path / "team_mapping.json"
    mapping.write_text(
        json.dumps(
            {
                "soccernet_to_footlytics": {"left": "team_a", "right": "team_b"},
                "reference_samples": [
                    {"team": team, "source_image": image, "gt_track_id": identity}
                    for team, image, identity in samples
                ],
            }
        ),
        encoding="utf-8",
    )
    return SimpleNamespace(annotations=annotations), mapping, frame


def test_seeded_prototypes_name_the_seed_players_they_were_built_from(tmp_path):
    clip, mapping, frame = seeded_case(
        tmp_path,
        [RED, RED, BLUE, BLUE, RED],
        [
            ("left", "000001.jpg", 1),
            ("left", "000002.jpg", 5),  # Not frame 0: never a seed.
            ("right", "000001.jpg", 3),
            ("left", "000001.jpg", 2),
            ("right", "000001.jpg", 4),
            ("left", "000001.jpg", 5),  # Beyond two examples per team.
        ],
    )
    prototypes, seeds = teams_script.seeded_prototypes(
        clip, mapping, frame, Settings(_env_file=None), 2
    )
    assert set(prototypes) == {TrackTeam.TEAM_A, TrackTeam.TEAM_B}
    assert seeds == {"1", "2", "3", "4"}


def test_seeds_dropped_to_make_examples_agree_are_not_seed_players(tmp_path):
    clip, mapping, frame = seeded_case(
        tmp_path,
        [RED, RED, GREEN, BLUE],
        [
            ("left", "000001.jpg", 1),
            ("left", "000001.jpg", 2),
            ("left", "000001.jpg", 3),  # Disagrees; the fit retries without it.
            ("right", "000001.jpg", 4),
        ],
    )
    _, seeds = teams_script.seeded_prototypes(
        clip, mapping, frame, Settings(_env_file=None), 3
    )
    assert seeds == {"1", "2", "4"}


@pytest.mark.parametrize("text", ["yolo_image_size=640", "unknown_setting=1"])
def test_team_evaluation_overrides_only_team_settings(text):
    with pytest.raises(SystemExit, match="Only team_"):
        teams_script.parse_override(text)
    assert teams_script.parse_override("team_unknown_threshold=0.6") == (
        "team_unknown_threshold",
        0.6,
    )


detector_script = load_script("evaluation/detector_improvement_experiment.py")
soccertrack_script = load_script("evaluation/soccertrack2022_validation.py")
production_script = load_script("evaluation/production_kpi_validation.py")
GATE = {
    "baseline_yolo11n": {"precision": 0.69, "recall": 0.38},
    "criteria": {
        "precision_floor": 0.6,
        "max_precision_drop": 0.05,
        "overall_recall_gain": 0.05,
        "small_recall_target": 0.1,
        "far_recall_target": 0.1,
    },
}


@pytest.mark.parametrize(
    "precision, recall, small, far, passed",
    [
        (0.64, 0.50, 0.0, 0.0, True),  # Precision at max(floor, 0.69 - 0.05).
        (0.63, 0.90, 0.9, 0.9, False),  # Recall never buys back precision.
        (0.70, 0.40, 0.05, 0.12, True),  # Any one recall criterion suffices.
        (0.70, 0.40, 0.05, 0.05, False),
    ],
)
def test_detector_gate_needs_precision_and_one_recall_gain(
    precision, recall, small, far, passed
):
    candidate = dict(precision=precision, recall=recall, small_recall=small)
    decision = detector_script.decide(GATE, {**candidate, "far_recall": far})
    assert decision["precision_needed"] == pytest.approx(0.64)
    assert decision["passed"] is passed


def test_committed_detector_decision_follows_from_the_committed_results():
    folder = SCRIPTS.parent / "docs" / "detector_improvement"
    committed = json.loads((folder / "detection_comparison.json").read_text("utf-8"))
    gate = json.loads((folder / "decision_gate.json").read_text("utf-8"))
    result = committed["results"]["yolo11s"]
    strata = result["recall_by_stratum"]
    candidate = {
        "precision": result["metrics"]["precision"],
        "recall": result["metrics"]["recall"],
        "small_recall": strata["height_small"]["recall"],
        "far_recall": strata["region_far"]["recall"],
    }
    assert detector_script.decide(gate, candidate) == committed["decision"]


def test_relative_change_and_reproduction_differences():
    assert detector_script.change(None, 1.0) == (None, None)
    assert detector_script.change(0.0, 1.0) == (1.0, None)
    assert detector_script.change(2.0, 3.0) == (1.0, 0.5)
    old = {"a": 1, "b": {"c": 2, "d": 3}}
    assert detector_script.differences(old, old) == []
    assert detector_script.differences({"a": 1, "b": {"c": 5}}, old) == [
        "/b/c: 5 != 2",
        "/b/d: None != 3",
    ]


@pytest.mark.parametrize(
    "label, frame, expected",
    [(360, 1, 0), (360, 750, 749), (390, 1, 750), (690, 750, 8999)],
)
def test_wide_clips_tagged_25_fps_join_into_one_30_fps_processing_video(
    label, frame, expected
):
    assert soccertrack_script.processing_frame(label, frame) == expected


def test_downloaded_clip_names_give_capture_seconds():
    span = soccertrack_script.capture_span
    assert span("wide_view/F_20200220_1_0360_0390.mp4") == [300.0, 325.0]
    assert span("drone/D_20220220_1_0300_0330.mp4") == [300.0, 330.0]
    assert span("notes/readme.txt") is None


def test_pitch_thirds_are_counted_from_the_camera_touchline():
    region = soccertrack_script.region_of
    assert [region((50, y), 0.0) for y in (10, 30, 60)] == ["near", "middle", "far"]
    assert region((50, 60), 68.0) == "near"


def static(point, start=0.0, end=10.0):
    times = np.arange(start, end + 0.01, 0.1)
    return times, np.tile(point, (len(times), 1)).astype(float)


def test_same_identity_distances_and_nearest_identity_check():
    a = {("0", "1"): static((0, 0)), ("0", "2"): static((10, 0))}
    b = {("0", "1"): static((3, 4)), ("0", "3"): static((50, 0))}
    distances = soccertrack_script.paired_distances(a, b, 0.0, (1.0, 2.0))
    assert len(distances) == 5 and np.allclose(distances, 5)
    swapped = {("0", "1"): static((9, 0)), ("0", "2"): static((1, 0))}
    check = soccertrack_script.identity_check(a, swapped, 0.0, (1.0, 3.0))
    assert check["identities"] == 2 and check["same_identity_closest"] == 0
    assert [m["nearest"] for m in check["mismatched"]] == ["0/2", "0/1"]
    assert (
        soccertrack_script.identity_check(a, a, 0.0, (1.0, 3.0))[
            "same_identity_closest"
        ]
        == 2
    )


def test_signed_error_summary_reports_bias_separately_from_size():
    summary = soccertrack_script.signed([1.0, -1.0, 3.0, float("nan")])
    assert summary["count"] == 3 and summary["bias"] == pytest.approx(1)
    assert summary["mae"] == pytest.approx(5 / 3) and summary["median_ae"] == 1
    assert summary["rmse"] == pytest.approx(np.sqrt(11 / 3))
    assert soccertrack_script.signed([]) == {"count": 0}


def test_published_values_keep_six_significant_figures_and_drop_nan():
    value = {"a": 1.23456789, "b": [float("nan"), 2], "c": "text"}
    assert production_script.rounded(value) == {
        "a": 1.23457,
        "b": [None, 2],
        "c": "text",
    }
    assert production_script.foot((10.0, 20.0, 30.0, 80.0)) == (20.0, 80.0)
