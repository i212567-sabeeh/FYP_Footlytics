"""SQLite locking shared by the API and worker processes (one database file)."""

import sqlite3

import pytest
import test_football
import test_videos
from sqlalchemy import make_url
from sqlalchemy.exc import OperationalError

from app.api import videos as videos_api
from app.database.session import create_database_engine
from app.services import club_service

domain = test_football.domain
clip = test_videos.clip


def write_probe_response(response_class, database_url, outcome):
    """A response class that tries a worker-style commit as streaming starts.

    A commit needs SQLite's exclusive lock, which waits for every reader. If the
    request still held its read transaction, this short-timeout commit fails.
    """
    path = make_url(database_url).database

    class Probe(response_class):
        async def __call__(self, scope, receive, send):
            other = sqlite3.connect(path, timeout=0.2, isolation_level=None)
            try:
                other.execute("BEGIN IMMEDIATE")
                other.execute("CREATE TABLE IF NOT EXISTS lock_probe (value INTEGER)")
                other.execute("INSERT INTO lock_probe VALUES (1)")
                other.execute("COMMIT")
                outcome.append("committed")
            except sqlite3.OperationalError as error:
                outcome.append(str(error))
            finally:
                other.close()
            await super().__call__(scope, receive, send)

    return Probe


def test_sqlite_connections_wait_for_competing_writers(tmp_path):
    engine = create_database_engine(f"sqlite:///{(tmp_path / 'busy.db').as_posix()}")
    try:
        with engine.connect() as connection:
            # A worker commit can briefly hold the write lock; API requests wait
            # for it instead of failing after SQLite's default five seconds.
            busy = connection.exec_driver_sql("PRAGMA busy_timeout").scalar()
            assert busy == 30_000
            assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
    finally:
        engine.dispose()


def locked_error(*args, **kwargs):
    raise OperationalError(
        "SELECT 1", {}, sqlite3.OperationalError("database is locked")
    )


def test_locked_database_is_a_retryable_503(client, coach_headers, monkeypatch):
    monkeypatch.setattr(club_service, "list_clubs", locked_error)
    response = client.get("/api/clubs", headers=coach_headers)
    assert response.status_code == 503
    assert response.headers["retry-after"] == "1"
    assert response.json() == {"detail": "The database is busy. Try again in a moment."}


def test_other_database_errors_stay_generic(client, coach_headers, monkeypatch):
    def broken(*args, **kwargs):
        raise OperationalError(
            "SELECT * FROM private_table",
            {},
            sqlite3.OperationalError("no such table: private_table"),
        )

    monkeypatch.setattr(club_service, "list_clubs", broken)
    response = client.get("/api/clubs", headers=coach_headers)
    assert response.status_code == 500
    assert response.json() == {"detail": "Internal server error"}
    assert "private_table" not in response.text


@pytest.fixture
def uploaded(client, domain, coach_headers, clip):
    response = test_videos.upload(client, domain, coach_headers, clip)
    assert response.status_code == 201, response.text
    return response.json()


def test_video_download_releases_its_read_transaction_before_streaming(
    client, uploaded, coach_headers, settings, monkeypatch
):
    outcome = []
    probe = write_probe_response(
        videos_api.FileResponse, settings.database_url, outcome
    )
    monkeypatch.setattr(videos_api, "FileResponse", probe)
    response = client.get(
        f"/api/matches/{uploaded['match_id']}/video/file", headers=coach_headers
    )
    assert response.status_code == 200
    assert outcome == ["committed"]
