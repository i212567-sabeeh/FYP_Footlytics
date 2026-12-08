from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.api.pagination import PaginationQuery
from app.auth.club_access import STAFF_ROLES, MatchEditor
from app.auth.dependencies import require_roles
from app.database.base import utc_now
from app.database.dependencies import DatabaseSession
from app.models.media import ProcessingJob
from app.models.user import User
from app.schemas.football import Identifier, Page
from app.schemas.media import JobCancel, ProcessingJobEventRead, ProcessingJobRead
from app.services import job_service
from app.services.job_health import describe_jobs
from app.services.system_status import WorkerStatusDependency
from app.workers.queue import QueueDependency

router = APIRouter(tags=["processing jobs"])
JobReader = Annotated[User, Depends(require_roles(*STAFF_ROLES))]


def _describe(
    job: ProcessingJob, request: Request, workers: WorkerStatusDependency
) -> ProcessingJobRead:
    read = ProcessingJobRead.model_validate(job)
    return describe_jobs([read], utc_now(), request.app.state.settings, workers)[0]


@router.post(
    "/matches/{match_id}/jobs/video-preparation",
    response_model=ProcessingJobRead,
    status_code=202,
)
def create_preparation(
    match_id: Identifier,
    request: Request,
    session: DatabaseSession,
    user: MatchEditor,
    queue: QueueDependency,
    workers: WorkerStatusDependency,
):
    job = job_service.create_preparation(session, user, match_id, queue)
    return _describe(job, request, workers)


@router.post(
    "/matches/{match_id}/jobs/player-detection",
    response_model=ProcessingJobRead,
    status_code=202,
)
def create_detection(
    match_id: Identifier,
    request: Request,
    session: DatabaseSession,
    user: MatchEditor,
    queue: QueueDependency,
    workers: WorkerStatusDependency,
):
    job = job_service.create_detection(session, user, match_id, queue)
    return _describe(job, request, workers)


@router.post(
    "/matches/{match_id}/jobs/player-tracking",
    response_model=ProcessingJobRead,
    status_code=202,
)
def create_tracking(
    match_id: Identifier,
    request: Request,
    session: DatabaseSession,
    user: MatchEditor,
    queue: QueueDependency,
    workers: WorkerStatusDependency,
):
    job = job_service.create_tracking(
        session, user, match_id, queue, request.app.state.settings
    )
    return _describe(job, request, workers)


@router.post(
    "/matches/{match_id}/jobs/team-classification",
    response_model=ProcessingJobRead,
    status_code=202,
)
def create_classification(
    match_id: Identifier,
    request: Request,
    session: DatabaseSession,
    user: MatchEditor,
    queue: QueueDependency,
    workers: WorkerStatusDependency,
):
    job = job_service.create_classification(
        session, user, match_id, queue, request.app.state.settings
    )
    return _describe(job, request, workers)


@router.post(
    "/matches/{match_id}/jobs/coordinate-mapping",
    response_model=ProcessingJobRead,
    status_code=202,
)
def create_coordinate_mapping(
    match_id: Identifier,
    request: Request,
    session: DatabaseSession,
    user: MatchEditor,
    queue: QueueDependency,
    workers: WorkerStatusDependency,
):
    job = job_service.create_coordinate_mapping(
        session, user, match_id, queue, request.app.state.settings
    )
    return _describe(job, request, workers)


@router.post(
    "/matches/{match_id}/jobs/trajectory-cleaning",
    response_model=ProcessingJobRead,
    status_code=202,
)
def create_trajectory_cleaning(
    match_id: Identifier,
    request: Request,
    session: DatabaseSession,
    user: MatchEditor,
    queue: QueueDependency,
    workers: WorkerStatusDependency,
):
    job = job_service.create_trajectory_cleaning(
        session, user, match_id, queue, request.app.state.settings
    )
    return _describe(job, request, workers)


@router.post(
    "/matches/{match_id}/jobs/player-analytics",
    response_model=ProcessingJobRead,
    status_code=202,
)
def create_player_analytics(
    match_id: Identifier,
    request: Request,
    session: DatabaseSession,
    user: MatchEditor,
    queue: QueueDependency,
    workers: WorkerStatusDependency,
):
    job = job_service.create_player_analytics(
        session, user, match_id, queue, request.app.state.settings
    )
    return _describe(job, request, workers)


