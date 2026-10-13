"""Compare scored KPI configurations side by side (Markdown tables and a CSV).

Each name is a folder under docs/production_kpi_validation/experiments/ written by
production_kpi_validation.py. All compared folders must share one evaluation grid.
Continuity is reported twice: on the common grid (identical frames for every
configuration) and on each run's own processed frames (native sampling).
Runtime comes from the experiment record, or for the saved production run from
its job timestamps (read-only database access; CPU time and memory unrecorded).

    python scripts/evaluation/compare_kpi_experiments.py 2560-s5 2560-s2 2560-s1 \\
        --csv docs/production_kpi_validation/experiments/stride_comparison.csv
"""

import argparse
import csv
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.config import Settings  # noqa: E402

FOLDER = ROOT / "docs/production_kpi_validation/experiments"
RUNS = ROOT / "storage/evaluation/production-kpi/experiments"
STAGES = ("detection", "tracking", "mapping")


def job_seconds(jobs: dict[str, int]) -> dict[str, float]:
    database = Path(Settings().database_url.removeprefix("sqlite:///")).resolve()
    db = sqlite3.connect(f"{database.as_uri()}?mode=ro", uri=True)
    try:
        seconds = {}
        for stage, job in jobs.items():
            started, finished = db.execute(
                "SELECT started_at, finished_at FROM processing_jobs WHERE id = ?",
                (job,),
            ).fetchone()
            seconds[stage] = (
                datetime.fromisoformat(finished) - datetime.fromisoformat(started)
            ).total_seconds()
        return seconds
    finally:
        db.close()


def runtime(folder: Path, summary: dict) -> dict:
    record = summary.get("experiment")
    if record:
        seconds = {stage: record["timings"][stage]["seconds"] for stage in STAGES}
        memory, source = record["peak_rss_mb"], "offline experiment"
        if record.get("detections_from"):
            # Tracker-only run: detection time and memory belong to the source run.
            reused = json.loads(
                (RUNS / record["detections_from"] / "experiment.json").read_text(
                    encoding="utf-8"
                )
            )
            memory = max(memory, reused["peak_rss_mb"])
            source = f"tracker-only; detection reused from {record['detections_from']}"
        return {
            "settings": record["settings"],
            "seconds": seconds,
            "cpu": sum(record["timings"][stage]["cpu_seconds"] for stage in STAGES),
            "memory": memory,
            "duration": record["video"]["duration_seconds"],
            "source": source,
        }
    config = json.loads(
        (folder / "production_config.json").read_text(encoding="utf-8")
    )["evaluated_production_run"]
    return {
        "settings": config["settings"],
        "seconds": job_seconds(
            {
                "detection": config["detection_job"]["id"],
                "tracking": config["tracking_job"]["id"],
                "mapping": config["coordinate_job"]["id"],
            }
        ),
        "cpu": None,
        "memory": None,
        "duration": config["video"]["duration_seconds"],
        "source": "saved production jobs (worker timestamps)",
    }


