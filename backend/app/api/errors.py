import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError

from app.services.domain_common import DomainError
from app.services.user_service import (
    DuplicateEmailError,
    SelfLockoutError,
    UserNotFoundError,
)

logger = logging.getLogger(__name__)


def is_database_locked(error: OperationalError) -> bool:
    message = str(error.orig).lower()
    return "database is locked" in message or "database is busy" in message


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(DomainError)
    async def domain_error(request: Request, exc: DomainError) -> JSONResponse:
        headers = (
            {"Retry-After": str(exc.retry_after)}
            if exc.retry_after is not None
            else None
        )
        return JSONResponse(
            status_code=exc.status_code, content={"detail": exc.detail}, headers=headers
        )

    @app.exception_handler(OperationalError)
    async def database_error(request: Request, exc: OperationalError) -> JSONResponse:
        # SQLite can refuse a lock while a worker commits; the request is safe
        # to repeat. Other database failures stay generic and are only logged.
        if is_database_locked(exc):
            logger.warning("Database busy for %s %s", request.method, request.url.path)
            return JSONResponse(
                status_code=503,
                headers={"Retry-After": "1"},
                content={"detail": "The database is busy. Try again in a moment."},
            )
        logger.error(
            "Database error for %s %s", request.method, request.url.path, exc_info=exc
        )
        return JSONResponse(
            status_code=500, content={"detail": "Internal server error"}
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        # Pydantic errors otherwise echo submitted passwords in their input field.
        details = [
            {"loc": error["loc"], "msg": error["msg"], "type": error["type"]}
            for error in exc.errors()
        ]
        return JSONResponse(status_code=422, content={"detail": details})

    @app.exception_handler(DuplicateEmailError)
    async def duplicate_email(
        request: Request, exc: DuplicateEmailError
    ) -> JSONResponse:
        return JSONResponse(status_code=409, content={"detail": "Email already in use"})

    @app.exception_handler(UserNotFoundError)
    async def not_found(request: Request, exc: UserNotFoundError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": "User not found"})

    @app.exception_handler(SelfLockoutError)
    async def self_lockout(request: Request, exc: SelfLockoutError) -> JSONResponse:
        return JSONResponse(
            status_code=409,
            content={
                "detail": "You cannot deactivate yourself or remove your own admin role"
            },
        )
