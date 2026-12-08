"""Attempt-specific MP4 publication; the database selects the current export."""

import os
from uuid import uuid4

from app.core.config import Settings
from app.services.storage_service import StorageService


def export_location(match_id: int, video_id: int, job_id: int) -> str:
    return f"exports/matches/{match_id}/videos/{video_id}/jobs/{job_id}"


class VideoExportArtifact:
    def __init__(
        self,
        settings: Settings,
        match_id: int,
        video_id: int,
        job_id: int,
        attempt: int,
    ):
        if min(match_id, video_id, job_id) < 1 or attempt < 0:
            raise ValueError("Invalid export identifiers")
        self.storage = StorageService(settings)
        stem = (
            f"{export_location(match_id, video_id, job_id)}/"
            f"attempt-{attempt}-{uuid4().hex}"
        )
        self.relative = f"{stem}.mp4"
        # Encoders choose the container from the extension, so keep ".mp4" last.
        self.temporary_relative = f"{stem}.partial.mp4"
        self.path = self.storage.resolve(self.relative)
        self.temporary = self.storage.resolve(self.temporary_relative)
        self.published = False
        self.kept = False

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.temporary.open("xb").close()
        return self

    def publish(self) -> str:
        if self.path.exists():
            raise FileExistsError("Export attempt already exists")
        with self.temporary.open("rb") as stream:
            os.fsync(stream.fileno())
        os.rename(self.temporary, self.path)
        self.published = True
        return self.relative

    def keep(self) -> None:
        self.kept = True

    def __exit__(self, *_args):
        if not self.kept:
            self.storage.delete(self.temporary_relative)
            if self.published:
                self.storage.delete(self.relative)
