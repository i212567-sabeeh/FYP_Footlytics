"""Public request limits: body size, sign-in and sign-up rates, frame decoders."""

import time
from concurrent.futures import ThreadPoolExecutor

import pytest
import test_football
import test_jobs
import test_videos
from conftest import TEST_PASSWORD
from fastapi.testclient import TestClient
from test_signup import PAYLOAD
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app.api import auth as auth_api
from app.auth import attempt_limits
from app.auth.attempt_limits import AttemptLimiter
from app.services import frame_service
from app.services.domain_common import DomainError

domain = test_football.domain
clip = test_videos.clip
source_video = test_jobs.source_video


def login(client, email, password):
    return client.post("/api/auth/login", json={"email": email, "password": password})


def test_an_oversized_body_is_refused_before_it_is_read(client, settings):
    settings.max_request_body_bytes = 2048
    declared = client.post(
        "/api/auth/login",
        content=b"x" * 2049,
        headers={"Content-Type": "application/json"},
    )
    streamed = client.post(  # Chunked: no Content-Length to check up front.
        "/api/auth/login",
        content=iter([b"x" * 1500, b"y" * 1500]),
        headers={"Content-Type": "application/json"},
    )
    for response in (declared, streamed):
        assert response.status_code == 413
        assert response.json() == {"detail": "The request body is too large."}
    within = login(client, "nobody@example.com", "wrong-password")
    assert within.status_code == 401


def test_video_uploads_keep_their_own_size_limit(
    client, settings, domain, coach_headers, clip
):
    settings.max_request_body_bytes = 1024
    assert len(clip) > 1024
    response = test_videos.upload(client, domain, coach_headers, clip)
    assert response.status_code == 201, response.text


def test_parallel_failed_sign_ins_cannot_overrun_the_limit(
    client, settings, admin, monkeypatch
):
    settings.login_failure_limit = 3

    def slow_failure(*_args):
        time.sleep(0.5)  # Every request is inside the password check together.
        return None

    monkeypatch.setattr(auth_api, "authenticate_user", slow_failure)
    with ThreadPoolExecutor(max_workers=8) as pool:
        statuses = sorted(
            pool.map(
                lambda _: login(client, admin.email, "wrong").status_code, range(8)
            )
        )
    assert statuses == [401] * 3 + [429] * 5


def test_failed_sign_ins_are_limited_per_client_and_email(client, settings, admin):
    settings.login_failure_limit = 3
    for _ in range(2):
        assert login(client, admin.email, "wrong-password").status_code == 401
    assert login(client, admin.email, TEST_PASSWORD).status_code == 200  # Resets.
    for _ in range(3):
        assert login(client, admin.email, "wrong-password").status_code == 401
    blocked = login(client, admin.email, TEST_PASSWORD)
    assert blocked.status_code == 429
    assert (
        1
        <= int(blocked.headers["retry-after"])
        <= settings.login_failure_window_seconds
    )
    assert blocked.json() == {
        "detail": "Too many failed sign-in attempts. Try again later."
    }
    assert login(client, "other@example.com", "wrong-password").status_code == 401


def test_sign_in_limit_expires_after_its_window(client, settings, admin):
    settings.login_failure_limit = 1
    now = [1000.0]
    client.app.state.login_limiter.clock = lambda: now[0]
    assert login(client, admin.email, "wrong-password").status_code == 401
    assert login(client, admin.email, TEST_PASSWORD).status_code == 429
    now[0] += settings.login_failure_window_seconds
    assert login(client, admin.email, TEST_PASSWORD).status_code == 200


def test_sign_ups_are_limited_per_client(client, settings):
    settings.signup_rate_limit = 2
    for number in range(2):
        payload = {**PAYLOAD, "email": f"applicant{number}@example.com"}
        assert client.post("/api/auth/signup", json=payload).status_code == 202
    response = client.post(
        "/api/auth/signup", json={**PAYLOAD, "email": "late@example.com"}
    )
    assert response.status_code == 429
    assert int(response.headers["retry-after"]) >= 1


def test_a_full_table_makes_room_by_dropping_the_least_recently_used_key(
    monkeypatch,
):
    monkeypatch.setattr(attempt_limits, "MAX_KEYS", 3)
    limiter = AttemptLimiter(clock=lambda: 0.0)
    for key in ("a", "b", "c"):
        assert limiter.acquire(key, 1, 60) is None
    assert limiter.acquire("a", 1, 60) == 60  # Refused, but "a" was just used.
    assert limiter.acquire("d", 1, 60) is None  # A full table never refuses...
    assert limiter.acquire("b", 1, 60) is None  # ...it dropped "b", the oldest.
    assert limiter.acquire("a", 1, 60) == 60  # "a" kept its count.


def test_refused_sign_ins_do_not_use_up_the_address_limit(client, settings, admin):
    settings.login_failure_limit = 1
    settings.login_address_limit = 3
    assert login(client, admin.email, "wrong").status_code == 401
    for _ in range(3):
        assert login(client, admin.email, "wrong").status_code == 429
    assert login(client, "other1@example.com", "wrong").status_code == 401
    assert login(client, "other2@example.com", "wrong").status_code == 401
    assert login(client, "other3@example.com", "wrong").status_code == 429


