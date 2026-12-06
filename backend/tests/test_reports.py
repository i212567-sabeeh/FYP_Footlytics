"""Portable PDF layout, safe plain-text rendering and strict validation."""

from dataclasses import replace
from datetime import UTC, datetime

import pytest
from pypdf import PdfReader
from pypdf.errors import PdfReadError
from report_fixtures import player, team
from reportlab.graphics.shapes import Rect

from app.reports import builder
from app.reports.builder import build_report, duration, heatmap_drawing
from app.reports.data import ReportData
from app.schemas.player_analytics import HeatmapCell, TrackHeatmapRead
from app.services.domain_common import DomainError
from app.services.report_artifacts import ReportArtifact, validate_pdf
from app.services.report_service import PLAYER_COLUMNS, csv_cell, player_csv_row


@pytest.fixture
def report_data():
    return ReportData(
        metadata=dict(
            match_id=42,
            title='United <img src="/private/secret"> & Rovers',
            club="Local Club",
            team_a="United",
            team_b="Rovers",
            match_date="2026-10-04",
            match_format="5v5",
            venue=None,
            pitch_length_metres=30,
            pitch_width_metres=20,
        ),
        generated_at=datetime(2026, 10, 4, 12, tzinfo=UTC),
        assignments={1: "team_a", 2: "team_b"},
        players=[player(), player(2, True)],
        teams=[team(), team("team_b", True)],
        heatmaps=[],
        unavailable={},
        source_jobs={},
        sprint_threshold_mps=7,
        sprint_min_duration_seconds=0.1,
        heatmap_limit=4,
    )


def test_pdf_content_nulls_units_safe_markup_and_determinism(tmp_path, report_data):
    one, two = tmp_path / "one.pdf", tmp_path / "two.pdf"
    build_report(report_data, one)
    build_report(report_data, two)
    assert one.read_bytes() == two.read_bytes()
    pages, size = validate_pdf(one)
    assert pages >= 4 and size > 1000
    reader = PdfReader(one)
    text = "\n".join(page.extract_text() for page in reader.pages)
    for expected in (
        "FOOTLYTICS",
        "Match 42",
        "United",
        "Rovers",
        "Unavailable",
        "36.0",
        "0:00.1",
        "Track 2",
        "Team A",
        "Team B",
        "Average width (Y range)",
        "Average depth (X range)",
        "3.0 m",
        "4.0 m",
        "2.3 m",
        "Methodology and limitations",
    ):
        assert expected in text
    assert (
        'img src="/private/secret"' in text
    )  # Literal text, never an external image/file read.
    assert "nan" not in text.lower().split() and "None" not in text
    assert all(
        f"Page {i}" in page.extract_text() for i, page in enumerate(reader.pages, 1)
    )


def test_unmeasured_movement_is_a_dash_and_speed_window_is_stated(
    tmp_path, report_data
):
    path = tmp_path / "report.pdf"
    build_report(replace(report_data, speed_window_seconds=0.2), path)
    text = "\n".join(page.extract_text() for page in PdfReader(path).pages)
    # Track 2 has no measured movement window: no zero distance or sprint count.
    # Extracted table cells are one per line, in column order; without a video
    # duration the share of video is unavailable rather than guessed.
    lines = text.splitlines()
    start = lines.index("Track 2")
    assert lines[start + 1 : start + 8] == [
        "Team B",
        "0:00.0",
        "—",
        "—",
        "—",
        "—",
        "—",
    ]
    assert "windows of at least 0.2 s" in text.replace("\n", " ")
    assert "not an instantaneous peak" in text.replace("\n", " ")


def long_player(track):
    """A track observed long enough (20 s) to be listed individually."""
    return player(track).model_copy(
        update=dict(
            active_duration_seconds=20,
            total_distance_metres=100,
            average_speed_mps=5,
            average_speed_kmh=18,
            sprint_count=0,
            sprint_distance_metres=0,
            sprint_duration_seconds=0,
            peak_speed_mps=6,
            peak_speed_kmh=21.6,
            longest_continuous_seconds=20,
            sprint_eligible=True,
        )
    )


