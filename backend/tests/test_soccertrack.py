"""SoccerTrack v2 adapter: parsing and coordinate conventions (synthetic data)."""

import json
import math

import numpy as np
import pytest

from app.evaluation.soccertrack import (
    alignment_scores,
    canvas_intrinsics,
    centre_to_corner,
    fraction_to_corner,
    frame_from_image_id,
    gsr_objects,
    parse_gsr_object,
    parse_location,
    parse_speed,
    rectify_box,
    rectify_points,
    rounding_grid,
)

CAMERA = np.array([[1000.0, 0, 500], [0, 1000, 300], [0, 0, 1]])
NO_DISTORTION = np.zeros((4, 1))


def annotation(frame, player, *, rank=1, box=(100, 50, 20, 40), pitch=(-42.0, -10.88)):
    image_id = f"3915{frame:06d}"
    x, y, w, h = box
    location = {
        "x_bottom_middle": pitch[0],
        "y_bottom_middle": pitch[1],
        "x_bottom_left": pitch[0],
        "y_bottom_left": pitch[1],
        "x_bottom_right": pitch[0],
        "y_bottom_right": pitch[1],
    }
    return {
        "id": f"{image_id}{rank:02d}",
        "image_id": image_id,
        "track_id": player,
        "supercategory": "object",
        "category_id": 1,
        "attributes": {
            "role": "player",
            "jersey": "7",
            "team": "left",
            "player_id": player,
        },
        "bbox_image": {"x": x, "y": y, "x_center": x + w / 2, "y_center": y + h / 2}
        | {"w": w, "h": h},
        "bbox_pitch": location,
        "bbox_pitch_raw": location,
    }


def test_frame_from_image_id_reads_the_six_digit_video_frame():
    assert frame_from_image_id("3915000123") == 123
    with pytest.raises(ValueError):
        frame_from_image_id("123")


def test_parse_gsr_object_converts_the_box_and_ignores_other_records():
    item = parse_gsr_object(annotation(7, 510785))
    assert (item.frame, item.player_id, item.team) == (7, 510785, "left")
    assert item.box == (100.0, 50.0, 120.0, 90.0)
    assert item.pitch == (-42.0, -10.88)
    pitch_record = {"supercategory": "pitch", "image_id": "3915000007", "lines": {}}
    assert parse_gsr_object(pitch_record) is None
    with pytest.raises(ValueError):
        parse_gsr_object(annotation(7, 1, box=(1, 1, 0, 5)))


def test_gsr_objects_stream_only_object_annotations():
    document = {
        "info": {"id": "915"},
        "images": [{"image_id": "3915000001", "file_name": "000001.jpg"}],
        "annotations": [
            annotation(1, 11),
            {
                "id": "3915000001P",
                "image_id": "3915000001",
                "supercategory": "pitch",
                "lines": {"Middle line": [{"x": 0.5, "y": 0.1}]},
            },
            annotation(2, 12),
        ],
        "categories": [{"supercategory": "object", "id": 1, "name": "player"}],
    }
    lines = json.dumps(document, indent=4).splitlines(keepends=True)
    assert [(i.frame, i.player_id) for i in gsr_objects(lines)] == [(1, 11), (2, 12)]


def test_coordinate_conventions_share_axes_and_differ_in_origin():
    assert centre_to_corner((-52.5, -34.0), 105, 68) == (0.0, 0.0)
    assert centre_to_corner((0.0, 0.0), 105, 68) == (52.5, 34.0)
    # GSR (-42.0, -10.88) is provider location (0.1, 0.34) on a 105 x 68 m pitch.
    assert centre_to_corner((-42.0, -10.88), 105, 68) == pytest.approx(
        fraction_to_corner((0.1, 0.34), 105, 68)
    )
    assert rounding_grid(105, 68) == (1.05, 0.68)


def test_provider_values_are_parsed_strictly():
    assert parse_location("[0.5, 0.27]") == (0.5, 0.27)
    assert parse_speed("6.13") == 6.13
    assert parse_speed("NA") is None and parse_speed(None) is None
    with pytest.raises(ValueError):
        parse_location("[0.5]")


def test_alignment_scores_find_the_offset_that_reproduces_rounded_locations():
    reference = {(f, 1): (float(f), 0.0) for f in range(10)}
    other = {(f + 3, 1): (float(f), 0.0) for f in range(10)}
    scores = alignment_scores(reference, other, range(5))
    assert scores[3] == {"compared": 10, "equal_share": 1.0}
    assert scores[2]["equal_share"] == 0.0
    assert scores[0]["compared"] == 7


def equidistant(point):
    """Zero-coefficient fisheye: image radius theta maps to pinhole tan(theta)."""
    x, y = (point[0] - 500) / 1000, (point[1] - 300) / 1000
    theta = math.hypot(x, y)
    scale = math.tan(theta) / theta if theta else 1.0
    return 500 + 1000 * x * scale, 300 + 1000 * y * scale


def test_rectify_box_bounds_the_mapped_corners_and_maps_the_foot_point():
    box, foot = rectify_box((100, 100, 120, 140), CAMERA, NO_DISTORTION, CAMERA)
    corners = [equidistant(p) for p in ((100, 100), (120, 100), (100, 140), (120, 140))]
    xs, ys = zip(*corners, strict=True)
    assert box == pytest.approx((min(xs), min(ys), max(xs), max(ys)), abs=1e-6)
    assert foot == pytest.approx(equidistant((110, 140)), abs=1e-6)


def test_canvas_intrinsics_centre_the_keypoints_across_the_canvas():
    points = np.array([[100, 200], [1100, 200], [600, 260]], dtype=float)
    matrix, (width, height) = canvas_intrinsics(points, CAMERA, NO_DISTORTION, CAMERA)
    mapped = rectify_points(points, CAMERA, NO_DISTORTION, matrix)
    assert width == 4096 and height % 2 == 0
    assert mapped[:, 0].min() == pytest.approx(4096 * 0.03)
    assert mapped[:, 0].max() == pytest.approx(4096 * 0.97)
    assert (mapped[:, 1].min() + mapped[:, 1].max()) / 2 == pytest.approx(height / 2)
    assert abs(np.ptp(mapped[:, 1]) * 3 - height) <= 1.5
