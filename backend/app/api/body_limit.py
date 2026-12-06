"""Bound request bodies before FastAPI reads them into memory."""

import re

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.config import Settings

TOO_LARGE = "The request body is too large."


class BodySizeLimit:
    """Refuse bodies over MAX_REQUEST_BODY_BYTES (413), except video uploads.

    Uploads stream to disk under MAX_UPLOAD_SIZE. Every other route takes small
    JSON, which FastAPI would otherwise read into memory whatever its size. A
    declared length is checked before the route runs; a chunked body is counted
    as it arrives.
    """

    def __init__(self, app: ASGIApp, settings: Settings, upload_path: str):
        self.app = app
        self.settings = settings
        self.upload_path = re.compile(upload_path)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or (
            scope["method"] in ("POST", "PUT")
            and self.upload_path.fullmatch(scope["path"])
        ):
            await self.app(scope, receive, send)
            return
        limit = self.settings.max_request_body_bytes
        declared = Headers(scope=scope).get("content-length", "")
        if declared.isdigit() and int(declared) > limit:
            response = JSONResponse({"detail": TOO_LARGE}, status_code=413)
            await response(scope, receive, send)
            return
        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    # FastAPI turns other errors while reading a body into a 400.
                    raise HTTPException(status_code=413, detail=TOO_LARGE)
            return message

        await self.app(scope, limited_receive, send)