def test_many_tracks_are_bounded_longest_first_and_repeat_headers(
    tmp_path, report_data
):
    path = tmp_path / "many.pdf"
    players = [long_player(i) for i in range(1, 181)] + [player(181)]
    build_report(replace(report_data, players=players), path)
    pages = [page.extract_text() for page in PdfReader(path).pages]
    text = "\n".join(pages)
    assert "Track 50\n" in text and "Track 51\n" not in text and "Track 181" not in text
    assert "Listed: 50 of 181 tracks" in " ".join(text.split())
    assert "The other 131 tracks" in " ".join(text.split())
    assert sum("Effective" in page and "Sprints" in page for page in pages) >= 2
    assert all(len(page) > 100 for page in pages)


def coverage_summary(video_duration_seconds: float = 300):
    from app.schemas.player_analytics import TrackCoverageSummary

    return TrackCoverageSummary(
        match_id=42,
        video_id=1,
        job_id=2,
        video_duration_seconds=video_duration_seconds,
        track_count=2,
        measured_track_count=1,
        total_observed_seconds=0.1,
        mean_simultaneous_tracks=0.1 / video_duration_seconds,
        median_observed_seconds=0.05,
        p90_observed_seconds=0.1,
        longest_observed_seconds=0.1,
        short_fragment_seconds=15,
        short_fragment_count=2,
        short_fragment_percent=100,
        sprint_eligible_tracks=0,
        speed_window_seconds=0.2,
        peak_speed_window_seconds=1,
        sprint_speed_threshold_mps=7,
        sprint_min_duration_seconds=1,
        sprint_method="sustained_window_mean_v1",
        warning="Track IDs are CV track fragments, not footballers.",
    )


def test_data_quality_section_and_honest_sprint_and_calibration_text(
    tmp_path, report_data
):
    from app.schemas.calibration import CalibrationQualityRead

    coverage = coverage_summary()
    calibration = CalibrationQualityRead(
        fit_point_count=4,
        fit_residual_metres=0.0,
        fit_residual_basis="exact_four_point_fit",
        validation_method="none",
        validation_point_count=0,
        validation_mean_error_metres=None,
        validation_max_error_metres=None,
        note="Four landmarks define the homography exactly.",
    )
    fragment = player(1).model_copy(
        update=dict(
            sprint_count=0,
            sprint_distance_metres=0,
            sprint_duration_seconds=0,
            sprint_eligible=False,
            longest_continuous_seconds=0.1,
        )
    )
    path = tmp_path / "quality.pdf"
    build_report(
        replace(
            report_data,
            players=[fragment, player(2, True)],
            coverage=coverage,
            calibration=calibration,
            assigned_positions=(17, 20),
            speed_window_seconds=0.2,
        ),
        path,
    )
    text = " ".join(" ".join(p.extract_text() for p in PdfReader(path).pages).split())
    for expected in (
        "Data quality and coverage",
        "computer-vision track fragments, not named footballers",
        "2 (1 with measured movement)",
        "Tracks observed under 15 s 2 of 2 (100.0%)",
        "Team A 1; Team B 1; Unknown 0 (0.0%)",
        "17 of 20 usable positions belong to Team A or B tracks (85.0%)",
        "4 landmarks; fit residual 0.00 m (exact four-point fit, about 0 by "
        "construction)",
        "Not measured: this calibration is not independently validated.",
        "Insufficient coverage",
        "highest mean speed over at least 1 s of continuous measured movement",
        "insufficient coverage, not as zero sprints",
        "Track analytics",
    ):
        assert expected in text, expected
    assert "Max speed (km/h)" not in text


