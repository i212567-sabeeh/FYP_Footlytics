"""The order of a match's processing jobs, shared by the job list and the match
list's latest job so both show the same job first."""

from collections.abc import Sequence

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.core.jobs import ACTIVE_JOB_STATUSES
from app.models.media import ProcessingJob
from app.schemas.football import MatchLatestJob


def job_order():
    # A retried historical job must stay on the first page while active so
    # monitoring does not miss it behind newer terminal jobs.
    return (
        case((ProcessingJob.status.in_(ACTIVE_JOB_STATUSES), 0), else_=1),
        ProcessingJob.created_at.desc(),
        ProcessingJob.id.desc(),
    )


def latest_jobs(
    session: Session, match_ids: Sequence[int]
) -> dict[int, MatchLatestJob]:
    """Each listed match's first job in job_order(), from one query."""
    rank = func.row_number().over(
        partition_by=ProcessingJob.match_id, order_by=job_order()
    )
    ranked = (
        select(
            ProcessingJob.id,
            ProcessingJob.match_id,
            ProcessingJob.job_type,
            ProcessingJob.status,
            ProcessingJob.progress_percent,
            rank.label("rank"),
        )
        .where(ProcessingJob.match_id.in_(match_ids))
        .subquery()
    )
    rows = session.execute(select(ranked).where(ranked.c.rank == 1))
    return {row.match_id: MatchLatestJob.model_validate(row) for row in rows}
