"""A4 presentation of saved analytics. No CV or metric computation lives here."""

from pathlib import Path
from xml.sax.saxutils import escape

import reportlab
from reportlab.graphics.shapes import Drawing, Line, Rect, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import (
    LongTable,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    TableStyle,
)

from app.reports.data import ReportData, table_selection
from app.schemas.player_analytics import TrackHeatmapRead
from app.services.player_analytics_service import (
    SHORT_FRAGMENT_SECONDS,
    observation_coverage,
)

INK = colors.HexColor("#173449")
ACCENT = colors.HexColor("#16786e")
PALE = colors.HexColor("#edf4f6")
TEAM_NAMES = {"team_a": "Team A", "team_b": "Team B", "unknown": "Unknown"}
# Vera, bundled with ReportLab, covers little beyond Latin-1. DejaVu Sans, derived
# from Vera, adds Latin Extended, Greek and Cyrillic; Ubuntu ships it in
# fonts-dejavu-core. A paragraph Vera cannot draw switches to it when installed.
UNICODE_FONTS = (
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
)
LABEL_SOURCES = {
    "manual": "manual correction",
    "user_seeded": "selected team colours",
    "automatic": "automatic colour grouping",
}
SECTIONS = [
    "Match information",
    "Executive summary",
    "Data quality and coverage",
    "Track analytics",
    "Team tactical analytics",
    "Methodology and limitations",
]
TRACK_WARNING = (
    "Track IDs are computer-vision track fragments, not named footballers. A "
    "track's values describe only the time that track was observed; they are "
    "track-level estimates, not a player's full match performance."
)


def team_label(assignments: dict[int, str] | None, track_id: int) -> str:
    return (
        "Unavailable"
        if assignments is None
        else TEAM_NAMES.get(assignments.get(track_id, "unknown"), "Unknown")
    )


def number(
    value: float | int | None,
    suffix: str = "",
    digits: int = 1,
    *,
    missing: str = "Unavailable",
) -> str:
    return missing if value is None else f"{value:,.{digits}f}{suffix}"


def duration(value: float | None) -> str:
    if value is None:
        return "Unavailable"
    # Preserve short measured durations; only presentation is rounded.
    minutes, tenths = divmod(round(value * 10), 600)
    return f"{minutes}:{tenths / 10:04.1f}"


def heatmap_drawing(heatmap: TrackHeatmapRead) -> Drawing:
    length, width = heatmap.pitch_length_metres, heatmap.pitch_width_metres
    scale = min(445 / length, 320 / width)
    left, bottom = 30, 35
    drawing = Drawing(505, width * scale + 70)
    drawing.add(
        Rect(
            left, bottom, length * scale, width * scale, fillColor=PALE, strokeColor=INK
        )
    )
    maximum = max((cell.occupancy_fraction for cell in heatmap.cells), default=1)
    for cell in heatmap.cells:
        intensity = cell.occupancy_fraction / maximum
        color = colors.Color(
            0.86 - 0.77 * intensity, 0.94 - 0.48 * intensity, 0.93 - 0.49 * intensity
        )
        # PDF coordinates rise upwards. Pitch Y rises downwards from the top left.
        drawing.add(
            Rect(
                left + cell.x_min * scale,
                bottom + (width - cell.y_max) * scale,
                (cell.x_max - cell.x_min) * scale,
                (cell.y_max - cell.y_min) * scale,
                fillColor=color,
                strokeColor=None,
            )
        )
    drawing.add(
        Rect(
            left, bottom, length * scale, width * scale, fillColor=None, strokeColor=INK
        )
    )
    drawing.add(
        Line(
            left + length * scale / 2,
            bottom,
            left + length * scale / 2,
            bottom + width * scale,
            strokeColor=INK,
        )
    )
    drawing.add(
        String(
            left,
            bottom + width * scale + 12,
            "(0, 0) — X right; Y down",
            fontName="ReportRegular",
            fontSize=9,
        )
    )
    drawing.add(
        String(
            left,
            15,
            f"X: pitch length {length:g} m   |   Y: pitch width {width:g} m",
            fontName="ReportRegular",
            fontSize=9,
        )
    )
    return drawing


