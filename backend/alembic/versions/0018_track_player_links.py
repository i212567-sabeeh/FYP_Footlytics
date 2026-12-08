"""Optional links from per-version track assignments to club players.

A link names the footballer behind one CV track of one exact tracking result;
it is staff-entered and never inferred.

Revision ID: 0018_track_player_links
Revises: 0017_ball_and_events
"""

import sqlalchemy as sa

from alembic import op

revision = "0018_track_player_links"
down_revision = "0017_ball_and_events"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("track_team_assignments") as batch:
        batch.add_column(sa.Column("player_id", sa.Integer(), nullable=True))
        batch.create_foreign_key(
            op.f("fk_track_team_assignments_player_id_players"),
            "players",
            ["player_id"],
            ["id"],
            ondelete="RESTRICT",
        )
        batch.create_index(
            op.f("ix_track_team_assignments_player_id"), ["player_id"], unique=False
        )


def downgrade() -> None:
    if op.get_bind().scalar(
        sa.text(
            "SELECT count(*) FROM track_team_assignments WHERE player_id IS NOT NULL"
        )
    ):
        raise RuntimeError("Cannot downgrade while tracks are linked to players.")
    with op.batch_alter_table("track_team_assignments") as batch:
        batch.drop_index(op.f("ix_track_team_assignments_player_id"))
        batch.drop_constraint(
            op.f("fk_track_team_assignments_player_id_players"), type_="foreignkey"
        )
        batch.drop_column("player_id")
