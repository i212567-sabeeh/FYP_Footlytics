"""Annotated video export jobs.

The MP4 stays in protected storage; the job row keeps the inputs it was made
from and a small summary.

Revision ID: 0019_video_export
Revises: 0018_track_player_links
"""

from collections.abc import Iterator
from contextlib import contextmanager

import sqlalchemy as sa

from alembic import op

revision = "0019_video_export"
down_revision = "0018_track_player_links"
branch_labels = None
depends_on = None

PREVIOUS_TYPES = (
    "'video_preparation', 'player_detection', 'player_tracking', "
    "'team_classification', 'coordinate_mapping', 'trajectory_cleaning', "
    "'player_analytics', 'team_tactical_analytics', 'match_report', "
    "'ball_tracking', 'match_events'"
)
NEW_TYPE = "'video_export'"
COLUMNS = ("export_snapshot", "export_summary")

# Every foreign key that points at processing_jobs; see 0017 for why SQLite
# batch mode needs them detached while the jobs table is replaced.
REFERENCES = (
    (
        "track_team_assignments",
        "fk_track_team_assignments_tracking_match",
        ["match_id", "tracking_job_id"],
        ["match_id", "id"],
    ),
    (
        "team_color_sets",
        "fk_team_color_sets_tracking_match",
        ["match_id", "tracking_job_id"],
        ["match_id", "id"],
    ),
    (
        "processing_job_events",
        "fk_processing_job_events_job_id_processing_jobs",
        ["job_id"],
        ["id"],
    ),
)


@contextmanager
def _detach_job_references() -> Iterator[None]:
    sqlite = op.get_bind().dialect.name == "sqlite"
    if sqlite:
        for table, name, _local, _remote in REFERENCES:
            with op.batch_alter_table(table) as batch:
                batch.drop_constraint(name, type_="foreignkey")
    yield
    if sqlite:
        for table, name, local, remote in REFERENCES:
            with op.batch_alter_table(table) as batch:
                batch.create_foreign_key(
                    name, "processing_jobs", local, remote, ondelete="RESTRICT"
                )


def upgrade() -> None:
    with (
        _detach_job_references(),
        op.batch_alter_table("processing_jobs") as batch,
    ):
        batch.drop_constraint(op.f("ck_processing_jobs_job_type"), type_="check")
        batch.create_check_constraint(
            op.f("ck_processing_jobs_job_type"),
            f"job_type IN ({PREVIOUS_TYPES}, {NEW_TYPE})",
        )
        for column in COLUMNS:
            batch.add_column(sa.Column(column, sa.JSON(), nullable=True))


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text(f"SELECT count(*) FROM processing_jobs WHERE job_type = {NEW_TYPE}")
    ):
        raise RuntimeError("Cannot downgrade while annotated video export jobs exist.")
    with (
        _detach_job_references(),
        op.batch_alter_table("processing_jobs") as batch,
    ):
        for column in reversed(COLUMNS):
            batch.drop_column(column)
        batch.drop_constraint(op.f("ck_processing_jobs_job_type"), type_="check")
        batch.create_check_constraint(
            op.f("ck_processing_jobs_job_type"),
            f"job_type IN ({PREVIOUS_TYPES})",
        )