def test_one_address_cannot_spread_guesses_over_many_accounts(client, settings):
    settings.login_address_limit = 3
    for number in range(3):
        assert login(client, f"user{number}@example.com", "wrong").status_code == 401
    blocked = login(client, "user9@example.com", "wrong")
    assert blocked.status_code == 429
    assert blocked.json() == {
        "detail": "Too many failed sign-in attempts. Try again later."
    }
    assert (
        1
        <= int(blocked.headers["retry-after"])
        <= settings.login_failure_window_seconds
    )


def test_successful_sign_ins_are_not_held_against_the_address(client, settings, admin):
    settings.login_address_limit = 2
    assert login(client, "someone@example.com", "wrong").status_code == 401
    for _ in range(3):
        assert login(client, admin.email, TEST_PASSWORD).status_code == 200
    assert login(client, "another@example.com", "wrong").status_code == 401
    assert login(client, "third@example.com", "wrong").status_code == 429


def test_sign_in_limits_follow_the_browser_behind_the_local_proxy(
    client, settings, admin
):
    # Uvicorn as documented (--forwarded-allow-ips 127.0.0.1) trusts X-Forwarded-For
    # only from loopback, where the Vite proxy connects from; any other client is
    # counted by its own address.
    settings.login_failure_limit = 2
    app = ProxyHeadersMiddleware(client.app, trusted_hosts="127.0.0.1")
    proxy = TestClient(app, client=("127.0.0.1", 50000))
    stranger = TestClient(app, client=("198.51.100.7", 50000))

    def attempt(via, browser):
        response = via.post(
            "/api/auth/login",
            json={"email": admin.email, "password": "wrong"},
            headers={"X-Forwarded-For": browser},
        )
        return response.status_code

    assert [attempt(proxy, "192.0.2.10") for _ in range(3)] == [401, 401, 429]
    assert attempt(proxy, "192.0.2.20") == 401  # Another browser, its own count.
    # A direct client cannot escape its count by forging the header.
    forged = [attempt(stranger, f"192.0.2.{number}") for number in (30, 31, 32)]
    assert forged == [401, 401, 429]


def test_a_flood_of_new_clients_never_locks_out_another(
    client, settings, admin, monkeypatch
):
    monkeypatch.setattr(attempt_limits, "MAX_KEYS", 4)
    app = ProxyHeadersMiddleware(client.app, trusted_hosts="127.0.0.1")
    proxy = TestClient(app, client=("127.0.0.1", 50000))
    flood = [
        proxy.post(
            "/api/auth/login",
            json={"email": f"user{number}@example.com", "password": "wrong"},
            headers={"X-Forwarded-For": f"192.0.2.{number}"},
        ).status_code
        for number in range(10)
    ]
    assert flood == [401] * 10  # More clients than slots, and none is refused.
    assert login(client, admin.email, TEST_PASSWORD).status_code == 200


def test_frame_decoders_beyond_the_limit_are_refused(
    source_video, settings, monkeypatch
):
    monkeypatch.setattr(frame_service, "DECODE_WAIT_SECONDS", 0.01)
    held = [
        frame_service.DECODE_SLOTS.acquire(blocking=False)
        for _ in range(frame_service.MAX_CONCURRENT_DECODES)
    ]
    try:
        assert all(held)
        with pytest.raises(DomainError) as refused:
            frame_service.extract_frame(source_video[0], 0, settings)
        assert refused.value.status_code == 503
        assert "busy" in refused.value.detail
        assert refused.value.retry_after == 1
    finally:
        for _ in held:
            frame_service.DECODE_SLOTS.release()
    frame = frame_service.extract_frame(source_video[0], 0, settings)
    assert frame.frame_number == 0


def test_busy_refusals_tell_the_client_when_to_retry(client):
    def busy():
        raise DomainError(503, "Frame extraction is busy.", retry_after=1)

    def missing():
        raise DomainError(404, "Not found.")

    client.app.add_api_route("/api/test-busy", busy)
    client.app.add_api_route("/api/test-missing", missing)
    refused = client.get("/api/test-busy")
    assert refused.status_code == 503 and refused.headers["Retry-After"] == "1"
    assert refused.json() == {"detail": "Frame extraction is busy."}
    assert "Retry-After" not in client.get("/api/test-missing").headers


def test_a_frontend_on_another_origin_can_read_when_to_retry(client):
    def busy():
        raise DomainError(503, "Frame extraction is busy.", retry_after=1)

    client.app.add_api_route("/api/test-busy", busy)
    refused = client.get("/api/test-busy", headers={"Origin": "http://localhost:5173"})
    exposed = refused.headers["access-control-expose-headers"].split(",")
    assert "retry-after" in {name.strip().lower() for name in exposed}


def test_frame_decoders_release_their_slot_on_failure(
    source_video, settings, monkeypatch
):
    def broken(*args, **kwargs):
        raise OSError("decoder missing")

    monkeypatch.setattr(frame_service.subprocess, "run", broken)
    for _ in range(frame_service.MAX_CONCURRENT_DECODES + 1):
        with pytest.raises(DomainError):
            frame_service.extract_frame(source_video[0], 0, settings)
    acquired = [
        frame_service.DECODE_SLOTS.acquire(blocking=False)
        for _ in range(frame_service.MAX_CONCURRENT_DECODES)
    ]
    for _ in acquired:
        frame_service.DECODE_SLOTS.release()
    assert all(acquired)