def row(name: str, base: Path = FOLDER) -> dict:
    folder = base / name
    summary = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
    cost = runtime(folder, summary)
    evaluation = summary["evaluation"]
    grid_detection = summary["detection"]["iou_curated_overlap"]
    grid_tracking = summary["tracking"]["iou_curated_overlap"]
    foot = summary["tracking"]["foot_protocol"]
    grid_coverage = summary["identity_coverage"]
    native = summary["native_processed_frames"]
    fragmentation = summary["fragmentation"]
    lifespan = fragmentation["track_lifespan_seconds"]
    transitions = fragmentation["identity_transitions"]
    instances = fragmentation["reference_instances_all_processed_frames_percent"]
    breaks = fragmentation["identity_break_sources"]
    speed = summary["movement"]["provider_speed"]
    sprints = summary["sprints"]["provider_speed"]["full_window"]
    total = sum(cost["seconds"].values())
    processed = evaluation["processed_frames"]
    return {
        "configuration": name,
        "image_size": cost["settings"]["yolo_image_size"],
        "frame_stride": cost["settings"]["detection_frame_stride"],
        "processed_frames": processed,
        "eval_step_frames": evaluation["eval_step_frames"],
        "evaluated_frames": evaluation["evaluated_frames"],
        # Common grid: identical frames for every configuration.
        "grid_idf1": grid_tracking["idf1"],
        "grid_idf1_5min": foot["tracking_full_window"]["idf1"],
        "grid_best_track_coverage_percent": grid_coverage["best_track_share_percent"][
            "median"
        ],
        "grid_fragments_per_player": grid_coverage["fragments_per_identity"]["median"],
        "grid_id_switches": grid_tracking["num_switches"],
        "grid_id_switches_5min": foot["tracking_full_window"]["num_switches"],
        "grid_all_track_coverage_percent": grid_coverage["any_track_share_percent"][
            "median"
        ],
        "grid_mota": grid_tracking["mota"],
        "grid_det_precision": grid_detection["precision"],
        "grid_det_recall": grid_detection["recall"],
        "grid_det_f1": grid_detection["f1"],
        "grid_det_ap50": grid_detection["ap50"],
        # Native: every processed frame of this run.
        "native_idf1": native["tracking_iou_curated_overlap"]["idf1"],
        "native_idf1_5min": native["foot_tracking_full_window"]["idf1"],
        "native_best_track_coverage_percent": native["identity_coverage"][
            "best_track_share_percent"
        ]["median"],
        "median_track_lifespan_s": lifespan["median"],
        "native_fragments_per_player": native["identity_coverage"][
            "fragments_per_identity"
        ]["median"],
        "detections_in_a_track_percent": fragmentation[
            "reported_detections_in_a_track_percent"
        ],
        "native_id_switches": native["tracking_iou_curated_overlap"]["num_switches"],
        "native_id_switches_5min": native["foot_tracking_full_window"]["num_switches"],
        "native_all_track_coverage_percent": native["identity_coverage"][
            "any_track_share_percent"
        ]["median"],
        "native_mota": native["tracking_iou_curated_overlap"]["mota"],
        "tracks_under_2s_percent": lifespan["percent_shorter_than"]["2s"],
        "tracks_under_5s_percent": lifespan["percent_shorter_than"]["5s"],
        "tracks_under_15s_percent": lifespan["percent_shorter_than"]["15s"],
        "longest_track_s": lifespan["max"],
        "predicted_track_ids": fragmentation["predicted_track_ids"],
        "gt_identities": fragmentation["reference_identities"],
        # Runtime and memory.
        "runtime_source": cost["source"],
        "detection_seconds": cost["seconds"]["detection"],
        "tracking_seconds": cost["seconds"]["tracking"],
        "mapping_seconds": cost["seconds"]["mapping"],
        "total_seconds": total,
        "times_real_time": total / cost["duration"],
        "detection_seconds_per_processed_frame": cost["seconds"]["detection"]
        / processed,
        "cpu_seconds": cost["cpu"],
        "peak_rss_mb": cost["memory"],
        # KPI consequences (common grid for detection and positions).
        "foot_det_precision": foot["detection_full_window"]["precision"],
        "foot_det_recall": foot["detection_full_window"]["recall"],
        "far_side_recall": foot["by_area_full_window"]["far_side"]["detection_recall"],
        "middle_recall": foot["by_area_full_window"]["middle"]["detection_recall"],
        "near_camera_recall": foot["by_area_full_window"]["near_camera"][
            "detection_recall"
        ],
        "matched_instances_percent": summary["position_accuracy"][
            "matched_instances_percent"
        ],
        "position_error_median_m": summary["position_accuracy"]["matched_raw"][
            "median"
        ],
        "movement_segments": speed["segments"],
        "movement_reference_time_percent": speed["share_of_reference_time_percent"],
        "distance_pooled_error_percent": speed["distance"][
            "pooled_relative_error_percent"
        ],
        "average_speed_mae_mps": speed["average_speed_mps"]["mae"],
        "peak_speed_mae_mps": speed["peak_speed_mps"].get("mae"),
        "sprint_reference_events": sprints["reference_events"],
        "sprint_tp": sprints["tp"],
        "sprint_fp": sprints["fp"],
        # Diagnosis (every processed frame).
        "instances_in_a_track_percent": instances["in_a_track"],
        "instances_detected_not_tracked_percent": instances["detected_not_in_a_track"],
        "instances_not_detected_percent": instances["not_detected_not_in_a_track"],
        "transitions": transitions["transitions"],
        "transitions_per_player_median": transitions["per_reference_identity"][
            "median"
        ],
        "transition_next_frame_percent": transitions["timing_percent"][
            "next_processed_frame"
        ],
        "transition_within_buffer_percent": transitions["timing_percent"][
            "within_track_buffer"
        ],
        "transition_beyond_buffer_percent": transitions["timing_percent"][
            "beyond_track_buffer"
        ],
        "transition_gap_median_s": transitions["gap_seconds"].get("median"),
        "transition_to_existing_track_percent": transitions[
            "to_existing_track_percent"
        ],
        "gap_frames_detected_median_percent": transitions[
            "gap_frames_with_a_reported_detection_percent"
        ].get("median"),
        "track_buffer_seconds": transitions["track_buffer_seconds"],
        # Identity break sources (exclusive, D > E > A > C > B) and mechanisms.
        "breaks": breaks["breaks"],
        **{
            f"break_{name[0]}_percent": value
            for name, value in breaks["percent"].items()
        },
        **{
            f"mechanism_{name[0]}_percent": value
            for name, value in breaks["mechanism_percent_all_regions"].items()
        },
        **{
            f"strict_{name[0]}_percent": value
            for name, value in breaks[
                "mechanism_percent_reported_detections_only"
            ].items()
        },
        "B_to_existing_track_percent": breaks["to_existing_track_percent_by_mechanism"][
            "B_association_failed_with_continuous_detections"
        ],
        "B_consecutive_frames_percent": breaks[
            "between_consecutive_processed_frames_percent_by_mechanism"
        ]["B_association_failed_with_continuous_detections"],
        "C_to_existing_track_percent": breaks["to_existing_track_percent_by_mechanism"][
            "C_short_detection_gap_within_memory"
        ],
        "tracker_memory_seconds": breaks["tracker_memory_seconds"],
        **{
            f"two_or_more_{key}_percent": value
            for key, value in fragmentation[
                "reference_instances_with_two_or_more_nearby_percent"
            ].items()
        },
    }


