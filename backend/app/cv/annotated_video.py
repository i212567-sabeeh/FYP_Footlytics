"""Saved tracking boxes, team labels and the experimental ball drawn on video frames.

Everything drawn comes from saved results: nothing is detected or tracked again.
Between two processed frames a box is held, as the review shows it, and never
invented where the saved result has none.
"""

import logging
import math
import subprocess
import tempfile
import unicodedata
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from itertools import groupby
from operator import itemgetter
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np

from app.cv.video import VideoFrames

logger = logging.getLogger(__name__)

# BGR, matching the app: Team A sky blue, Team B amber, anything else slate.
TEAM_COLOURS = {"team_a": (248, 189, 56), "team_b": (36, 191, 251)}
NEUTRAL = (184, 163, 148)
INK = (23, 15, 2)  # Label text, dark on the light box colours.
BALL = (255, 255, 255)
TRAIL = (215, 215, 215)
FONT = cv2.FONT_HERSHEY_SIMPLEX
NAME_LENGTH = 20
# Hershey fonts draw ASCII only; these letters have no accent-free decomposition.
_LETTERS = str.maketrans(
    {
        "Đ": "D",
        "đ": "d",
        "Ł": "L",
        "ł": "l",
        "Ø": "O",
        "ø": "o",
        "ß": "ss",
        "Æ": "AE",
        "æ": "ae",
        "Œ": "OE",
        "œ": "oe",
        "Þ": "Th",
        "þ": "th",
        "ı": "i",
        "Ħ": "H",
        "ħ": "h",
    }
)
MISMATCH = (
    "The saved tracking or ball result does not match the source video's frames. "
    "Re-run detection and tracking for the current video, then retry."
)


class ExportError(Exception):
    """A failure whose message is shown to staff as it is."""


@dataclass(frozen=True)
class FrameBox:
    track_id: int
    x1: float
    y1: float
    x2: float
    y2: float


@dataclass(frozen=True)
class TrackLabel:
    team: str  # Effective team of the track's current assignment.
    player_name: str | None = None


@dataclass(frozen=True)
class BallPoint:
    x: float
    y: float
    interpolated: bool
    segment: int


@dataclass
class RenderResult:
    frame_count: int
    size: tuple[int, int]
    fps: float
    codec: str
    held_frames: int = 0
    ball_frames: int = 0
    tracks: set[int] = field(default_factory=set)


class Held:
    """The items of the latest processed frame, held until the next one.

    Observations arrive in frame order, one group per processed frame; a frame
    number that is unordered, off the sampling stride or past the decoded video
    is a ValueError.
    """

    def __init__(self, observations: Iterator[tuple[int, list]], stride: int):
        self.observations, self.stride = observations, stride
        self.pending = next(observations, None)
        self.shown: list = []
        self.source = -1

    def at(self, number: int) -> tuple[list, bool]:
        if number % self.stride == 0:
            self.source, self.shown = number, []
            if self.pending is not None and self.pending[0] < number:
                raise ValueError("Saved results are unordered or off the stride")
            if self.pending is not None and self.pending[0] == number:
                self.shown = self.pending[1]
                self.pending = next(self.observations, None)
        return self.shown, bool(self.shown) and number != self.source

    def finish(self) -> None:
        if self.pending is not None:
            raise ValueError("Saved results extend past the decoded video")


def frame_boxes(
    numbers: Iterable[int], observations: Iterator[tuple[int, list]], stride: int
) -> Iterator[tuple[int, list, bool]]:
    """Per decoded frame: the boxes to draw and whether they are held."""
    held = Held(observations, stride)
    for number in numbers:
        yield number, *held.at(number)
    held.finish()


def group_frames[T](rows: Iterable[tuple[int, T]]) -> Iterator[tuple[int, list[T]]]:
    """Consecutive rows of one frame number, as one group."""
    for number, group in groupby(rows, key=itemgetter(0)):
        yield number, [item for _, item in group]


