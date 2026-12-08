from fastapi import APIRouter, Request
from fastapi.responses import FileResponse

from app.api.jobs import JobReader
from app.database.dependencies import DatabaseSession
from app.schemas.football import Identifier
from app.schemas.video_export import VideoExportStatus
from app.services import video_export_service

router = APIRouter(prefix="/matches/{match_id}", tags=["reports and exports"])
HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


@router.get("/video-export", response_model=VideoExportStatus)
def export_status(
    match_id: Identifier, request: Request, session: DatabaseSession, user: JobReader
):
    return video_export_service.export_status(
        session, user, match_id, request.app.state.settings
    )


@router.get("/video-export/file")
def export_file(
    match_id: Identifier, request: Request, session: DatabaseSession, user: JobReader
):
    path = video_export_service.export_file(
        session, user, match_id, request.app.state.settings
    )
    # Release the read transaction before streaming a possibly large file.
    session.commit()
    return FileResponse(
        path,
        media_type="video/mp4",
        filename=f"footlytics-match-{match_id}-annotated.mp4",
        headers=HEADERS,
    )
