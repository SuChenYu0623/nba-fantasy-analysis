"""teams perspective: league roster, moves team, per-game value

Revision ID: 0006
Revises: 0005
Create Date: 2026-10-03
"""
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

VALUE_TABLES = ("projection.player_value", "projection.inseason_value")


def upgrade() -> None:
    op.execute("CREATE SCHEMA league")
    op.execute(
        """
        CREATE TABLE league.roster (
            team text NOT NULL,
            player_id text PRIMARY KEY,
            name text NOT NULL,
            yahoo_positions text NOT NULL,
            slot text NOT NULL CHECK (slot IN ('PG', 'SG', 'G', 'SF', 'PF', 'F', 'C', 'Util', 'BN', 'IL')),
            is_mine boolean NOT NULL,
            roster_order int NOT NULL,
            updated_at timestamptz NOT NULL DEFAULT now()
        )
        """
    )
    op.execute("ALTER TABLE projection.moves_run ADD COLUMN team text")
    op.execute("UPDATE projection.moves_run SET team = my_team")
    op.execute("ALTER TABLE projection.moves_run ALTER COLUMN team SET NOT NULL")
    for table in VALUE_TABLES:
        op.execute(f"ALTER TABLE {table} ADD COLUMN per_game_total double precision, ADD COLUMN per_game_rank int")


def downgrade() -> None:
    for table in VALUE_TABLES:
        op.execute(f"ALTER TABLE {table} DROP COLUMN per_game_rank, DROP COLUMN per_game_total")
    op.execute("ALTER TABLE projection.moves_run DROP COLUMN team")
    op.execute("DROP SCHEMA league CASCADE")