@router.post(
    "/matches/{match_id}/jobs/team-tactical-analytics",
    response_model=ProcessingJobRead,
    status_code=202,
)
def create_team_tactical_analytics(
    match_id: Identifier,
    request: Request,
    session: DatabaseSession,
    user: MatchEditor,
    queue: QueueDependency,
    workers: WorkerStatusDependency,
):
    job = job_service.create_team_tactical_analytics(
        session, user, match_id, queue, request.app.state.settings
    )
    return _describe(job, request, workers)


@router.post(
    "/matches/{match_id}/jobs/match-report",
    response_model=ProcessingJobRead,
    status_code=202,
)
def create_match_report(
    match_id: Identifier,
    request: Request,
    session: DatabaseSession,
    user: MatchEditor,
    queue: QueueDependency,
    workers: WorkerStatusDependency,
):
    job = job_service.create_match_report(
        session, user, match_id, queue, request.app.state.settings
    )
    return _describe(job, request, workers)


@router.post(
    "/matches/{match_id}/jobs/ball-tracking",
    response_model=ProcessingJobRead,
    status_code=202,
)
def create_ball_tracking(
    match_id: Identifier,
    request: Request,
    session: DatabaseSession,
    user: MatchEditor,
    queue: QueueDependency,
    workers: WorkerStatusDependency,
):
    job = job_service.create_ball_tracking(session, user, match_id, queue)
    return _describe(job, request, workers)


@router.post(
    "/matches/{match_id}/jobs/match-events",
    response_model=ProcessingJobRead,
    status_code=202,
)
def create_match_events(
    match_id: Identifier,
    request: Request,
    session: DatabaseSession,
    user: MatchEditor,
    queue: QueueDependency,
    workers: WorkerStatusDependency,
):
    job = job_service.create_match_events(
        session, user, match_id, queue, request.app.state.settings
    )
    return _describe(job, request, workers)


@router.post(
    "/matches/{match_id}/jobs/video-export",
    response_model=ProcessingJobRead,
    status_code=202,
)
def create_video_export(
    match_id: Identifier,
    request: Request,
    session: DatabaseSession,
    user: MatchEditor,
    queue: QueueDependency,
    workers: WorkerStatusDependency,
    ball_trail: bool = False,
):
    job = job_service.create_video_export(
        session, user, match_id, queue, request.app.state.settings, ball_trail
    )
    return _describe(job, request, workers)


@router.get(
    "/matches/{match_id}/jobs/video-preparation",
    response_model=ProcessingJobRead | None,
)
def current_preparation(
    match_id: Identifier,
    request: Request,
    session: DatabaseSession,
    user: JobReader,
    workers: WorkerStatusDependency,
):
    job = job_service.current_preparation(session, user, match_id)
    return _describe(job, request, workers) if job is not None else None


@router.get("/matches/{match_id}/jobs", response_model=Page[ProcessingJobRead])
def list_jobs(
    match_id: Identifier,
    request: Request,
    session: DatabaseSession,
    user: JobReader,
    page: PaginationQuery,
    workers: WorkerStatusDependency,
):
    result = job_service.list_jobs(session, user, match_id, page.offset, page.limit)
    describe_jobs(result.items, utc_now(), request.app.state.settings, workers)
    return result


@router.get("/jobs/{job_id}", response_model=ProcessingJobRead)
def get_job(
    job_id: Identifier,
    request: Request,
    session: DatabaseSession,
    user: JobReader,
    workers: WorkerStatusDependency,
):
    return _describe(job_service.get_job(session, user, job_id), request, workers)


@router.get("/jobs/{job_id}/events", response_model=list[ProcessingJobEventRead])
def job_events(job_id: Identifier, session: DatabaseSession, user: JobReader):
    return job_service.job_events(session, user, job_id)


@router.post("/jobs/{job_id}/retry", response_model=ProcessingJobRead, status_code=202)
def retry_job(
    job_id: Identifier,
    request: Request,
    session: DatabaseSession,
    user: MatchEditor,
    queue: QueueDependency,
    workers: WorkerStatusDependency,
):
    job = job_service.retry_job(
        session, user, job_id, queue, request.app.state.settings
    )
    return _describe(job, request, workers)


@router.post("/jobs/{job_id}/cancel", response_model=ProcessingJobRead)
def cancel_job(
    job_id: Identifier,
    request: Request,
    session: DatabaseSession,
    user: MatchEditor,
    queue: QueueDependency,
    workers: WorkerStatusDependency,
    data: JobCancel | None = None,
):
    job = job_service.cancel_job(
        session, user, job_id, data or JobCancel(), queue, request.app.state.settings
    )
    return _describe(job, request, workers)
