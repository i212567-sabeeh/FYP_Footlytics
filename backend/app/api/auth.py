import time

from fastapi import APIRouter, Request

from app.auth.attempt_limits import client_address, too_many_attempts
from app.auth.dependencies import CurrentUser, unauthorized
from app.auth.tokens import create_access_token
from app.database.dependencies import DatabaseSession
from app.schemas.auth import LoginRequest, TokenResponse
from app.schemas.signup import SignupCreate, SignupReceipt
from app.schemas.user import UserRead
from app.services.signup_service import submit_signup
from app.services.user_service import authenticate_user

router = APIRouter(prefix="/auth", tags=["authentication"])
# Every sign-up receipt takes at least this long. New and duplicate emails get
# the same receipt and both hash the password; only a new one also commits.
SIGNUP_RESPONSE_SECONDS = 0.5


@router.post("/signup", response_model=SignupReceipt, status_code=202)
def signup(
    data: SignupCreate, request: Request, session: DatabaseSession
) -> SignupReceipt:
    started = time.monotonic()
    settings, limiter = request.app.state.settings, request.app.state.signup_limiter
    key, window = client_address(request), settings.signup_rate_window_seconds
    wait = limiter.acquire(key, settings.signup_rate_limit, window)
    if wait is not None:
        raise too_many_attempts(
            "Too many sign-up requests from this address. Try again later.", wait
        )
    submit_signup(session, data)
    time.sleep(max(0.0, SIGNUP_RESPONSE_SECONDS - (time.monotonic() - started)))
    return SignupReceipt()


@router.post("/login", response_model=TokenResponse)
def login(
    data: LoginRequest, request: Request, session: DatabaseSession
) -> TokenResponse:
    settings, state = request.app.state.settings, request.app.state
    limiter, per_address = state.login_limiter, state.login_address_limiter
    address = client_address(request)
    key = f"{address} {data.email}"
    window = settings.login_failure_window_seconds
    # Counted before the slow password check, so parallel guesses cannot all pass
    # the limits together: per address over all emails, so one address cannot
    # spread its guesses across many accounts, and per address and email.
    wait = per_address.acquire(address, settings.login_address_limit, window)
    if wait is None:
        wait = limiter.acquire(key, settings.login_failure_limit, window)
        if wait is not None:
            per_address.release(address)  # A refused attempt does not count.
    if wait is not None:
        raise too_many_attempts(
            "Too many failed sign-in attempts. Try again later.", wait
        )
    user = authenticate_user(session, data.email, data.password.get_secret_value())
    if user is None:
        raise unauthorized()
    # A successful sign-in clears its email's count and does not count against
    # the address.
    limiter.clear(key)
    per_address.release(address)
    return TokenResponse(
        access_token=create_access_token(user.id, request.app.state.settings)
    )


@router.get("/me", response_model=UserRead)
def current_user(user: CurrentUser) -> UserRead:
    return UserRead.from_user(user)
