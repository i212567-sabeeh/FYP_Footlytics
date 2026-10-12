"""Append-only audit trail for processing-job recovery (cancel, abandon, retry)."""

import sqlalchemy as sa

from alembic import op

revision = "0016_processing_job_events"
down_revision = "0015_team_color_prototypes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "processing_job_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column(
            "job_id",
            sa.Integer(),
            sa.ForeignKey("processing_jobs.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "match_id",
            sa.Integer(),
            sa.ForeignKey("matches.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("from_status", sa.String(32), nullable=False),
        sa.Column("to_status", sa.String(32), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("details", sa.JSON(), nullable=True),
        sa.Column(
            "actor_user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "action IN ('cancel', 'abandon', 'retry')",
            name=op.f("ck_processing_job_events_action"),
        ),
    )
    op.create_index(
        "ix_processing_job_events_job_id", "processing_job_events", ["job_id"]
    )
    op.create_index(
        "ix_processing_job_events_match_id", "processing_job_events", ["match_id"]
    )


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT count(*) FROM processing_job_events")):
        raise RuntimeError("Cannot downgrade while job recovery history exists.")
    op.drop_index(
        "ix_processing_job_events_match_id", table_name="processing_job_events"
    )
    op.drop_index("ix_processing_job_events_job_id", table_name="processing_job_events")
    op.drop_table("processing_job_events")
