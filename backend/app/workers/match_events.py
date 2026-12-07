"""Experimental possession, pass and shot inference (Phase 17) as a queued job.

Inputs are the current ball track (Phase 16), the cleaned player trajectories
and the effective team assignments, all in pitch metres. Every output is an
unvalidated heuristic; core analytics never depend on this job.
"""

import logging
import math
import time
from contextlib import closing

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.analytics.passes import link_spells
from app.analytics.possession import TEAMS, find_spells, possession_time
from app.analytics.shots import shot_candidates
from app.analytics.trajectory_rows import AnalyticsError, read_trajectories
from app.core.config import Settings, get_settings
from app.core.jobs import JobStatus, JobType
from app.cv.events import BallSample, EventParameters, classify, nearest_players
from app.database.base import utc_now
from app.database.session import create_database_engine, create_session_factory
from app.models.football import Match
from app.models.media import ProcessingJob
from app.schemas.events import EventSummary, MatchEvent, PossessionSpell, TeamEvents
from app.services.ball_service import ball_rows
from app.services.domain_common import DomainError
from app.services.event_artifacts import EventArtifacts
from app.services.event_inputs import EventInputs, current_event_inputs
from app.workers.state import fail, transition

logger = logging.getLogger(__name__)


class SupersededAttempt(Exception):
    pass


def infer_match_events(processing_job_id: int, attempt: int) -> None:
    settings = get_settings()
    engine = create_database_engine(settings.database_url)
    try:
        with create_session_factory(engine)() as session:
            if not transition(
                session,
                processing_job_id,
                attempt,
                expected=(JobStatus.QUEUED,),
                job_type=JobType.MATCH_EVENTS,
                status=JobStatus.RUNNING,
                current_stage="loading_inputs",
                progress_percent=0,
                started_at=utc_now(),
                finished_at=None,
                error_message=None,
            ):
                return
            try:
                _infer(session, processing_job_id, attempt, settings)
            except SupersededAttempt:
                session.rollback()
                logger.info(
                    "Match-event attempt %s/%s superseded", processing_job_id, attempt
                )
            except Exception as error:
                logger.exception(
                    "Match-event inference failed for job %s", processing_job_id
                )
                message = (
                    str(error)
                    if isinstance(error, AnalyticsError)
                    else error.detail
                    if isinstance(error, DomainError)
                    else "Match-event inference failed. "
                    "Check worker logs and storage, then retry."
                )
                fail(session, processing_job_id, attempt, message, error)
                raise
    finally:
        engine.dispose()


def _inputs(
    session: Session, job_id: int, attempt: int, settings: Settings
) -> EventInputs:
    session.expire_all()
    job = session.get(ProcessingJob, job_id)
    if job is None or job.attempt != attempt or job.status != JobStatus.RUNNING:
        raise SupersededAttempt
    match = session.get(Match, job.match_id)
    if match is None or match.is_archived or not match.club.is_active:
        raise DomainError(409, "Match events require an active club and match.")
    inputs = current_event_inputs(session, match, settings)
    if (
        inputs.trajectories.job.video_id != job.video_id
        or inputs.ball.version != job.ball_snapshot
        or inputs.trajectories.version != job.trajectory_snapshot
        or inputs.assignment_version != job.assignment_snapshot
    ):
        raise DomainError(
            409,
            "The ball track, cleaned trajectories or effective team assignments "
            "changed. Retry with current inputs.",
        )
    return inputs


def _running(session: Session, job_id: int, attempt: int, **values) -> None:
    if not transition(
        session, job_id, attempt, expected=(JobStatus.RUNNING,), **values
    ):
        raise SupersededAttempt


def parameters(settings: Settings) -> EventParameters:
    return EventParameters(
        control_radius_metres=settings.event_control_radius_metres,
        contest_margin_metres=settings.event_contest_margin_metres,
        min_control_frames=settings.event_min_control_frames,
        max_spell_gap_seconds=settings.event_max_spell_gap_seconds,
        max_link_seconds=settings.event_max_link_seconds,
        min_pass_distance_metres=settings.event_min_pass_distance_metres,
        shot_min_speed_mps=settings.event_shot_min_speed_mps,
        shot_max_distance_metres=settings.event_shot_max_distance_metres,
        shot_window_seconds=settings.event_shot_window_seconds,
        goal_margin_metres=settings.event_goal_margin_metres,
        sync_tolerance_seconds=settings.event_sync_tolerance_seconds,
    )


