"""Optional ball-tracking and match-event jobs (Phases 16 and 17).

Ball positions and inferred events stay in protected artifacts; the job row
keeps only provenance snapshots and small summaries.

Revision ID: 0017_ball_and_events
Revises: 0016_processing_job_events
"""

from collections.abc import Iterator
from contextlib import contextmanager

import sqlalchemy as sa

from alembic import op

revision = "0017_ball_and_events"
down_revision = "0016_processing_job_events"
branch_labels = None
depends_on = None

PREVIOUS_TYPES = (
    "'video_preparation', 'player_detection', 'player_tracking', "
    "'team_classification', 'coordinate_mapping', 'trajectory_cleaning', "
    "'player_analytics', 'team_tactical_analytics', 'match_report'"
)
NEW_TYPES = "'ball_tracking', 'match_events'"
COLUMNS = ("ball_summary", "ball_snapshot", "event_summary")

# Every foreign key that points at processing_jobs. On SQLite, batch mode
# replaces the jobs table (to change its CHECK constraint), and with foreign
# keys enforced it cannot drop a table that populated rows still reference, so
# these are detached first and restored afterwards with every row kept.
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
            f"job_type IN ({PREVIOUS_TYPES}, {NEW_TYPES})",
        )
        for column in COLUMNS:
            batch.add_column(sa.Column(column, sa.JSON(), nullable=True))


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text(f"SELECT count(*) FROM processing_jobs WHERE job_type IN ({NEW_TYPES})")
    ):
        raise RuntimeError(
            "Cannot downgrade while ball-tracking or match-event jobs exist."
        )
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
