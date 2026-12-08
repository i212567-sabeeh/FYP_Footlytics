"""Synthetic model output only; normal tests never load weights or run YOLO."""

import sys
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from app.cv import detector
from app.cv.ball_detector import YoloBallDetector, tile_windows
from app.cv.ball_tracker import BallCandidate
from app.cv.detector import DetectionError


def result(rows):
    data = np.asarray(rows, dtype=float).reshape(-1, 6)
    boxes = Mock(xyxy=data[:, :4], conf=data[:, 4])
    boxes.cls = data[:, 5]
    boxes.cpu.return_value = boxes
    boxes.numpy.return_value = boxes
    return SimpleNamespace(boxes=boxes)


@pytest.fixture
def model(monkeypatch):
    fake = Mock(task="detect", names={0: "person", 32: "sports ball"})
    fake.predict.side_effect = lambda source, **_kwargs: [result([]) for _ in source]
    monkeypatch.setattr(detector, "_load_model", lambda _settings: fake)
    monkeypatch.setitem(
        sys.modules,
        "torch",
        SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: False)),
    )
    return fake


def test_ball_centres_and_sizes_are_in_original_pixels(settings, model):
    settings.ball_confidence, settings.ball_image_size = 0.2, 640
    model.predict.side_effect = lambda source, **_kwargs: [
        result(
            [
                [100, 200, 110, 212, 0.6, 32],
                [0, 0, 50, 100, 0.9, 0],  # A person is never a ball candidate.
                [60, 60, 66, 66, 0.1, 32],  # Below BALL_CONFIDENCE.
            ]
        )
    ]
    image = np.zeros((300, 400, 3), np.uint8)
    assert YoloBallDetector(settings).detect(image) == [
        BallCandidate(105, 206, 0.6, 12)
    ]
    kwargs = model.predict.call_args.kwargs
    assert [crop.shape for crop in kwargs["source"]] == [(300, 400, 3)]
    assert {k: kwargs[k] for k in ("conf", "classes", "imgsz", "device", "save")} == {
        "conf": 0.2,
        "classes": [32],
        "imgsz": 640,
        "device": "cpu",
        "save": False,
    }


def test_wide_frames_use_overlapping_tiles_mapped_back_without_duplicates(
    settings, model
):
    found = {
        1: [[510, 20, 520, 30, 0.4, 32]],  # The same ball, seen in two tiles.
        2: [[10, 20, 20, 30, 0.6, 32]],
    }
    model.predict.side_effect = lambda source, **_kwargs: [
        result(found.get(index, [])) for index in range(len(source))
    ]
    image = np.zeros((500, 3000, 3), np.uint8)
    assert YoloBallDetector(settings).detect(image) == [
        BallCandidate(1015, 25, 0.6, 10)
    ]
    crops = model.predict.call_args.kwargs["source"]
    assert [crop.shape for crop in crops] == [(500, 550, 3)] * 6


def test_tiling_can_be_switched_off(settings, model):
    settings.ball_tiling = "off"
    YoloBallDetector(settings).detect(np.zeros((500, 3000, 3), np.uint8))
    assert [c.shape for c in model.predict.call_args.kwargs["source"]] == [
        (500, 3000, 3)
    ]


def test_only_the_most_confident_candidates_are_kept(settings, model):
    settings.ball_max_candidates = 2
    rows = [[100 * k, 10, 100 * k + 8, 18, 0.2 + 0.1 * k, 32] for k in range(4)]
    model.predict.side_effect = lambda source, **_kwargs: [result(rows)]
    found = YoloBallDetector(settings).detect(np.zeros((200, 400, 3), np.uint8))
    assert [c.confidence for c in found] == pytest.approx([0.5, 0.4])


def test_every_candidate_is_available_before_the_limit(settings, model):
    # The ball job drops off-pitch candidates first, so none of them can take
    # one of the BALL_MAX_CANDIDATES places.
    settings.ball_max_candidates = 2
    rows = [[100 * k, 10, 100 * k + 8, 18, 0.2 + 0.1 * k, 32] for k in range(4)]
    model.predict.side_effect = lambda source, **_kwargs: [result(rows)]
    ball = YoloBallDetector(settings)
    image = np.zeros((200, 400, 3), np.uint8)
    every = ball.detect_all(image)
    assert [c.confidence for c in every] == pytest.approx([0.5, 0.4, 0.3, 0.2])
    assert ball.detect(image) == every[:2]


@pytest.mark.parametrize(
    "width,height,tiling,expected",
    [
        (1920, 1080, "auto", [(0, 1920)]),
        (3000, 500, "off", [(0, 3000)]),
        (2000, 1000, "auto", [(0, 2000)]),  # Not wider than twice the height.
        (
            6500,
            1000,
            "auto",
            [
                (0, 1100),
                (1000, 2100),
                (2000, 3100),
                (3000, 4100),
                (4000, 5100),
                (5000, 6100),
                (5400, 6500),
            ],
        ),
    ],
)
def test_tile_windows_cover_the_frame(width, height, tiling, expected):
    windows = tile_windows(width, height, tiling)
    assert [(x0, x1) for x0, _y0, x1, _y1 in windows] == expected
    assert all((y0, y1) == (0, height) for _x0, y0, _x1, y1 in windows)


def test_a_model_without_a_ball_class_fails_safely(settings, model):
    model.names = {0: "person"}
    with pytest.raises(DetectionError, match="sports ball class"):
        YoloBallDetector(settings)


@pytest.mark.parametrize(
    "row",
    [
        [0, 0, 20, 20, float("nan"), 32],
        [0, 0, 20, 20, 1.1, 32],
        [10, 0, 5, 20, 0.8, 32],
        [0, 0, float("inf"), 20, 0.8, 32],
    ],
)
def test_invalid_model_output_fails_safely(settings, model, row):
    model.predict.side_effect = lambda source, **_kwargs: [result([row])]
    with pytest.raises(DetectionError, match="ball detection failed"):
        YoloBallDetector(settings).detect(np.zeros((48, 64, 3), np.uint8))


def test_frames_must_be_nonempty_bgr_images(settings, model):
    with pytest.raises(DetectionError, match="nonempty BGR"):
        YoloBallDetector(settings).detect(np.zeros((48, 64), np.uint8))