def build_report(data: ReportData, path: Path) -> list[str]:
    """Fixed ordering, timestamp input, embedded fonts and invariant PDF metadata."""
    fonts = Path(reportlab.__file__).parent / "fonts"
    faces = [
        ("ReportRegular", fonts / "Vera.ttf"),
        ("ReportBold", fonts / "VeraBd.ttf"),
    ]
    unicode_font = all(font.is_file() for font in UNICODE_FONTS)
    if unicode_font:
        faces += zip(("ReportUnicode", "ReportUnicodeBold"), UNICODE_FONTS, strict=True)
    for name, file in faces:
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, str(file)))
    covered = set(pdfmetrics.getFont("ReportRegular").face.charToGlyph)
    unicode_covered = (
        set(pdfmetrics.getFont("ReportUnicode").face.charToGlyph)
        if unicode_font
        else set()
    )
    undisplayable = False
    styles = getSampleStyleSheet()
    for name in ("Normal", "BodyText", "Heading1", "Heading2", "Title"):
        styles[name].fontName = (
            "ReportBold"
            if name.startswith("Heading") or name == "Title"
            else "ReportRegular"
        )
        styles[name].textColor = INK
    styles["BodyText"].fontSize, styles["BodyText"].leading = 10, 15
    styles["Heading1"].fontSize, styles["Heading1"].leading = 18, 23
    styles.add(
        ParagraphStyle(
            "Cell", fontName="ReportRegular", fontSize=8.5, leading=11, textColor=INK
        )
    )
    styles.add(
        ParagraphStyle(
            "HeaderCell",
            parent=styles["Cell"],
            fontName="ReportBold",
            textColor=colors.white,
        )
    )
    story = []

    def p(text: object, style: str = "BodyText") -> Paragraph:
        nonlocal undisplayable
        text = str(text)
        glyphs = {ord(character) for character in text if not character.isspace()}
        if not glyphs <= covered:
            if glyphs <= unicode_covered:
                style = unicode_style(style)
            else:
                undisplayable = True
        # Match names are plain text; never permit Paragraph HTML/image execution.
        return Paragraph(escape(text), styles[style])

    def unicode_style(name: str) -> str:
        key = f"{name}Unicode"
        if key not in styles:
            base = styles[name]
            bold = base.fontName == "ReportBold"
            styles.add(
                ParagraphStyle(
                    key,
                    parent=base,
                    fontName="ReportUnicodeBold" if bold else "ReportUnicode",
                )
            )
        return key

    def heading(text: str) -> None:
        story.extend([Spacer(1, 10), p(text, "Heading1")])

    names = data.player_names or {}

    def track_label(track_id: int) -> str:
        """A track, with the player staff linked it to, if any."""
        name = names.get(track_id)
        return f"Track {track_id} · {name}" if name else f"Track {track_id}"

    def table(
        headers: list[str], rows: list[list], widths: list[float] | None = None
    ) -> None:
        cells = [[p(item, "HeaderCell") for item in headers]]
        cells.extend([[p(value, "Cell") for value in row] for row in rows])
        item = LongTable(cells, colWidths=widths, repeatRows=1, hAlign="LEFT")
        item.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), INK),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, PALE]),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 6),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                    ("TOPPADDING", (0, 0), (-1, -1), 7),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
                    ("LINEBELOW", (0, 0), (-1, 0), 1, ACCENT),
                ]
            )
        )
        story.append(item)

    meta = data.metadata
    timestamp = data.generated_at.strftime("%Y-%m-%d %H:%M UTC")
    story.extend(
        [
            p("FOOTLYTICS", "Title"),
            p("Match Analytics Report", "Heading1"),
            p(meta["title"], "Heading2"),
        ]
    )
    table(
        ["Match information", "Recorded value"],
        [
            ["Match", f"Match {meta['match_id']} · {meta['match_format']}"],
            ["Team A", meta["team_a"]],
            ["Team B", meta["team_b"]],
            ["Club", meta["club"]],
            ["Match date", meta["match_date"] or "Unavailable"],
            *([["Venue", meta["venue"]]] if meta["venue"] else []),
            [
                "Pitch",
                f"{meta['pitch_length_metres']:g} m length (X) × "
                f"{meta['pitch_width_metres']:g} m width (Y)",
            ],
            ["Generated", timestamp],
        ],
        [125, 386],
    )
    heading("Executive summary")
    if data.players is None:
        story.append(
            p("Player analytics: Unavailable. " + data.unavailable.get("players", ""))
        )
    else:
        story.append(
            p(
                f"Analyzed tracks: {len(data.players)}. Track IDs identify tracks "
                "within this Match, not named roster players."
            )
        )
        if data.coverage is not None:
            story.append(p(data.coverage.warning))
        if data.assignments is None:
            story.append(p("Effective team assignments: Unavailable."))
        else:
            counts = {
                team: sum(
                    team_label(data.assignments, row.track_id) == team
                    for row in data.players
                )
                for team in TEAM_NAMES.values()
            }
            story.append(
                p(
                    "Analyzed track assignments: "
                    + "; ".join(f"{label}: {count}" for label, count in counts.items())
                    + "."
                )
            )
            if data.label_sources is not None:
                sources = [data.label_sources.get(row.track_id) for row in data.players]
                story.append(
                    p(
                        "Label sources: "
                        + "; ".join(
                            f"{name}: {sources.count(key)}"
                            for key, name in LABEL_SOURCES.items()
                        )
                        + "."
                    )
                )
                if "automatic" in sources:
                    # Unseeded clusters are ordered by colour, not matched to a kit.
                    story.append(
                        p(
                            "Automatic colour grouping does not know which club "
                            f"wears which kit, so its Team A need not be "
                            f"{meta['team_a']}. Correct the labels or select team "
                            "colours, then regenerate, before relying on team splits."
                        )
                    )
    if data.teams is None:
        story.append(
            p(
                "Team tactical analytics: Unavailable. "
                + data.unavailable.get("tactics", "")
            )
        )
    else:
        story.append(
            p(
                "Valid tactical snapshots: "
                + "; ".join(
                    f"{TEAM_NAMES[row.team]}: {row.valid_snapshots}"
                    for row in data.teams
                )
                + "."
            )
        )
    story.append(
        p(
            "This report describes published observations. It does not rank "
            "players or infer tactical superiority."
        )
    )

    cover = data.coverage
    video = cover.video_duration_seconds if cover else None

    def share(seconds: float) -> str:
        # The CSV's rule: an unknown or inconsistent duration has no percentage.
        # A dash means unavailable (the table's convention; the word would wrap).
        percent = observation_coverage(seconds, video)["observed_coverage_percent"]
        return number(percent, "%", missing="—")

    story.append(PageBreak())
    heading("Data quality and coverage")
    story.append(p(TRACK_WARNING))
    rows: list[list[str]] = []
    if cover is None:
        rows.append(["Track coverage", "Unavailable — no current track analytics."])
    else:
        rows += [
            [
                "CV tracks analysed",
                f"{cover.track_count:,} ({cover.measured_track_count:,} with "
                "measured movement)",
            ],
            [
                "Observed time per track",
                f"median {number(cover.median_observed_seconds, ' s')}; 90th "
                f"percentile {number(cover.p90_observed_seconds, ' s')}; longest "
                f"{number(cover.longest_observed_seconds, ' s')}",
            ],
            [
                f"Tracks observed under {cover.short_fragment_seconds:g} s",
                f"{cover.short_fragment_count:,} of {cover.track_count:,} "
                f"({number(cover.short_fragment_percent, '%')})",
            ],
            [
                "Observed track time",
                f"{number(cover.total_observed_seconds, ' s')} over a "
                f"{number(video, ' s', 0)} video"
                + (
                    f"; on average {cover.mean_simultaneous_tracks:.1f} tracks "
                    "measured at once"
                    if cover.mean_simultaneous_tracks is not None
                    else ""
                ),
            ],
            [
                "Sprint-eligible tracks",
                "Unavailable (saved with an earlier method)"
                if cover.sprint_eligible_tracks is None
                else f"{cover.sprint_eligible_tracks:,} of {cover.track_count:,} "
                "have a continuous measured run long enough to decide",
            ],
        ]
    if data.assignments is None:
        rows.append(["Team classification", "Unavailable"])
    else:
        tracked = (
            [row.track_id for row in data.players]
            if data.players is not None
            else list(data.assignments)
        )
        labels = [team_label(data.assignments, track) for track in tracked]
        team_a, team_b = labels.count("Team A"), labels.count("Team B")
        unknown = labels.count("Unknown")
        rows.append(
            [
                "Team classification (tracks)",
                f"Team A {team_a:,}; Team B {team_b:,}; Unknown {unknown:,}"
                + (f" ({number(100 * unknown / len(labels), '%')})" if labels else ""),
            ]
        )
    if data.assigned_positions is not None:
        assigned, usable = data.assigned_positions
        rows.append(
            [
                "Team classification (positions)",
                f"{assigned:,} of {usable:,} usable positions belong to Team A or B "
                f"tracks"
                + (f" ({number(100 * assigned / usable, '%')})" if usable else ""),
            ]
        )
    calibration = data.calibration
    if calibration is None:
        rows.append(["Pitch calibration", "Unavailable for the current video."])
    else:
        rows.append(
            [
                "Pitch calibration",
                f"{calibration.fit_point_count} landmarks; fit residual "
                f"{calibration.fit_residual_metres:.2f} m"
                + (
                    " (exact four-point fit, about 0 by construction)"
                    if calibration.fit_residual_basis == "exact_four_point_fit"
                    else " (on the fitted landmarks)"
                ),
            ]
        )
        rows.append(
            [
                "Independent landmark check",
                f"leave-one-out mean {calibration.validation_mean_error_metres:.2f} m, "
                f"max {calibration.validation_max_error_metres:.2f} m over "
                f"{calibration.validation_point_count} landmarks"
                if calibration.validation_method == "leave_one_out"
                else "Not measured: this calibration is not independently validated.",
            ]
        )
    table(["Measure", "Value"], rows, [170, 341])
    if calibration is not None:
        story.append(p(calibration.note))

    story.append(PageBreak())
    heading("Track analytics")
    story.append(p(TRACK_WARNING))
    peak_window = cover.peak_speed_window_seconds if cover else None
    story.append(
        p(
            "Observed is measured movement time (minutes:seconds) and its share of "
            "the video, not minutes played. Distance and speeds use usable cleaned "
            "trajectory intervals. "
            + (
                f"Peak speed is the highest mean speed over at least {peak_window:g} s "
                "of continuous measured movement. "
                if peak_window
                else "Peak speed is unavailable for results saved before it was "
                "introduced; regenerate track analytics to calculate it. "
            )
            + "A dash (—) means unavailable; 'Insufficient coverage' means no "
            "continuous run was long enough to decide whether a sprint occurred."
        )
    )
    if data.players is None:
        story.append(p("Unavailable — no current track analytics result."))
    elif not data.players:
        story.append(p("No analyzed tracks in the current result."))
    else:
        shown = table_selection(data.players)

        def sprints(row) -> str:
            if not row.valid_interval_count:
                return "—"
            if row.sprint_eligible is False:
                return "Insufficient coverage"
            if row.sprint_eligible is None:
                return f"{row.sprint_count} (earlier rule)"
            return str(row.sprint_count)

        table(
            [
                "Track",
                "Effective team",
                "Observed",
                "Share of video",
                "Distance (m)",
                "Avg speed (km/h)",
                "Peak speed (km/h)",
                "Sprints",
            ],
            [
                [
                    track_label(row.track_id),
                    team_label(data.assignments, row.track_id),
                    duration(row.active_duration_seconds),
                    share(row.active_duration_seconds),
                    number(row.total_distance_metres)
                    if row.valid_interval_count
                    else "—",
                    number(row.average_speed_kmh, missing="—"),
                    number(row.peak_speed_kmh, missing="—"),
                    sprints(row),
                ]
                for row in shown
            ],
            [74, 60, 54, 56, 60, 66, 66, 75]
            if names
            else [52, 60, 54, 56, 60, 66, 66, 97],
        )
        listed = {row.track_id for row in shown}
        omitted = [row for row in data.players if row.track_id not in listed]
        story.append(
            p(
                f"Listed: {len(shown):,} of {len(data.players):,} tracks, longest "
                "observed first (tracks observed at least "
                f"{SHORT_FRAGMENT_SECONDS:g} s, or the longest few if too few "
                "qualify). This order reflects observation coverage, not performance."
                + (
                    f" The other {len(omitted):,} tracks (together "
                    f"{number(sum(r.active_duration_seconds for r in omitted), ' s')} "
                    "observed) are counted in Data quality and coverage and included "
                    "in full in the track analytics CSV export."
                    if omitted
                    else ""
                )
            )
        )
    if data.linked_players:
        heading("Linked players")
        story.append(
            p(
                "Staff linked these CV tracks to named squad players; the system "
                "does not identify players. Totals add only the linked tracks' "
                "measured time, so unlinked or unobserved periods add nothing and "
                "the values are not full-match statistics."
            )
        )
        table(
            [
                "Player",
                "Team",
                "Tracks",
                "Observed",
                "Share of video",
                "Distance (m)",
                "Avg speed (km/h)",
                "Peak speed (km/h)",
            ],
            [
                [
                    f"#{player.shirt_number} {player.player_name}"
                    if player.shirt_number
                    else player.player_name,
                    " / ".join(TEAM_NAMES[team] for team in player.teams) or "—",
                    ", ".join(str(track) for track in player.track_ids),
                    duration(player.active_duration_seconds),
                    share(player.active_duration_seconds),
                    number(player.total_distance_metres)
                    if player.analyzed_track_ids
                    else "—",
                    number(player.average_speed_kmh, missing="—"),
                    number(player.peak_speed_kmh, missing="—"),
                ]
                for player in data.linked_players
            ],
            [101, 50, 70, 50, 52, 58, 64, 66],
        )
        clashes = [
            f"{player.player_name}: Tracks {a} and {b}"
            for player in data.linked_players
            for a, b in player.simultaneous_track_pairs
        ]
        if clashes:
            story.append(
                p(
                    "Check these links: each pair was measured at the same time, so "
                    "at most one track can be the player — " + "; ".join(clashes) + "."
                )
            )
    story.append(PageBreak())
    heading("Team tactical analytics")
    story.append(
        p(
            "Visible team geometry only. Width = Y-axis range; depth = X-axis "
            "range. Values are averages over valid snapshots, with optional "
            "metrics using their own reported coverage."
        )
    )
    if data.teams is None:
        story.append(p("Unavailable — no current team tactical analytics result."))
    else:
        by_team = {row.team: row for row in data.teams}
        metrics = [
            ("Valid snapshots", "valid_snapshots", "", 0),
            ("Insufficient snapshots", "insufficient_snapshots", "", 0),
            ("Average visible players", "avg_visible_players", "", 1),
            ("Average centroid X", "avg_centroid_x", " m", 1),
            ("Average centroid Y", "avg_centroid_y", " m", 1),
            ("Average width (Y range)", "avg_width_metres", " m", 1),
            ("Average depth (X range)", "avg_depth_metres", " m", 1),
            ("Compactness radius", "avg_compactness_radius_metres", " m", 1),
            ("Average pairwise spacing", "avg_pairwise_distance_metres", " m", 1),
            ("Convex hull / footprint area", "avg_convex_hull_area_m2", " m²", 1),
            ("Hull snapshots", "hull_snapshots", "", 0),
            ("Bounding box area", "avg_bounding_box_area_m2", " m²", 1),
            (
                "Between-team centroid separation",
                "avg_centroid_distance_to_opponent_metres",
                " m",
                1,
            ),
            ("Both teams valid snapshots", "both_teams_valid_snapshots", "", 0),
        ]
        table(
            ["Published metric", "Team A", "Team B"],
            [
                [
                    label,
                    *[
                        number(getattr(by_team[team], field), unit, digits)
                        for team in ("team_a", "team_b")
                    ],
                ]
                for label, field, unit, digits in metrics
            ],
            [245, 133, 133],
        )

    for heatmap in data.heatmaps:
        story.append(PageBreak())
        heading(f"{track_label(heatmap.track_id)} — pitch occupancy")
        story.append(
            p(
                f"{team_label(data.assignments, heatmap.track_id)}. Saved Phase 11 "
                "occupancy; darker cells show a greater share of this track's "
                "active duration. Unobserved cells have no recorded occupancy."
            )
        )
        story.extend([Spacer(1, 16), heatmap_drawing(heatmap), Spacer(1, 12)])
        story.append(
            p(
                "Recorded occupancy duration: "
                f"{duration(heatmap.total_occupancy_seconds)}. "
                f"Cells: {heatmap.bins_x} × {heatmap.bins_y}."
            )
        )
        if heatmap.observed_coverage_percent is not None:
            story.append(
                p(
                    f"This CV track covers {heatmap.observed_coverage_percent:.1f}% of "
                    "the video; the map shows only that observed time and may be "
                    "one fragment of a player's appearance."
                )
            )
        story.append(
            p(
                f"Detail pages show up to {data.heatmap_limit} tracks with the "
                "longest observed duration. This selection reflects observation "
                "coverage and is not a performance ranking."
            )
        )

    story.append(PageBreak())
    heading("Methodology and limitations")
    story.append(
        p(
            "Recorded Match video > YOLO player detection > ByteTrack tracking > "
            "jersey-based team assignment > pitch calibration / homography > "
            "bounding-box bottom-centre ground point > cleaned pitch trajectories "
            "> player analytics > team spatial analytics."
        )
    )
    story.append(
        p(
            "This report reads saved Phase 11 and Phase 12 outputs and effective "
            "team assignments. It does not rerun processing or recalculate metrics. "
            "Pitch coordinates are metres: X is length; Y is width."
        )
    )
    sustained = cover is not None and cover.sprint_method == "sustained_window_mean_v1"
    if data.sprint_threshold_mps is not None:
        story.append(
            p(
                "Published sprint settings: threshold "
                f"{data.sprint_threshold_mps:g} m/s; minimum duration "
                f"{data.sprint_min_duration_seconds:g} s. "
                + (
                    f"A sprint is a continuous period whose mean speed over any "
                    f"{peak_window:g} s span stays at or above the threshold, "
                    "trimmed to its first and last window above it. One slower or "
                    "faster window cannot end or create a sprint; gaps and "
                    "rejected observations still end it (nothing is interpolated). "
                    "Tracks without a long enough continuous run are reported as "
                    "insufficient coverage, not as zero sprints. "
                    if sustained and peak_window
                    else "Results saved with the earlier rule required consecutive "
                    "windows above the threshold. "
                )
                + "These thresholds are configurable."
            )
        )
    if data.speed_window_seconds is not None:
        story.append(
            p(
                "Distance and speeds use straight-line displacement over movement "
                f"windows of at least {data.speed_window_seconds:g} s. "
                + (
                    f"Peak speed is the highest mean over at least {peak_window:g} s "
                    "of continuous measurement; the fastest single window (raw, "
                    "sensitive to one-sample position jumps) appears only in the CSV "
                    "export as max_speed."
                    if peak_window
                    else "The saved maximum speed is the fastest such window, not an "
                    "instantaneous peak, and is sensitive to one-sample position "
                    "jumps."
                )
                if data.speed_window_seconds
                else "Distance and speeds use every consecutive observation pair; "
                "maximum speed is the fastest such interval."
            )
        )
    for limitation in [
        TRACK_WARNING,
        "Track IDs are Match-specific and are not automatically named roster players.",
        "Occlusion and visibility changes can cause tracking errors and ID switches.",
        "Calibration quality and camera motion affect physical position accuracy. "
        "A calibration's fit residual is not an accuracy measurement; positions, "
        "distances and speeds have not been validated against ground truth.",
        "Positions slightly beyond the touch or goal lines (within the configured "
        "boundary tolerance) are kept as near-boundary observations; positions "
        "are never moved onto the pitch.",
        "Missing movement cannot be recovered; sampled trajectories may "
        "underestimate real distance.",
        "Sprint thresholds are configurable; results inherit upstream "
        "processing and analytics accuracy.",
        "Tactical metrics describe visible geometry. Unknown team labels "
        "reduce tactical coverage.",
        "Attacking direction, formations and player performance rankings "
        "are not inferred.",
        "The experimental ball and event results (possession, passes, turnovers, "
        "shot candidates) are not included, and no xG is computed.",
        "Unavailable analytics remain unavailable. This is a descriptive report, "
        "not an automated coaching judgment.",
        "A stored report is a snapshot. Regenerate after relevant metadata, "
        "assignments or analytics change.",
    ]:
        story.append(p("• " + limitation))
    if data.source_jobs:
        story.append(
            p(
                "Published sources: "
                + "; ".join(
                    f"{label} job {job_id}"
                    for label, job_id in data.source_jobs.items()
                )
                + "."
            )
        )

    if undisplayable:
        story.append(
            p(
                "Some names use characters that this report's fonts cannot display; "
                "they may appear as blank boxes."
            )
        )

    def footer(canvas: Canvas, document) -> None:
        canvas.saveState()
        canvas.setStrokeColor(ACCENT)
        canvas.line(42, 39, A4[0] - 42, 39)
        canvas.setFont("ReportRegular", 8)
        canvas.setFillColor(INK)
        canvas.drawString(
            42, 25, f"FOOTLYTICS · Match {meta['match_id']} · {timestamp}"
        )
        canvas.drawRightString(A4[0] - 42, 25, f"Page {document.page}")
        canvas.restoreState()

    document = SimpleDocTemplate(
        str(path),
        pagesize=A4,
        leftMargin=42,
        rightMargin=42,
        topMargin=42,
        bottomMargin=54,
        title=f"FOOTLYTICS Match {meta['match_id']} Analytics",
        author="FOOTLYTICS",
        pageCompression=1,
        invariant=1,
    )
    document.build(
        story,
        onFirstPage=footer,
        onLaterPages=footer,
    )
    sections = list(SECTIONS)
    if data.linked_players:
        sections.insert(sections.index("Track analytics") + 1, "Linked players")
    return [*sections, *(["Track heatmaps"] if data.heatmaps else [])]
