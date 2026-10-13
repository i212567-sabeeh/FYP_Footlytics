"""SoccerTrack v2 ground truth for the production KPI validation (CC BY 4.0).

Release v1.2 aligns the game-state annotations (``gsr/``) with the released
video frame for frame: GSR frame k is 1-based video frame k of the half. Each
object annotation gives an image box in the raw panorama, a persistent player
identifier and a pitch position. Pitch coordinates are metric on 105 m x 68 m
with the origin at the centre spot, x to the right of the main camera's view and
y towards the touchline nearer the camera. The provider rounds every location to
1% of the pitch (1.05 m x 0.68 m); its raw export (``raw/``) has the same rounded
locations plus a per-frame speed. Only players and goalkeepers are annotated.

These helpers parse and convert; they never modify production outputs.
"""

import json
import math
import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass

import numpy as np

SECTION = re.compile(r'^    "(?P<name>[a-z_]+)": [\[{]')
ELEMENT_START = "        {"
ELEMENT_END = ("        }", "        },")


@dataclass(frozen=True)
class GsrObject:
    """One annotated player/goalkeeper box with its pitch position."""

    frame: int
    player_id: int
    role: str
    team: str
    jersey: str
    box: tuple[float, float, float, float]
    pitch: tuple[float, float]


@dataclass(frozen=True)
class ProviderSample:
    provider_frame: int
    match_time_ms: int
    period: str
    player_id: int
    location: tuple[float, float]
    speed: float | None


def frame_from_image_id(image_id: str) -> int:
    """GSR v1.2 image ids are "3" + 3-digit half id + 6-digit 1-based frame."""
    if not re.fullmatch(r"3\d{9}", image_id):
        raise ValueError(f"Unexpected GSR image id {image_id!r}")
    return int(image_id[-6:])


def parse_gsr_object(record: dict) -> GsrObject | None:
    """An object annotation, or None for pitch/camera records."""
    if record.get("supercategory") != "object" or "bbox_image" not in record:
        return None
    box, pitch = record["bbox_image"], record["bbox_pitch"]
    attributes = record.get("attributes") or {}
    x, y, w, h = (float(box[key]) for key in ("x", "y", "w", "h"))
    location = (float(pitch["x_bottom_middle"]), float(pitch["y_bottom_middle"]))
    if w <= 0 or h <= 0 or not all(map(math.isfinite, (x, y, w, h, *location))):
        raise ValueError("Invalid GSR object geometry")
    return GsrObject(
        frame=frame_from_image_id(str(record["image_id"])),
        player_id=int(attributes["player_id"]),
        role=str(attributes.get("role") or ""),
        team=str(attributes.get("team") or ""),
        jersey=str(attributes.get("jersey") or ""),
        box=(x, y, x + w, y + h),
        pitch=location,
    )


def gsr_objects(lines: Iterable[str]) -> Iterator[GsrObject]:
    """Stream object annotations from a pretty-printed (indent 4) GSR file.

    The files are several gigabytes, so elements of the top-level
    ``annotations`` array are parsed one at a time from their fixed indentation.
    """
    section, block = None, None
    for line in lines:
        text = line.rstrip("\r\n")
        if block is None:
            match = SECTION.match(text)
            if match:
                section = match["name"]
            elif section == "annotations" and text == ELEMENT_START:
                block = [text]
            continue
        block.append(text)
        if text in ELEMENT_END:
            source = "\n".join(block).rstrip(",")
            block = None
            parsed = parse_gsr_object(json.loads(source))
            if parsed is not None:
                yield parsed


def parse_location(text: str) -> tuple[float, float]:
    """Provider ``loc="[0.5, 0.27]"``: fractions of pitch length and width."""
    values = json.loads(text)
    if len(values) != 2 or not all(math.isfinite(float(v)) for v in values):
        raise ValueError(f"Invalid provider location {text!r}")
    return float(values[0]), float(values[1])


def parse_speed(text: str | None) -> float | None:
    if text in (None, "", "NA", "nan"):
        return None
    value = float(text)
    return value if math.isfinite(value) and value >= 0 else None


def centre_to_corner(
    point: tuple[float, float], length: float, width: float
) -> tuple[float, float]:
    """Centre-origin SoccerTrack metres to FOOTLYTICS corner-origin metres.

    Both conventions put x along the length to the right of the main camera's
    view and y across the pitch towards the near touchline.
    """
    return point[0] + length / 2, point[1] + width / 2


def fraction_to_corner(
    location: tuple[float, float], length: float, width: float
) -> tuple[float, float]:
    """Provider fractions of the pitch to corner-origin metres."""
    return location[0] * length, location[1] * width