def output_size(width: int, height: int, max_width: int) -> tuple[int, int]:
    """Even dimensions (H.264 4:2:0 needs them) within max_width, same aspect."""
    out_width = min(width, max_width) // 2 * 2
    if out_width < 2 or height < 2:
        raise ExportError("The source video is too small to export.")
    return out_width, max(2, round(height * out_width / width / 2) * 2)


def ascii_text(text: str) -> str:
    folded = unicodedata.normalize("NFKD", " ".join(text.split()).translate(_LETTERS))
    plain = "".join(c for c in folded if not unicodedata.combining(c))
    return plain.encode("ascii", "replace").decode("ascii")


def label_text(track_id: int, label: TrackLabel | None) -> str:
    name = label.player_name if label else None
    if not name:
        return f"ID {track_id}"
    name = ascii_text(name)
    if len(name) > NAME_LENGTH:
        name = name[: NAME_LENGTH - 3].rstrip() + "..."
    return f"{name} ({track_id})"


def time_code(seconds: float) -> str:
    minutes, rest = divmod(max(0.0, seconds), 60)
    return f"{int(minutes):02d}:{rest:04.1f}"


class Painter:
    """Draws one output frame; sizes follow the output height."""

    def __init__(
        self,
        source: tuple[int, int],
        output: tuple[int, int],
        labels: dict[int, TrackLabel],
        fps: float,
        ball: bool,
    ):
        self.source, self.output, self.labels = source, output, labels
        self.scale = (output[0] / source[0], output[1] / source[1])
        height = output[1]
        self.line = max(2, round(height / 360))
        self.font_scale = max(0.3, height / 1440)
        self.text_line = max(1, round(height / 720))
        self.pad = max(1, round(height / 240))
        self.radius = max(3, round(height / 160))
        self.trail: deque[tuple[int, BallPoint]] = deque()
        self.trail_frames = max(2, round(fps))  # About one second of positions.
        self.legend = [("Team A", TEAM_COLOURS["team_a"])]
        self.legend += [("Team B", TEAM_COLOURS["team_b"]), ("Unknown", NEUTRAL)]
        if ball:
            self.legend.append(("Ball (experimental)", BALL))

    def _point(self, x: float, y: float) -> tuple[int, int]:
        return round(x * self.scale[0]), round(y * self.scale[1])

    def _text_size(self, text: str) -> tuple[int, int, int]:
        (width, height), baseline = cv2.getTextSize(
            text, FONT, self.font_scale, self.text_line
        )
        return width, height, baseline

    def _label(self, image, x: int, y: int, text: str, colour) -> None:
        width, height, baseline = self._text_size(text)
        box_width, box_height = width + 2 * self.pad, height + baseline + 2 * self.pad
        x = max(0, min(x, image.shape[1] - box_width))
        # Above the box, or inside its top edge when the frame has no room.
        top = y - box_height if y - box_height >= 0 else y
        cv2.rectangle(
            image, (x, top), (x + box_width, top + box_height), colour, cv2.FILLED
        )
        cv2.putText(
            image,
            text,
            (x + self.pad, top + self.pad + height),
            FONT,
            self.font_scale,
            INK,
            self.text_line,
            cv2.LINE_AA,
        )

    def boxes(self, image, boxes: list[FrameBox]) -> None:
        drawn = []
        for box in boxes:
            label = self.labels.get(box.track_id)
            colour = TEAM_COLOURS.get(label.team if label else "", NEUTRAL)
            top_left = self._point(box.x1, box.y1)
            cv2.rectangle(
                image,
                top_left,
                self._point(box.x2, box.y2),
                colour,
                self.line,
                cv2.LINE_AA,
            )
            drawn.append((top_left, label_text(box.track_id, label), colour))
        # Labels last, so that no box line crosses a label.
        for (x, y), text, colour in drawn:
            self._label(image, x, y, text, colour)

    def ball(self, image, number: int, point: BallPoint | None) -> None:
        if point is None:
            return
        # The trail: this segment's positions from about the last second.
        while self.trail and (
            self.trail[0][0] <= number - self.trail_frames
            or self.trail[0][1].segment != point.segment
        ):
            self.trail.popleft()
        if not self.trail or self.trail[-1][1] != point:
            self.trail.append((number, point))
        path = np.array([self._point(p.x, p.y) for _, p in self.trail], np.int32)
        if len(path) > 1:
            cv2.polylines(
                image, [path], False, TRAIL, max(1, self.line - 1), cv2.LINE_AA
            )
        centre = self._point(point.x, point.y)
        if point.interpolated:  # Estimated between detections: a ring only.
            cv2.circle(image, centre, self.radius, BALL, self.line, cv2.LINE_AA)
        else:
            cv2.circle(image, centre, self.radius + 1, INK, cv2.FILLED, cv2.LINE_AA)
            cv2.circle(image, centre, self.radius, BALL, cv2.FILLED, cv2.LINE_AA)

    def caption(self, image, seconds: float) -> None:
        _, height, baseline = self._text_size("Ag")
        strip = height + baseline + 2 * self.pad
        top = image.shape[0] - strip
        region = image[top:]
        region[:] = (region * 0.35).astype(np.uint8)
        x = self.pad * 2
        for text, colour in self.legend:
            chip = (x + height, top + self.pad + height)
            cv2.rectangle(image, (x, top + self.pad), chip, colour, cv2.FILLED)
            x += height + self.pad * 2
            cv2.putText(
                image,
                text,
                (x, top + self.pad + height),
                FONT,
                self.font_scale,
                (235, 235, 235),
                self.text_line,
                cv2.LINE_AA,
            )
            x += self._text_size(text)[0] + self.pad * 4
        stamp = time_code(seconds)
        cv2.putText(
            image,
            stamp,
            (
                image.shape[1] - self._text_size(stamp)[0] - self.pad * 2,
                top + self.pad + height,
            ),
            FONT,
            self.font_scale,
            (235, 235, 235),
            self.text_line,
            cv2.LINE_AA,
        )


