from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from app.api.pagination import PaginationQuery
from app.auth.club_access import STAFF_ROLES
from app.auth.dependencies import require_roles
from app.database.dependencies import DatabaseSession
from app.models.user import User
from app.schemas.events import EventsRead, EventType, MatchEvent, PossessionSpell
from app.schemas.football import Identifier, Page
from app.services import events_service as service

router = APIRouter(tags=["match events (experimental)"])
EventReader = Annotated[User, Depends(require_roles(*STAFF_ROLES))]


@router.get("/matches/{match_id}/events", response_model=EventsRead)
def get_events(
    match_id: Identifier,
    request: Request,
    session: DatabaseSession,
    user: EventReader,
):
    return service.get_events(session, user, match_id, request.app.state.settings)


@router.get("/matches/{match_id}/events/items", response_model=Page[MatchEvent])
def get_event_items(
    match_id: Identifier,
    request: Request,
    session: DatabaseSession,
    user: EventReader,
    page: PaginationQuery,
    event_type: Annotated[EventType | None, Query()] = None,
):
    return service.get_event_items(
        session,
        user,
        match_id,
        request.app.state.settings,
        event_type,
        page.offset,
        page.limit,
    )


@router.get("/matches/{match_id}/events/spells", response_model=Page[PossessionSpell])
def get_spells(
    match_id: Identifier,
    request: Request,
    session: DatabaseSession,
    user: EventReader,
    page: PaginationQuery,
):
    return service.get_spells(
        session,
        user,
        match_id,
        request.app.state.settings,
        page.offset,
        page.limit,
    )