def test_label_sources_and_the_automatic_label_caveat_are_stated(tmp_path, report_data):
    def text(sources):
        path = tmp_path / "sources.pdf"
        build_report(replace(report_data, label_sources=sources), path)
        pages = " ".join(page.extract_text() for page in PdfReader(path).pages)
        return " ".join(pages.split())

    automatic = text({1: "manual", 2: "automatic", 99: "automatic"})
    assert (
        "Label sources: manual correction: 1; selected team colours: 0; "
        "automatic colour grouping: 1." in automatic
    )  # Track 99 is labelled but not analysed, like the counts above it.
    assert "its Team A need not be United" in automatic
    seeded = text({1: "user_seeded", 2: "manual"})
    assert "selected team colours: 1" in seeded and "need not be" not in seeded


UNICODE_NAME = "Łódź Ğalata Спартак"


def unicode_report(tmp_path, report_data):
    path = tmp_path / "unicode.pdf"
    metadata = {**report_data.metadata, "team_a": UNICODE_NAME}
    build_report(replace(report_data, metadata=metadata), path)
    reader = PdfReader(path)
    fonts = {
        str(font.get_object()["/BaseFont"])
        for page in reader.pages
        for font in page["/Resources"]["/Font"].values()
    }
    return " ".join(page.extract_text() for page in reader.pages), fonts


@pytest.mark.skipif(
    not all(path.is_file() for path in builder.UNICODE_FONTS),
    reason="DejaVu Sans (fonts-dejavu-core) is not installed",
)
def test_names_outside_the_report_font_use_a_unicode_font(tmp_path, report_data):
    text, fonts = unicode_report(tmp_path, report_data)
    assert UNICODE_NAME in text and any("DejaVu" in font for font in fonts)
    assert "cannot display" not in text


def test_without_a_unicode_font_the_report_says_names_may_not_display(
    tmp_path, report_data, monkeypatch
):
    monkeypatch.setattr(builder, "UNICODE_FONTS", (tmp_path / "missing.ttf",))
    text, fonts = unicode_report(tmp_path, report_data)
    assert "cannot display; they may appear as blank boxes" in " ".join(text.split())
    assert not any("DejaVu" in font for font in fonts)


def test_share_of_video_is_unavailable_when_the_duration_is_inconsistent(
    tmp_path, report_data
):
    # Track 1 was observed for 0.1 s of a reported 0.05 s video: no percentage.
    path = tmp_path / "share.pdf"
    build_report(replace(report_data, coverage=coverage_summary(0.05)), path)
    text = " ".join(" ".join(p.extract_text() for p in PdfReader(path).pages).split())
    assert "200.0%" not in text and "Share of video" in text


@pytest.mark.parametrize("missing", ["players", "teams", "both"])
def test_partial_families_are_explicit(tmp_path, report_data, missing):
    changes = {name: None for name in ("players", "teams") if missing in (name, "both")}
    path = tmp_path / "partial.pdf"
    build_report(replace(report_data, **changes), path)
    text = " ".join(page.extract_text() for page in PdfReader(path).pages)
    if "players" in changes:
        assert "no current track analytics result" in text and "Track 1" not in text
    if "teams" in changes:
        assert (
            "no current team tactical analytics result" in text
            and "Average width" not in text
        )


def test_heatmap_respects_length_x_width_y(tmp_path, report_data):
    heatmap = TrackHeatmapRead(
        match_id=42,
        video_id=1,
        job_id=2,
        trajectory_job_id=3,
        track_id=1,
        pitch_length_metres=30,
        pitch_width_metres=20,
        bins_x=3,
        bins_y=2,
        total_occupancy_seconds=0.1,
        cells=[
            HeatmapCell(
                track_id=1,
                x_bin=2,
                y_bin=0,
                x_min=20,
                x_max=30,
                y_min=0,
                y_max=10,
                occupancy_seconds=0.1,
                occupancy_fraction=1,
            )
        ],
    )
    graphic = heatmap_drawing(heatmap)
    cell = [shape for shape in graphic.contents if isinstance(shape, Rect)][1]
    scale = 445 / 30
    assert cell.x == pytest.approx(30 + 20 * scale)
    assert cell.y == pytest.approx(35 + 10 * scale)  # Y=0 occupies the TOP half.
    path = tmp_path / "heatmap.pdf"
    build_report(replace(report_data, heatmaps=[heatmap]), path)
    assert "pitch occupancy" in " ".join(
        page.extract_text() for page in PdfReader(path).pages
    )


