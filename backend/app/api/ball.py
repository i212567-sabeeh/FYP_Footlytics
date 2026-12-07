from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.api.pagination import PaginationQuery
from app.auth.club_access import STAFF_ROLES
from app.auth.dependencies import require_roles
from app.database.dependencies import DatabaseSession
from app.models.user import User
from app.schemas.ball import BallPosition, BallRead
from app.schemas.football import Identifier, Page
from app.services import ball_service as service

router = APIRouter(tags=["ball tracking (experimental)"])
BallReader = Annotated[User, Depends(require_roles(*STAFF_ROLES))]


@router.get("/matches/{match_id}/ball", response_model=BallRead)
def get_ball(
    match_id: Identifier,
    request: Request,
    session: DatabaseSession,
    user: BallReader,
):
    return service.get_ball(session, user, match_id, request.app.state.settings)


@router.get("/matches/{match_id}/ball/positions", response_model=Page[BallPosition])
def get_positions(
    match_id: Identifier,
    request: Request,
    session: DatabaseSession,
    user: BallReader,
    page: PaginationQuery,
):
    return service.get_positions(
        session,
        user,
        match_id,
        request.app.state.settings,
        page.offset,
        page.limit,
    )
