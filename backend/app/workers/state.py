"""Conditional state changes shared by preparation and detection attempts."""

from rq.timeouts import JobTimeoutException
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.core.jobs import ACTIVE_JOB_STATUSES, JobStatus
from app.database.base import utc_now
from app.models.media import ProcessingJob

TIME_LIMIT_MESSAGE = (
    "The job reached its processing time limit and was stopped. Retry on a faster "
    "(GPU) worker, or ask an administrator to raise the job time limits described "
    "in the README."
)


def stopped_by_time_limit(error: BaseException | None) -> bool:
    """True when RQ's time limit interrupted the job, even inside a wrapping error."""
    seen: set[int] = set()
    while error is not None and id(error) not in seen:
        if isinstance(error, JobTimeoutException):
            return True
        seen.add(id(error))
        error = error.__cause__ or error.__context__
    return False


def transition(
    session: Session,
    job_id: int,
    attempt: int,
    *,
    expected: tuple[str, ...],
    job_type: str | None = None,
    commit: bool = True,
    **values,
) -> bool:
    """Apply a conditional job update; True only when this attempt still matched.

    With commit=False the caller owns the transaction, so it can publish other
    rows atomically with the job outcome, or roll everything back on False.
    """
    statement = update(ProcessingJob).where(
        ProcessingJob.id == job_id,
        ProcessingJob.attempt == attempt,
        ProcessingJob.status.in_(expected),
    )
    if job_type is not None:
        statement = statement.where(ProcessingJob.job_type == job_type)
    result = session.execute(
        statement.values(**values, updated_at=utc_now()).execution_options(
            synchronize_session=False
        )
    )
    if commit:
        session.commit()
    return result.rowcount == 1


def fail(
    session: Session,
    job_id: int,
    attempt: int,
    message: str,
    error: BaseException | None = None,
) -> None:
    """Record a failed attempt; a time-limit stop gets its own explicit message."""
    if stopped_by_time_limit(error):
        message = TIME_LIMIT_MESSAGE
    session.rollback()
    transition(
        session,
        job_id,
        attempt,
        expected=ACTIVE_JOB_STATUSES,
        status=JobStatus.FAILED,
        current_stage="failed",
        error_message=message,
        finished_at=utc_now(),
    )