def cell(value, digits: int = 2) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def table(title: str, rows: list[dict], columns: list[tuple[str, str, int]]) -> str:
    lines = [
        f"**{title}**",
        "",
        "| " + " | ".join(heading for heading, _, _ in columns) + " |",
        "|" + "|".join("---" for _ in columns) + "|",
    ]
    for item in rows:
        lines.append(
            "| "
            + " | ".join(cell(item[key], digits) for _, key, digits in columns)
            + " |"
        )
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("names", nargs="+")
    parser.add_argument("--csv", default=None)
    parser.add_argument(
        "--folder",
        default=str(FOLDER.relative_to(ROOT)),
        help="Folder holding the scored configurations",
    )
    args = parser.parse_args()
    rows = [row(name, ROOT / args.folder) for name in args.names]
    grids = {(r["eval_step_frames"], r["evaluated_frames"]) for r in rows}
    if len(grids) != 1:
        raise SystemExit(f"Configurations use different evaluation grids: {grids}")
    step, frames = grids.pop()
    first = ("Configuration", "configuration", 0)
    print(
        table(
            f"Continuity on the common grid (every {step}th frame, {frames} frames)",
            rows,
            [
                first,
                ("IDF1 62 s", "grid_idf1", 3),
                ("IDF1 5 min", "grid_idf1_5min", 3),
                ("Best-track cov. %", "grid_best_track_coverage_percent", 1),
                ("Fragments/player", "grid_fragments_per_player", 1),
                ("ID sw. 62 s", "grid_id_switches", 0),
                ("ID sw. 5 min", "grid_id_switches_5min", 0),
                ("All-track cov. %", "grid_all_track_coverage_percent", 1),
                ("MOTA 62 s", "grid_mota", 3),
                ("Det P", "grid_det_precision", 3),
                ("Det R", "grid_det_recall", 3),
                ("Det F1", "grid_det_f1", 3),
            ],
        )
    )
    print(
        table(
            "Continuity on each run's own processed frames (native sampling)",
            rows,
            [
                first,
                ("Processed frames", "processed_frames", 0),
                ("IDF1 62 s", "native_idf1", 3),
                ("IDF1 5 min", "native_idf1_5min", 3),
                ("Best-track cov. %", "native_best_track_coverage_percent", 1),
                ("Median lifespan s", "median_track_lifespan_s", 1),
                ("Fragments/player", "native_fragments_per_player", 1),
                ("Det. in tracks %", "detections_in_a_track_percent", 1),
                ("ID sw. 62 s", "native_id_switches", 0),
                ("ID sw. 5 min", "native_id_switches_5min", 0),
                ("All-track cov. %", "native_all_track_coverage_percent", 1),
                ("<2 s %", "tracks_under_2s_percent", 1),
                ("<5 s %", "tracks_under_5s_percent", 1),
                ("<15 s %", "tracks_under_15s_percent", 1),
                ("Track IDs (supporting)", "predicted_track_ids", 0),
                ("GT IDs", "gt_identities", 0),
            ],
        )
    )
    print(
        table(
            "Runtime and memory (300 s clip)",
            rows,
            [
                first,
                ("Detection s", "detection_seconds", 0),
                ("Tracking s", "tracking_seconds", 1),
                ("Mapping s", "mapping_seconds", 1),
                ("Total s", "total_seconds", 0),
                ("x real time", "times_real_time", 2),
                ("s/processed frame", "detection_seconds_per_processed_frame", 3),
                ("CPU s", "cpu_seconds", 0),
                ("Peak RSS MB", "peak_rss_mb", 0),
            ],
        )
    )
    print(
        table(
            "KPI consequences (detection and positions on the common grid)",
            rows,
            [
                first,
                ("Foot P", "foot_det_precision", 3),
                ("Foot R", "foot_det_recall", 3),
                ("Far-side R", "far_side_recall", 3),
                ("Middle R", "middle_recall", 3),
                ("Near-camera R", "near_camera_recall", 3),
                ("Matched %", "matched_instances_percent", 1),
                ("Pos. err. m", "position_error_median_m", 2),
                ("Segments", "movement_segments", 0),
                ("Ref. time %", "movement_reference_time_percent", 1),
                ("Dist. err. %", "distance_pooled_error_percent", 1),
                ("Avg MAE m/s", "average_speed_mae_mps", 2),
                ("Peak MAE m/s", "peak_speed_mae_mps", 2),
                ("Sprint TP", "sprint_tp", 0),
                ("Sprint FP", "sprint_fp", 0),
                ("Ref. sprints", "sprint_reference_events", 0),
            ],
        )
    )
    print(
        table(
            "Why players leave tracks (every processed frame)",
            rows,
            [
                first,
                ("In a track %", "instances_in_a_track_percent", 1),
                ("Detected, untracked %", "instances_detected_not_tracked_percent", 1),
                ("Undetected %", "instances_not_detected_percent", 1),
                ("Transitions", "transitions", 0),
                ("Per player", "transitions_per_player_median", 0),
                ("Next frame %", "transition_next_frame_percent", 1),
                ("Within buffer %", "transition_within_buffer_percent", 1),
                ("Beyond buffer %", "transition_beyond_buffer_percent", 1),
                ("Median gap s", "transition_gap_median_s", 2),
                ("To existing track %", "transition_to_existing_track_percent", 1),
                ("Gap frames detected %", "gap_frames_detected_median_percent", 0),
            ],
        )
    )
    print(
        table(
            "Identity break sources (every processed frame; exclusive D > E > A > "
            "C > B, then mechanisms in all regions)",
            rows,
            [
                first,
                ("Breaks", "breaks", 0),
                ("Memory s", "tracker_memory_seconds", 1),
                ("A absence > memory %", "break_A_percent", 1),
                ("B continuous dets %", "break_B_percent", 1),
                ("C short gap %", "break_C_percent", 1),
                ("D far side %", "break_D_percent", 1),
                ("E prev. track near %", "break_E_percent", 1),
                ("All regions: A %", "mechanism_A_percent", 1),
                ("B %", "mechanism_B_percent", 1),
                ("C %", "mechanism_C_percent", 1),
                ("E %", "mechanism_E_percent", 1),
                ("Strict (>= reported conf.): A %", "strict_A_percent", 1),
                ("B %", "strict_B_percent", 1),
                ("C %", "strict_C_percent", 1),
                ("E %", "strict_E_percent", 1),
                ("B at consecutive frames %", "B_consecutive_frames_percent", 1),
                ("B to existing track %", "B_to_existing_track_percent", 1),
                ("C to existing track %", "C_to_existing_track_percent", 1),
                ("2+ boxes on player %", "two_or_more_boxes_percent", 1),
                ("isolated %", "two_or_more_boxes_isolated_percent", 1),
                ("2+ tracks on player %", "two_or_more_tracks_percent", 1),
                ("isolated %", "two_or_more_tracks_isolated_percent", 1),
            ],
        )
    )
    if args.csv:
        with Path(args.csv).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
