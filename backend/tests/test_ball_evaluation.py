"""Ball evaluation scoring on explicit synthetic truth, candidates and tracks."""

import json

import pytest

from app.cv.ball_tracker import BallCandidate, BallObservation
from app.evaluation.ball import (
    BallTruth,
    read_soccernet_balls,
    read_soccertrack_balls,
    score_detection,
    score_track,
)

TRUTH = {
    0: BallTruth(100, 100, 10),
    1: BallTruth(110, 100, 10),
    2: BallTruth(120, 100, 4),
}


def test_detection_counts_any_hit_top_hit_and_false_candidates():
    candidates = {
        0: [BallCandidate(102, 101, 0.9, 10)],  # Top candidate is the ball.
        1: [BallCandidate(400, 400, 0.8, 10), BallCandidate(111, 99, 0.3, 10)],
        2: [BallCandidate(129, 100, 0.9, 4)],  # 9 px away: outside max(8, 4).
        3: [BallCandidate(5, 5, 0.5, 4)],  # No labelled ball in this frame.
    }
    score = score_detection(TRUTH, candidates)
    assert (score.frames, score.labelled_frames) == (4, 3)
    assert (score.found, score.top_found) == (2, 1)
    assert score.recall == pytest.approx(2 / 3)
    assert score.top_recall == pytest.approx(1 / 3)
    assert (score.candidates, score.false_candidates) == (5, 3)
    assert score.precision == pytest.approx(2 / 5)


def observation(frame, state, x=None, y=None):
    return BallObservation(frame, frame / 25, state, x, y)


def test_track_scoring_separates_correct_wrong_missing_and_unlabelled():
    track = [
        observation(0, "detected", 103, 100),  # 3 px: correct.
        observation(1, "interpolated", 160, 100),  # 50 px: wrong position.
        observation(2, "missing"),
        observation(3, "detected", 50, 50),  # Tracked where nothing is labelled.
    ]
    score = score_track(TRUTH, track)
    assert (score.frames, score.labelled_frames) == (4, 3)
    assert (score.correct, score.wrong, score.missing) == (1, 1, 1)
    assert (score.detected, score.interpolated, score.unlabelled_tracked) == (2, 1, 1)
    assert score.recall == pytest.approx(1 / 3)
    assert score.precision == pytest.approx(1 / 2)
    assert score.coverage == pytest.approx(3 / 4)
    assert score.median_error_px == pytest.approx(3)


def test_empty_inputs_give_unavailable_ratios():
    score = score_track({}, [observation(0, "missing")])
    assert (score.recall, score.precision, score.median_error_px) == (None, None, None)
    assert score_detection({}, {}).recall is None


def test_soccertrack_ball_columns_become_centres_and_sides(tmp_path):
    path = tmp_path / "clip.csv"
    path.write_text(
        "TeamID,0,0,0,0,BALL,BALL,BALL,BALL\n"
        "PlayerID,0,0,0,0,BALL,BALL,BALL,BALL\n"
        "Attributes,bb_height,bb_left,bb_top,bb_width,"
        "bb_height,bb_left,bb_top,bb_width\n"
        "frame,,,,,,,,\n"
        "1,30,10,20,12,8,100,200,10\n"
        "2,30,10,20,12,,,,\n",
        encoding="utf-8",
    )
    assert read_soccertrack_balls(path) == {1: BallTruth(105, 204, 10)}


def test_soccernet_ball_labels_use_zero_based_frames(tmp_path):
    path = tmp_path / "Labels-GameState.json"
    data = {
        "images": [
            {"image_id": "1", "file_name": "000001.jpg"},
            {"image_id": "2", "file_name": "000002.jpg"},
        ],
        "annotations": [
            {
                "image_id": "1",
                "category_id": 4,
                "bbox_image": {"x": 10, "y": 20, "w": 6, "h": 8},
            },
            {
                "image_id": "2",
                "category_id": 1,
                "bbox_image": {"x": 1, "y": 1, "w": 6, "h": 8},
            },
        ],
    }
    path.write_text(json.dumps(data), encoding="utf-8")
    assert read_soccernet_balls(path) == {0: BallTruth(13, 24, 8)}