class Encoder(Protocol):
    codec: str

    def write(self, image) -> None: ...
    def close(self) -> None: ...
    def abort(self) -> None: ...


def h264_available(ffmpeg: str) -> bool:
    """Whether this ffmpeg can encode H.264 with libx264."""
    try:
        result = subprocess.run(
            [ffmpeg, "-hide_banner", "-encoders"],
            capture_output=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0 and b" libx264 " in result.stdout


class FfmpegEncoder:
    """H.264 for browsers and players: raw frames piped to ffmpeg's libx264."""

    codec = "h264"

    def __init__(self, ffmpeg: str, path: Path, size: tuple[int, int], fps: float):
        self.errors = tempfile.TemporaryFile()
        command = [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "-s",
            f"{size[0]}x{size[1]}",
            "-framerate",
            f"{fps:.6f}",
            "-i",
            "pipe:0",
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            "-f",
            "mp4",
            str(path),
        ]
        try:
            self.process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=self.errors,
            )
        except OSError:
            self.errors.close()
            raise ExportError("ffmpeg could not be started for the export.") from None

    def _failure(self) -> ExportError:
        self.errors.seek(0)
        detail = self.errors.read()[-2000:].decode("utf-8", "replace").strip()
        logger.error("ffmpeg failed during video export: %s", detail)
        return ExportError("ffmpeg could not encode the export. Check the worker log.")

    def write(self, image) -> None:
        try:
            self.process.stdin.write(np.ascontiguousarray(image).tobytes())
        except (BrokenPipeError, OSError):
            self.process.wait()
            raise self._failure() from None

    def close(self) -> None:
        try:
            self.process.stdin.close()
        except OSError:
            pass
        code = self.process.wait()
        try:
            if code != 0:
                raise self._failure()
        finally:
            self.errors.close()

    def abort(self) -> None:
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait()
        try:
            self.process.stdin.close()
        except OSError:
            pass
        self.errors.close()