def rounding_grid(length: float, width: float) -> tuple[float, float]:
    """The provider's location resolution: 1% of each pitch dimension."""
    return length / 100, width / 100


def alignment_scores(
    reference: Mapping[tuple[int, int], tuple[float, float]],
    other: Mapping[tuple[int, int], tuple[float, float]],
    offsets: Iterable[int],
    tolerance: float = 1e-6,
) -> dict[int, dict]:
    """For each frame offset, the share of reference (frame, player) positions
    equal to ``other`` at (frame + offset, player), among pairs present in both.

    Locations are rounded identically in both sources, so the true offset
    reproduces them exactly while a wrong one does not.
    """
    result = {}
    for offset in offsets:
        compared = equal = 0
        for (frame, player), point in reference.items():
            candidate = other.get((frame + offset, player))
            if candidate is None:
                continue
            compared += 1
            equal += math.dist(point, candidate) <= tolerance
        result[offset] = {
            "compared": compared,
            "equal_share": equal / compared if compared else None,
        }
    return result


def canvas_intrinsics(
    image_points: np.ndarray,
    camera: np.ndarray,
    distortion: np.ndarray,
    published_new_camera: np.ndarray,
    canvas_width: int = 4096,
    fill: float = 0.94,
) -> tuple[np.ndarray, tuple[int, int]]:
    """Rectified-canvas camera matrix used to render the production excerpt.

    Reproduces the excerpt preparation: the published fisheye model, with the
    published new camera matrix scaled so the annotated pitch keypoints span
    ``fill`` of the canvas width, centred, and a canvas height of three times
    their scaled vertical extent (even).
    """
    import cv2

    raw = np.asarray(image_points, dtype=np.float64).reshape(-1, 1, 2)
    rectified = cv2.fisheye.undistortPoints(
        raw, camera, distortion, P=published_new_camera
    ).reshape(-1, 2)
    scale = (canvas_width * fill) / np.ptp(rectified[:, 0])
    height = int(round(np.ptp(rectified[:, 1]) * scale * 3))
    height += height % 2
    matrix = published_new_camera.copy()
    matrix[0, 0] *= scale
    matrix[1, 1] *= scale
    centre = (rectified.min(axis=0) + rectified.max(axis=0)) / 2
    matrix[0, 2] = canvas_width / 2 - scale * (centre[0] - published_new_camera[0, 2])
    matrix[1, 2] = height / 2 - scale * (centre[1] - published_new_camera[1, 2])
    return matrix, (canvas_width, height)


def rectify_points(
    points: np.ndarray,
    camera: np.ndarray,
    distortion: np.ndarray,
    canvas_camera: np.ndarray,
) -> np.ndarray:
    """Raw panorama pixels to rectified-canvas pixels (production excerpt)."""
    import cv2

    raw = np.asarray(points, dtype=np.float64).reshape(-1, 1, 2)
    return cv2.fisheye.undistortPoints(
        raw, camera, distortion, P=canvas_camera
    ).reshape(-1, 2)


def rectify_boxes(
    boxes: np.ndarray,
    camera: np.ndarray,
    distortion: np.ndarray,
    canvas_camera: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Raw (n, 4) boxes to their axis-aligned canvas extents and bottom-centres.

    The four corners bound the mapped box; the bottom-centre is mapped itself,
    because the mapping is not linear.
    """
    x1, y1, x2, y2 = np.asarray(boxes, dtype=np.float64).reshape(-1, 4).T
    points = np.stack(
        [
            np.stack(pair, axis=1)
            for pair in ((x1, y1), (x2, y1), (x1, y2), (x2, y2), ((x1 + x2) / 2, y2))
        ],
        axis=1,
    )
    mapped = rectify_points(
        points.reshape(-1, 2), camera, distortion, canvas_camera
    ).reshape(-1, 5, 2)
    extent = np.concatenate([mapped[:, :4].min(axis=1), mapped[:, :4].max(axis=1)], 1)
    return extent, mapped[:, 4]


def rectify_box(
    box: tuple[float, float, float, float],
    camera: np.ndarray,
    distortion: np.ndarray,
    canvas_camera: np.ndarray,
) -> tuple[tuple[float, float, float, float], tuple[float, float]]:
    """A raw box's axis-aligned extent and bottom-centre in the canvas."""
    extent, foot = rectify_boxes(np.array([box]), camera, distortion, canvas_camera)
    return tuple(map(float, extent[0])), (float(foot[0, 0]), float(foot[0, 1]))