@pytest.mark.parametrize("payload", [b"", b"not a PDF", b"%PDF-1.4" + b"x" * 100])
def test_reject_invalid_pdf(tmp_path, payload):
    path = tmp_path / "bad.pdf"
    path.write_bytes(payload)
    with pytest.raises((ValueError, PdfReadError)):
        validate_pdf(path)


def test_reject_truncated_pdf(tmp_path, report_data):
    path = tmp_path / "truncated.pdf"
    build_report(report_data, path)
    path.write_bytes(path.read_bytes()[:-12])
    with pytest.raises(ValueError, match="Truncated"):
        validate_pdf(path)


@pytest.mark.parametrize(
    "value", ["=SUM(A1)", "+cmd", "-formula", "@cell", "\t =formula"]
)
def test_spreadsheet_text_escaped(value):
    assert csv_cell(value) == "'" + value


def test_player_csv_marks_unmeasurable_sprints_and_adds_coverage():
    fragment = player(1).model_copy(
        update=dict(
            sprint_count=0,
            sprint_distance_metres=0,
            sprint_duration_seconds=0,
            sprint_eligible=False,
            longest_continuous_seconds=0.1,
        )
    )
    measured = long_player(2)
    rows = [
        dict(zip(PLAYER_COLUMNS, player_csv_row(row, {1: "team_a"}, 300), strict=True))
        for row in (fragment, measured, player(3))
    ]
    assert rows[0]["sprint_detection"] == "insufficient_observation_coverage"
    assert rows[0]["sprint_count"] == rows[0]["sprint_distance_metres"] == ""
    assert rows[0]["effective_team"] == "Team A"
    assert rows[0]["observed_coverage_percent"] == pytest.approx(0.1 / 3)
    assert rows[1]["sprint_detection"] == "measured" and rows[1]["sprint_count"] == 0
    assert (rows[1]["peak_speed_mps"], rows[1]["peak_speed_kmh"]) == (6, 21.6)
    assert rows[1]["max_speed_mps"] == 10  # The raw window maximum is kept.
    assert (
        rows[2]["sprint_detection"] == "earlier_rule" and rows[2]["sprint_count"] == 1
    )
    assert rows[2]["effective_team"] == "Unknown" and rows[2]["peak_speed_mps"] == ""
    no_video = player_csv_row(fragment, None, None)
    assert (
        dict(zip(PLAYER_COLUMNS, no_video, strict=True))["observed_coverage_percent"]
        == ""
    )


def test_csv_numeric_null_and_nonfinite():
    assert csv_cell(-3.25) == -3.25
    assert csv_cell(None) == ""
    for value in (float("nan"), float("inf"), -float("inf")):
        with pytest.raises(DomainError, match="invalid numerical"):
            csv_cell(value)


def test_duration_rounding_carries_at_minute_boundary():
    assert duration(59.96) == "1:00.0"
    assert duration(60.01) == "1:00.0"
    assert duration(0.1) == "0:00.1"
    assert duration(None) == "Unavailable"


def test_publication_collision_preserves_unowned_destination(settings):
    artifact = ReportArtifact(settings, 1, 2, 3, 0)
    artifact.path.parent.mkdir(parents=True)
    artifact.path.write_bytes(b"previous published report")
    with pytest.raises(FileExistsError), artifact:
        artifact.temporary.write_bytes(b"new attempt")
        artifact.publish()
    assert artifact.path.read_bytes() == b"previous published report"
    assert not artifact.temporary.exists()
