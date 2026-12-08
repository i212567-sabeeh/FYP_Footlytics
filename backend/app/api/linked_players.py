from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.auth.club_access import STAFF_ROLES
from app.auth.dependencies import require_roles
from app.database.dependencies import DatabaseSession
from app.models.user import User
from app.schemas.football import Identifier
from app.schemas.linked_players import (
    LinkablePlayer,
    LinkedPlayersRead,
    PlayerHeatmapRead,
    PlayerPathRead,
)
from app.services import linked_player_service as service

router = APIRouter(tags=["linked players"])
LinkReader = Annotated[User, Depends(require_roles(*STAFF_ROLES))]


@router.get("/matches/{match_id}/linkable-players", response_model=list[LinkablePlayer])
def list_linkable(match_id: Identifier, session: DatabaseSession, user: LinkReader):
    return service.list_linkable(session, user, match_id)


@router.get("/matches/{match_id}/linked-players", response_model=LinkedPlayersRead)
def list_linked_players(
    match_id: Identifier, request: Request, session: DatabaseSession, user: LinkReader
):
    return service.list_linked_players(
        session, user, match_id, request.app.state.settings
    )


@router.get(
    "/matches/{match_id}/linked-players/{player_id}/heatmap",
    response_model=PlayerHeatmapRead,
)
def get_player_heatmap(
    match_id: Identifier,
    player_id: Identifier,
    request: Request,
    session: DatabaseSession,
    user: LinkReader,
):
    return service.get_player_heatmap(
        session, user, match_id, player_id, request.app.state.settings
    )


@router.get(
    "/matches/{match_id}/linked-players/{player_id}/path",
    response_model=PlayerPathRead,
)
def get_player_path(
    match_id: Identifier,
    player_id: Identifier,
    request: Request,
    session: DatabaseSession,
    user: LinkReader,
):
    return service.get_player_path(
        session, user, match_id, player_id, request.app.state.settings
    )