class OpenCvEncoder:
    """The fallback: OpenCV's MPEG-4 Part 2, which some players cannot open."""

    codec = "mpeg4"

    def __init__(self, path: Path, size: tuple[int, int], fps: float):
        self.writer = cv2.VideoWriter(
            str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, size
        )
        if not self.writer.isOpened():
            raise ExportError("No video encoder is available for the export.")

    def write(self, image) -> None:
        self.writer.write(image)

    def close(self) -> None:
        self.writer.release()

    def abort(self) -> None:
        self.writer.release()


def open_encoder(ffmpeg: str, path: Path, size: tuple[int, int], fps: float) -> Encoder:
    if h264_available(ffmpeg):
        return FfmpegEncoder(ffmpeg, path, size, fps)
    return OpenCvEncoder(path, size, fps)


def render(
    video_path: Path,
    output: Path,
    *,
    expected_frames: int,
    frame_size: tuple[int, int],
    observations: Iterator[tuple[int, list[FrameBox]]],
    stride: int,
    labels: dict[int, TrackLabel],
    ball: Iterator[tuple[int, list[BallPoint]]] | None,
    ball_stride: int,
    max_width: int,
    ffmpeg: str,
    progress: Callable[[int], None],
) -> RenderResult:
    """Decode every frame, draw the saved results on it and encode the MP4."""
    size = output_size(*frame_size, max_width)
    boxes = Held(observations, stride)
    balls = Held(ball, ball_stride) if ball is not None else None
    with VideoFrames(video_path) as frames:
        fps = frames.fps
        if not math.isfinite(fps) or fps <= 0:
            raise ExportError("The source video's frame rate is unavailable.")
        painter = Painter(frame_size, size, labels, fps, ball is not None)
        encoder = open_encoder(ffmpeg, output, size, fps)
        result = RenderResult(0, size, fps, encoder.codec)
        try:
            for frame in frames:
                image = frame.image
                if (image.shape[1], image.shape[0]) != frame_size:
                    raise ExportError(MISMATCH)
                shown, held = boxes.at(frame.number)
                if size != frame_size:
                    image = cv2.resize(image, size, interpolation=cv2.INTER_AREA)
                painter.boxes(image, shown)
                if balls is not None:
                    points, _ = balls.at(frame.number)
                    painter.ball(image, frame.number, points[0] if points else None)
                    result.ball_frames += bool(points)
                painter.caption(image, frame.timestamp_seconds)
                encoder.write(image)
                result.frame_count += 1
                result.held_frames += held
                result.tracks.update(box.track_id for box in shown)
                progress(frame.number)
            boxes.finish()
            if balls is not None:
                balls.finish()
            if result.frame_count != expected_frames:
                raise ExportError(MISMATCH)
        except ValueError:
            encoder.abort()
            raise ExportError(MISMATCH) from None
        except BaseException:
            encoder.abort()
            raise
        encoder.close()
    return result


def validate_mp4(path: Path, frames: int, size: tuple[int, int]) -> int:
    """The published file opens, has every frame at the right size and decodes."""
    size_bytes = path.stat().st_size
    with path.open("rb") as stream:
        head = stream.read(12)
    if size_bytes < 64 or head[4:8] != b"ftyp":
        raise ExportError("The encoded video is not a valid MP4 file.")
    capture = cv2.VideoCapture(str(path), cv2.CAP_FFMPEG)
    try:
        count = capture.get(cv2.CAP_PROP_FRAME_COUNT)
        width = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
        height = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
        readable, image = capture.read() if capture.isOpened() else (False, None)
        if (
            not readable
            or image is None
            or (width, height) != size
            or (image.shape[1], image.shape[0]) != size
            or not math.isfinite(count)
            or round(count) != frames
        ):
            raise ExportError("The encoded video could not be read back completely.")
    finally:
        capture.release()
    return size_bytes