def ball_samples(inputs: EventInputs) -> list[BallSample]:
    samples = []
    with closing(ball_rows(inputs.ball)) as rows:
        for row in rows:
            mapped = row.pitch_x is not None and row.pitch_y is not None
            samples.append(
                BallSample(
                    row.frame_number,
                    row.timestamp_seconds,
                    (row.pitch_x, row.pitch_y) if mapped else None,
                    row.pitch_status == "outside",
                )
            )
    if len(samples) != inputs.ball.summary.processed_frames:
        raise DomainError(409, "The ball track changed or is incomplete.")
    return samples


def _infer(session: Session, job_id: int, attempt: int, settings: Settings) -> None:
    inputs = _inputs(session, job_id, attempt, settings)
    source = inputs.trajectories
    match_id, video_id = source.job.match_id, source.job.video_id
    length = source.summary.pitch_length_metres
    width = source.summary.pitch_width_metres
    rules = parameters(settings)
    session.commit()
    samples = ball_samples(inputs)
    _running(session, job_id, attempt, current_stage="matching_players")
    last_percent, last_update = -5, time.monotonic()

    def counted(rows):
        nonlocal last_percent, last_update
        total = max(1, source.summary.source_rows)
        for number, row in enumerate(rows, 1):
            yield row
            percent = min(90, int(90 * number / total))
            now = time.monotonic()
            if percent >= last_percent + 5 or now - last_update >= 5:
                _running(session, job_id, attempt, progress_percent=percent)
                last_percent, last_update = percent, now

    with closing(
        read_trajectories(
            source.path,
            source.summary,
            source.decoded_frames,
            source.frame_stride,
            source.duration,
        )
    ) as rows:
        nearest, synced = nearest_players(
            samples,
            counted(rows),
            inputs.assignments,
            source.frame_stride,
            rules.sync_tolerance_seconds,
        )
    _running(
        session, job_id, attempt, current_stage="inferring_events", progress_percent=90
    )
    frames = classify(samples, nearest, synced, rules)
    spells = find_spells(frames, rules)
    held = possession_time(frames, spells, rules)
    links = link_spells(frames, spells, rules)
    index = {spell: number for number, spell in enumerate(spells)}
    passers = {index[link.source] for link in links if link.kind == "pass"}
    shots = shot_candidates(frames, spells, passers, rules, length, width)
    events = [
        dict(
            event_type=link.kind,
            team=link.source.team,
            from_track_id=link.source.track_id,
            to_track_id=link.target.track_id,
            to_team=link.target.team,
            start=link.source.end,
            end=link.target.start,
            distance_metres=link.distance_metres,
            ball_observed_share=link.ball_observed_share,
        )
        for link in links
    ] + [
        dict(
            event_type="shot",
            team=shot.spell.team,
            from_track_id=shot.spell.track_id,
            start=shot.spell.end,
            end=shot.end,
            distance_metres=math.dist(shot.spell.end.position, shot.end.position),
            ball_observed_share=shot.ball_observed_share,
            ball_speed_mps=shot.speed_mps,
            target_goal=shot.target_goal,
            goal_distance_metres=shot.goal_distance_metres,
        )
        for shot in shots
    ]
    events.sort(key=lambda item: (item["start"].timestamp, item["event_type"]))
    states = {
        state: 0
        for state in (
            "no_ball",
            "out_of_play",
            "unsynced",
            "loose",
            "contested",
            "unattributed",
            "controlled",
        )
    }
    for frame in frames:
        states[frame.state] += 1
    attributed = held.attributed_seconds
    with EventArtifacts(settings, match_id, video_id, job_id, attempt) as artifacts:
        for number, spell in enumerate(spells, 1):
            assert spell.start.position is not None and spell.end.position is not None
            artifacts.write(
                "possession_spells",
                PossessionSpell(
                    spell_id=number,
                    track_id=spell.track_id,
                    team=spell.team,
                    start_frame=spell.start.frame,
                    end_frame=spell.end.frame,
                    start_seconds=spell.start.timestamp,
                    end_seconds=spell.end.timestamp,
                    control_frames=spell.control_frames,
                    start_x=spell.start.position[0],
                    start_y=spell.start.position[1],
                    end_x=spell.end.position[0],
                    end_y=spell.end.position[1],
                ),
            )
        for number, item in enumerate(events, 1):
            start, end = item.pop("start"), item.pop("end")
            artifacts.write(
                "match_events",
                MatchEvent(
                    event_id=number,
                    start_frame=start.frame,
                    end_frame=end.frame,
                    start_seconds=start.timestamp,
                    end_seconds=end.timestamp,
                    start_x=start.position[0],
                    start_y=start.position[1],
                    end_x=end.position[0],
                    end_y=end.position[1],
                    **item,
                ),
            )
        for team in TEAMS:
            artifacts.write(
                "team_events",
                TeamEvents(
                    team=team,
                    spells=sum(spell.team == team for spell in spells),
                    control_seconds=held.control_seconds[team],
                    possession_seconds=held.possession_seconds[team],
                    possession_share=held.possession_seconds[team] / attributed
                    if attributed > 0
                    else None,
                    passes=sum(
                        link.kind == "pass" and link.source.team == team
                        for link in links
                    ),
                    turnovers_lost=sum(
                        link.kind == "turnover" and link.source.team == team
                        for link in links
                    ),
                    turnovers_won=sum(
                        link.kind == "turnover" and link.target.team == team
                        for link in links
                    ),
                    shots=sum(shot.spell.team == team for shot in shots),
                ),
            )
        summary = EventSummary(
            ball_job_id=inputs.ball.job.id,
            ball_attempt=inputs.ball.job.attempt,
            trajectory_job_id=source.job.id,
            trajectory_attempt=source.job.attempt,
            analysed_frames=len(frames),
            no_ball_frames=states["no_ball"],
            out_of_play_frames=states["out_of_play"],
            unsynced_frames=states["unsynced"],
            loose_frames=states["loose"],
            contested_frames=states["contested"],
            unattributed_frames=states["unattributed"],
            controlled_frames=states["controlled"],
            spells=len(spells),
            passes=sum(link.kind == "pass" for link in links),
            turnovers=sum(link.kind == "turnover" for link in links),
            shots=len(shots),
            analysed_seconds=held.analysed_seconds,
            attributed_seconds=attributed,
            possession_coverage=attributed / held.analysed_seconds
            if held.analysed_seconds > 0
            else 0,
            control_radius_metres=rules.control_radius_metres,
            contest_margin_metres=rules.contest_margin_metres,
            min_control_frames=rules.min_control_frames,
            max_spell_gap_seconds=rules.max_spell_gap_seconds,
            max_link_seconds=rules.max_link_seconds,
            min_pass_distance_metres=rules.min_pass_distance_metres,
            shot_min_speed_mps=rules.shot_min_speed_mps,
            shot_max_distance_metres=rules.shot_max_distance_metres,
            shot_window_seconds=rules.shot_window_seconds,
            goal_margin_metres=rules.goal_margin_metres,
            sync_tolerance_seconds=rules.sync_tolerance_seconds,
            pitch_length_metres=length,
            pitch_width_metres=width,
        )
        _running(session, job_id, attempt, current_stage="saving_events")
        session.execute(
            update(Match)
            .where(Match.id == match_id)
            .values(id=Match.id, updated_at=Match.updated_at)
        )
        _inputs(session, job_id, attempt, settings)
        relative = artifacts.publish()
        _inputs(session, job_id, attempt, settings)
        warnings = [
            text
            for text in (
                "No possession spells were found: the ball was rarely seen near a "
                "player with a team."
                if not spells
                else None,
                f"Possession is attributed for {summary.possession_coverage:.0%} of "
                "the analysed time. Events are partial where the ball was not seen."
                if summary.possession_coverage < settings.ball_low_coverage_warning
                else None,
            )
            if text
        ]
        _running(
            session,
            job_id,
            attempt,
            status=JobStatus.COMPLETED_WITH_WARNINGS
            if warnings
            else JobStatus.COMPLETED,
            current_stage="completed",
            progress_percent=100,
            finished_at=utc_now(),
            event_summary={
                **summary.model_dump(mode="json"),
                "artifact_versions": artifacts.versions(),
            },
            artifact_relative_path=relative,
            warning_message=" ".join(warnings) or None,
        )
        artifacts.keep()
    logger.info(
        "Match-event job %s completed: %s spells, %s events",
        job_id,
        len(spells),
        len(events),
    )
